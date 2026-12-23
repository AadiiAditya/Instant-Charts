"""Decide what each column means, so charts are built only from columns that make sense."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum

import pandas as pd
from pandas.api import types

from . import config
from .cleaning import CleanTable
from .parsing import parse_numbers


class Role(StrEnum):
    DATE = "Date"
    MEASURE = "Measure"
    CATEGORY = "Category"
    YES_NO = "Yes/No"
    IDENTIFIER = "Identifier"
    TEXT = "Free text"
    CONSTANT = "Constant"


@dataclass
class ColumnProfile:
    name: str
    role: Role
    reason: str
    missing: int
    missing_pct: float
    unique: int
    aggregation: str | None = None  # "sum" or "average", measures only
    unit: str | None = None
    is_year: bool = False  # a date column holding plain years such as 2024
    mixed: bool = False  # numbers jumbled with labels, a sign the layout wasn't understood
    stats: dict = field(default_factory=dict)


@dataclass
class DatasetProfile:
    rows: int
    columns: list[ColumnProfile]
    missing_cells: int
    # One row per item with values worlds apart, such as money next to counts. Totals and
    # averages down such a column mean nothing.
    unlike_items: bool = False

    @property
    def confusing(self) -> bool:
        """Mostly jumbled columns: any chart of this would be meaningless."""
        return sum(c.mixed for c in self.columns) >= max(1, len(self.columns) / 2)

    def by_role(self, *roles: Role) -> list[ColumnProfile]:
        return [c for c in self.columns if c.role in roles]


_ID_LAST = {"id", "ids", "uuid", "guid", "code", "zip", "zipcode", "postcode", "postal", "phone",
            "mobile", "fax", "sku", "ssn", "ean", "upc", "isbn", "barcode", "no", "number", "num", "#"}
_COORDINATES = {"lat", "latitude", "lon", "lng", "long", "longitude"}
# Whole numbers that name a group rather than measure something.
_GROUP_LAST = {"store", "branch", "cluster", "group", "class", "segment", "type", "category",
               "department", "dept", "ward", "zone", "region", "quarter", "month", "week",
               "weekday", "day", "hour", "grade", "level", "tier", "batch", "shift", "team"}
_YEAR = {"year", "years", "yr", "fy"}

_ALWAYS_AVERAGE = {"avg", "average", "mean", "median", "rate", "ratio", "percent", "pct",
                   "percentage", "per", "share", "growth", "change", "index"}
_AVERAGE = {"price", "score", "rating", "age", "temperature", "temp", "height", "weight", "length",
            "width", "speed", "density", "humidity", "pressure", "gpa", "salary", "balance", "stock",
            "inventory", "bmi", "min", "max", "minimum", "maximum", "yield", "satisfaction", "nps",
            # Head counts at a moment in time: adding them across dates counts people twice.
            "population", "users", "headcount", "employees", "subscribers", "followers"}
_SUM = {"total", "sum", "sales", "revenue", "income", "amount", "quantity", "qty", "units", "unit",
        "count", "cost", "costs", "profit", "loss", "orders", "spend", "spending", "expense",
        "expenses", "budget", "tax", "fee", "fees", "payment", "payments", "visits", "visitors",
        "views", "clicks", "impressions", "downloads", "signups", "customers",
        "hours", "volume", "turnover", "sold", "tickets", "calls", "deaths", "cases"}


def words(name: str) -> list[str]:
    """'orderID' and 'order_id' both become ['order', 'id']."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return re.findall(r"[^\W\d_]+|#|%", spaced.lower())


def choose_aggregation(name: str, unit: str | None, values: pd.Series) -> tuple[str, str]:
    tokens = set(words(name))
    if unit == "%" or "%" in tokens:
        return "average", "percentages can't be added up"
    if tokens & _ALWAYS_AVERAGE:
        return "average", "the name suggests a rate or an average"
    if "total" in tokens:
        return "sum", "the name suggests an amount that adds up"
    if tokens & _AVERAGE or {"unit", "cost"} <= tokens:
        return "average", "the name suggests a level, not an amount"
    if tokens & _SUM:
        present = values.dropna()
        if present.between(0, 1).all() and (present % 1 != 0).any():
            return "average", "values between 0 and 1 look like a rate"
        return "sum", "the name suggests an amount that adds up"
    return "average", "not clear that it adds up, so averaging is the safer choice"


def profile(table: CleanTable) -> DatasetProfile:
    df = table.df
    columns = [_profile_column(df[name], name, table.units.get(name)) for name in df.columns]
    return DatasetProfile(len(df), columns, int(df.isna().sum().sum()), _unlike_items(columns, len(df)))


def _unlike_items(columns: list[ColumnProfile], rows: int) -> bool:
    if rows > config.MAX_ITEM_ROWS or not any(c.role is Role.CATEGORY and c.unique == rows for c in columns):
        return False
    for c in columns:
        if c.role is Role.MEASURE:
            low = c.stats["smallest"]
            if low and max(abs(c.stats["min"]), abs(c.stats["max"])) / low > config.WIDE_RANGE:
                return True
    return False


def _profile_column(series: pd.Series, name: str, unit: str | None) -> ColumnProfile:
    present = series.dropna()
    missing = len(series) - len(present)
    result = ColumnProfile(
        name=name, role=Role.TEXT, reason="", missing=missing,
        missing_pct=round(100 * missing / len(series), 1) if len(series) else 0.0,
        unique=int(present.nunique()), unit=unit,
    )
    if result.unique <= 1:
        result.role, result.reason = Role.CONSTANT, "every value is the same"
    elif types.is_bool_dtype(series):
        result.role, result.reason = Role.YES_NO, "true/false values"
    elif types.is_datetime64_any_dtype(series):
        result.role, result.reason = Role.DATE, "dates"
        result.stats = {"min": present.min(), "max": present.max()}
    elif types.is_numeric_dtype(series):
        _profile_number(result, present, len(series))
    else:
        _profile_text(result, present)
    return result


def _profile_number(result: ColumnProfile, values: pd.Series, rows: int) -> None:
    tokens = words(result.name)
    last = tokens[-1] if tokens else ""
    whole = bool((values % 1 == 0).all()) and result.unit is None
    amount = bool(set(tokens) & (_ALWAYS_AVERAGE | _SUM))

    if whole and set(tokens) & _YEAR and values.between(config.MIN_YEAR, config.MAX_YEAR).all():
        result.role, result.reason, result.is_year = Role.DATE, "years", True
        result.stats = {"min": int(values.min()), "max": int(values.max())}
    elif whole and set(values.unique()) == {0, 1}:
        result.role, result.reason = Role.YES_NO, "only 0 and 1"
    elif whole and (last in _ID_LAST or tokens[:1] == ["id"]):
        result.role, result.reason = Role.IDENTIFIER, "the name suggests an ID or code"
    elif last in _COORDINATES and values.between(-180, 180).all():
        result.role, result.reason = Role.IDENTIFIER, "map coordinates"
    elif whole and rows >= config.MIN_SEQUENCE_ROWS and len(values) == rows and (values.diff().iloc[1:] == 1).all():
        result.role, result.reason = Role.IDENTIFIER, "counts up by 1, like a row number"
    elif whole and last in _GROUP_LAST and not amount and result.unique <= config.MAX_CATEGORIES + 1 and values.abs().max() < 1000:
        result.role, result.reason = Role.CATEGORY, "numbers that name a group"
    else:
        result.role = Role.MEASURE
        result.aggregation, result.reason = choose_aggregation(result.name, result.unit, values)
        result.stats = {
            "min": float(values.min()), "max": float(values.max()),
            "mean": float(values.mean()), "median": float(values.median()),
            "std": float(values.std()), "sum": float(values.sum()),
            "smallest": float(values.abs().min()),
        }


def _is_mixed(values: pd.Series) -> bool:
    counts = values.value_counts()
    if all(re.fullmatch(r"\d+", v) for v in counts.index[:1000]):
        return False  # codes such as 001, 002
    sample = counts.head(1000)
    numeric = sum(n for v, n in sample.items() if parse_numbers(Counter([v])).values)
    return numeric >= 0.2 * sample.sum()


def _profile_text(result: ColumnProfile, values: pd.Series) -> None:
    tokens = words(result.name)
    folded = {str(v).casefold() for v in values.unique()} if result.unique == 2 else set()
    if folded in ({"yes", "no"}, {"y", "n"}, {"true", "false"}, {"t", "f"}):
        result.role, result.reason = Role.YES_NO, "two opposite values"
    elif tokens and (tokens[-1] in _ID_LAST or tokens[0] == "id") and result.unique > 0.5 * len(values):
        result.role, result.reason = Role.IDENTIFIER, "the name suggests an ID or code"
    elif _is_mixed(values):
        result.mixed, result.reason = True, "mixes numbers with other kinds of value"
    elif values.str.len().mean() > config.LONG_TEXT_CHARS:
        result.reason = "long text"
    elif result.unique <= config.MAX_CATEGORIES:
        result.role, result.reason = Role.CATEGORY, f"{result.unique} different values"
        result.stats = {"top": values.value_counts().head(5).to_dict()}
    else:
        result.reason = f"{result.unique:,} different values, too many to chart clearly"
