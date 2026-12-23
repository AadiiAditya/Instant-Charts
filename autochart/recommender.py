"""Choose the most useful charts and compute exactly what each one plots.

Every number a chart shows is in ChartSpec.data, so it can be tested and shown as a table.
charts.py only draws.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import pandas as pd
from pandas.api import types

from . import config
from .cleaning import DIFFERENCE, CleanTable
from .profiling import ColumnProfile, DatasetProfile, Role, words


class Kind(StrEnum):
    LINE = "line"
    BAR = "bar"
    DONUT = "donut"
    SCATTER = "scatter"
    HISTOGRAM = "histogram"


@dataclass
class ChartSpec:
    """One chart. The columns of `data` depend on the kind:

    line       period, label, value, and series when there are several lines
    bar        label, value
    donut      label, value, share
    scatter    x, y
    histogram  start, end, count
    """

    kind: Kind
    title: str
    data: pd.DataFrame
    columns: tuple[str, ...]  # source columns used
    x_title: str = ""
    y_title: str = ""
    x_unit: str | None = None
    y_unit: str | None = None
    notes: list[str] = field(default_factory=list)
    horizontal: bool = False
    has_rest: bool = False  # the last bar groups the remaining categories
    color_index: dict[str, int] = field(default_factory=dict)  # keeps colors tied to names
    reference: float | None = None  # a line to compare with, such as a target
    score: float = 0.0

    @property
    def id(self) -> str:
        return "|".join((self.kind, *self.columns))


def recommend(table: CleanTable, profile: DatasetProfile) -> list[ChartSpec]:
    if profile.confusing:
        return []
    chosen = select(candidates(table, profile))
    if table.section:
        for spec in chosen:
            spec.title = f"{table.section}: {spec.title}"
    return chosen


# ------------------------------------------------------------- selection


def select(specs: list[ChartSpec]) -> list[ChartSpec]:
    """Take the best chart, then the best of what still adds variety, up to the cap."""
    chosen: list[ChartSpec] = []
    kinds: Counter = Counter()
    used: Counter = Counter()
    shares: set[tuple] = set()  # pairs already shown as a bar or a donut
    pool = list(specs)

    def allowed(s: ChartSpec) -> bool:
        return (
            kinds[s.kind] < config.MAX_PER_KIND
            and all(used[c] < config.MAX_PER_COLUMN for c in s.columns)
            and not (s.kind in (Kind.BAR, Kind.DONUT) and s.columns in shares)
        )

    def value(s: ChartSpec) -> float:
        return s.score - 0.08 * kinds[s.kind] - 0.04 * sum(used[c] for c in s.columns)

    while len(chosen) < config.MAX_CHARTS:
        pool = [s for s in pool if allowed(s)]
        if not pool:
            break
        best = max(pool, key=value)
        pool.remove(best)
        chosen.append(best)
        kinds[best.kind] += 1
        used.update(best.columns)
        if best.kind in (Kind.BAR, Kind.DONUT):
            shares.add(best.columns)
    return chosen


def candidates(table: CleanTable, profile: DatasetProfile) -> list[ChartSpec]:
    df = table.df

    def best(columns, limit, *keys):
        ranked = sorted(columns, key=lambda c: (c.missing_pct > 50, *(k(c) for k in keys)))
        return ranked[:limit]

    measures = best(profile.by_role(Role.MEASURE), config.MAX_MEASURES_TRIED,
                    lambda c: c.aggregation != "sum")
    dates = best(profile.by_role(Role.DATE), config.MAX_DATES_TRIED)
    groups = best(profile.by_role(Role.CATEGORY, Role.YES_NO), config.MAX_CATEGORIES_TRIED,
                  lambda c: c.role is Role.YES_NO)
    labels = {c.name: _labels(df[c.name]) for c in groups}
    times = {c.name: _timestamps(df[c.name], c) for c in dates}

    # With nothing to measure, counting rows is still informative.
    values = [(m, df[m.name].astype("float64")) for m in measures]
    if not measures:
        # A group that never repeats would only give a row of ones.
        groups = [c for c in groups if c.unique < len(df) - c.missing]
        values = [(None, pd.Series(1.0, index=df.index))]

    specs: list[ChartSpec | None] = []
    for measure, numbers in values:
        for date in dates:
            specs.append(_line(measure, numbers, date, times[date.name]))
            for group in groups:
                if group.unique <= config.MAX_LINE_SERIES:
                    specs.append(_line(measure, numbers, date, times[date.name],
                                       group, labels[group.name]))
        for group in groups:
            specs.extend(_bar_and_donut(measure, numbers, group, labels[group.name]))
        if measure:
            specs.append(_histogram(measure, numbers))
    for group in groups:
        specs.extend(_against_target(measures, df, group, labels[group.name]))
    specs.extend(_scatters(measures, df))
    return [s for s in specs if s is not None]


# --------------------------------------------------------------- wording


def _measure_title(measure: ColumnProfile | None, combined: bool = True) -> str:
    """'Total Revenue' or 'Average Rating': the title always says how rows were combined."""
    if measure is None:
        return "Number of rows"
    first = (words(measure.name) or [""])[0]
    if not combined:
        return measure.name
    if measure.aggregation == "sum":
        return measure.name if first in ("total", "sum") else f"Total {measure.name}"
    return measure.name if first in ("average", "avg", "mean") else f"Average {measure.name}"


def _source(measure: ColumnProfile | None, *others: ColumnProfile) -> tuple[str, ...]:
    return tuple(c.name for c in (*others, measure) if c is not None)


def _left_out(count: int, what: str) -> list[str]:
    if not count:
        return []
    return [f"{count:,} row{'' if count == 1 else 's'} without {what} left out"]


def _aggregate(grouped, measure: ColumnProfile | None) -> pd.Series:
    return grouped.mean() if measure is not None and measure.aggregation == "average" else grouped.sum()


# ----------------------------------------------------------------- lines

_GRAINS = ("day", "week", "month", "quarter", "year")
_FREQ = {"day": "D", "week": "W-SUN", "month": "M", "quarter": "Q", "year": "Y"}


def _timestamps(series: pd.Series, column: ColumnProfile) -> pd.Series:
    if column.is_year:
        return pd.to_datetime(series.astype("Int64").astype("string"), format="%Y")
    return series


def _recorded_grain(days: pd.Series) -> str:
    """How often the source itself is dated, e.g. 'month' if every date is the 1st."""
    dates = days.dt
    starts, ends = dates.is_month_start.all(), dates.is_month_end.all()
    if starts or ends:
        months = set(dates.month)
        if len(months) == 1:
            return "year"
        if months <= ({1, 4, 7, 10} if starts else {3, 6, 9, 12}):
            return "quarter"
        return "month"
    if dates.day_of_week.nunique() == 1:
        return "week"
    return "day"


def choose_grain(days: pd.Series) -> str | None:
    """The shortest period that is readable and mostly filled."""
    unique = days.drop_duplicates()
    recorded = _recorded_grain(unique)
    usable = None
    for grain in _GRAINS[_GRAINS.index(recorded):]:
        periods = unique.dt.to_period(_FREQ[grain])
        filled = periods.nunique()
        if filled < config.MIN_LINE_POINTS:
            break
        span = (periods.max() - periods.min()).n + 1
        if span <= config.MAX_LINE_POINTS or grain == "year":
            if filled / span >= config.MIN_PERIODS_FILLED:
                return grain
            usable = usable or grain
    return usable


def period_label(start: pd.Timestamp, grain: str) -> str:
    if grain == "year":
        return f"{start.year}"
    if grain == "quarter":
        return f"Q{start.quarter} {start.year}"
    if grain == "month":
        return f"{start:%b} {start.year}"
    return f"{start.day} {start:%b} {start.year}"


def _partial_note(days: pd.Series, grain: str) -> list[str]:
    """A total for half a month looks like a collapse, so say when an end is incomplete."""
    recorded = _recorded_grain(days.drop_duplicates())
    if grain == "day" or _GRAINS.index(recorded) >= _GRAINS.index(grain):
        return []
    # Dates kept monthly, for example, cover their whole month.
    first = days.min().to_period(_FREQ[recorded]).start_time
    last = days.max().to_period(_FREQ[recorded]).end_time
    slack = pd.Timedelta(days=config.EDGE_TOLERANCE_DAYS)
    ends = []
    if first - days.min().to_period(_FREQ[grain]).start_time > slack:
        ends.append("first")
    if days.max().to_period(_FREQ[grain]).end_time - last > slack:
        ends.append("last")
    if not ends:
        return []
    return [f"The {' and '.join(ends)} {grain}{'s are' if len(ends) > 1 else ' is'} incomplete"]


def _line(measure, numbers, date, times, group=None, labels=None) -> ChartSpec | None:
    frame = pd.DataFrame({"time": times, "value": numbers})
    if group is not None:
        frame["series"] = labels
    kept = frame.dropna()
    if kept.empty:
        return None
    days = kept["time"].dt.normalize()
    grain = "year" if date.is_year else choose_grain(days)
    if grain is None:
        return None
    period = days.dt.to_period(_FREQ[grain]).dt.start_time.rename("period")
    keys = [period] if group is None else [kept["series"], period]
    data = _aggregate(kept.groupby(keys, observed=True)["value"], measure).reset_index()
    if data["period"].nunique() < config.MIN_LINE_POINTS:
        return None
    if group is not None:
        points = data.groupby("series", observed=True)["period"].size()
        if len(points) < 2 or points.min() < config.MIN_LINE_POINTS:
            return None
        data["series"] = data["series"].astype(str)
    data["label"] = [period_label(p, grain) for p in data["period"]]

    combined = len(data) < len(kept)
    title = f"{_measure_title(measure, combined)} by {grain}"
    if group is not None:
        title += f" and {group.name}"
    notes = _left_out(len(frame) - len(kept), "a date or value" if group is None else "a date, value or group")
    if combined and (measure is None or measure.aggregation == "sum") and not date.is_year:
        notes = _partial_note(days, grain) + notes

    periods = period.dt.to_period(_FREQ[grain])
    empty = (periods.max() - periods.min()).n + 1 - periods.nunique()
    if empty:
        notes.append(f"{empty:,} {grain}{'' if empty == 1 else 's'} with no data")

    overall = data.groupby("period")["value"].mean() if group is not None else data["value"]
    trend = _correlation(np.arange(len(overall)), overall.to_numpy())
    complete = len(kept) / len(frame)
    score = 0.55 + 0.25 * complete + 0.15 * abs(trend) - (0.1 if group is not None else 0)
    names = sorted(data["series"].unique()) if group is not None else []
    return ChartSpec(
        Kind.LINE, title, data, _source(measure, *(c for c in (date, group) if c)),
        x_title="", y_title=_measure_title(measure, combined),
        y_unit=measure.unit if measure else None, notes=notes,
        color_index={n: i for i, n in enumerate(names)}, score=score,
    )


# -------------------------------------------------------- bars and donuts

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DAYS = "mon tue wed thu fri sat sun".split()
_FULL = {
    *_MONTHS, *_DAYS, "sept", "tues", "thur", "thurs",
    *"january february march april june july august september october november december".split(),
    *"monday tuesday wednesday thursday friday saturday sunday".split(),
}


def _labels(series: pd.Series) -> pd.Series:
    """Category names as text, held as a pandas category so grouping stays fast."""
    if types.is_bool_dtype(series):
        text = series.map({True: "Yes", False: "No"})
    elif types.is_numeric_dtype(series):
        text = series.astype("Int64").astype("string")
    else:
        text = series
    return text.astype("category")


def natural_order(labels: list[str]) -> list[str] | None:
    """Calendar or numeric order, when the labels have one. Otherwise None."""
    folded = [x.strip().casefold() for x in labels]
    if all(f in _FULL for f in folded):
        for names in (_MONTHS, _DAYS):
            if all(f[:3] in names for f in folded):
                return sorted(labels, key=lambda x: names.index(x.strip().casefold()[:3]))
    numbers = [re.match(r"([<>]?)\s*(\d+(?:\.\d+)?)", f) for f in folded]
    if all(numbers):
        # Sizes and bands: "<18", "18-24", "65+", or store 1, 2, 10.
        key = {x: (float(m[2]), m[1] != "<", m[1] == ">") for x, m in zip(labels, numbers)}
        return sorted(labels, key=key.get)
    return None


_TARGET_NOTE = "Dashed line: 100% of target"
_TARGET = {"target", "targets", "goal", "goals", "quota", "budget", "plan", "planned"}
_ACTUAL = {"actual", "actuals", "achieved", "sales", "revenue", "total", "result", "results"}
_ACHIEVE = {"achieve", "achieved", "achievement", "attainment", "completion"}


def _is_achievement(measure: ColumnProfile | None) -> bool:
    """'ACHIEVE %' or '% of target': a percentage where 100 means on target."""
    if measure is None or measure.unit != "%":
        return False
    tokens = set(words(measure.name))
    return bool(tokens & _ACHIEVE) or {"of"} <= tokens and bool(tokens & _TARGET)


def _against_target(measures, df, group, labels) -> list[ChartSpec]:
    """Actual as a share of target. Shares compare fairly even if items use different units."""
    if any(_is_achievement(m) for m in measures):
        return []
    targets = [m for m in measures if set(words(m.name)) & _TARGET and m.unit != "%"]
    actuals = [m for m in measures if m not in targets and set(words(m.name)) & _ACTUAL and m.unit != "%"]
    if len(targets) != 1 or len(actuals) != 1 or targets[0].unit != actuals[0].unit:
        return []
    actual, target = actuals[0], targets[0]
    frame = pd.DataFrame({"label": labels, "actual": df[actual.name], "target": df[target.name]})
    kept = frame.dropna()
    sums = kept.groupby("label", observed=True)[["actual", "target"]].sum()
    sums.index = sums.index.astype(str)
    if not 2 <= len(sums) <= config.TOP_BARS or (sums["target"] <= 0).any():
        return []
    order = natural_order(list(sums.index))
    share = 100 * sums["actual"] / sums["target"]
    share = share.loc[order] if order else share.sort_values(ascending=False, kind="stable")
    long_label = max(map(len, share.index)) > config.MAX_VERTICAL_LABEL
    return [ChartSpec(
        Kind.BAR, f"{actual.name} as % of {target.name} by {group.name}",
        pd.DataFrame({"label": share.index, "value": share.to_numpy()}),
        (group.name, actual.name, target.name),
        x_title=group.name, y_title=f"% of {target.name}", y_unit="%",
        notes=[_TARGET_NOTE, *_left_out(len(frame) - len(kept), "all three values")],
        horizontal=long_label or (len(share) > config.MAX_VERTICAL_BARS and not order),
        reference=100.0, score=1.05,
    )]


def _bar_and_donut(measure, numbers, group, labels) -> list[ChartSpec]:
    frame = pd.DataFrame({"label": labels, "value": numbers})
    kept = frame.dropna()
    grouped = kept.groupby("label", observed=True)["value"]
    totals = _aggregate(grouped, measure)
    totals.index = totals.index.astype(str)
    if not 2 <= len(totals) <= config.MAX_CATEGORIES + 1:
        return []
    combined = measure is None or len(totals) < len(kept)
    additive = measure is None or measure.aggregation == "sum"
    names = sorted(totals.index)
    colors = {n: i for i, n in enumerate(names)}
    order = natural_order(names)
    totals = totals.loc[order] if order else totals.sort_values(ascending=False, kind="stable")

    notes, has_rest = [], False
    shown = totals
    if not order and len(totals) > config.TOP_BARS:
        shown, rest = totals.iloc[: config.TOP_BARS], totals.iloc[config.TOP_BARS:]
        if additive:
            shown = pd.concat([shown, pd.Series({f"All {len(rest)} others": rest.sum()})])
            has_rest = True
            notes.append(f"Top {config.TOP_BARS} of {len(totals)} shown separately")
        else:
            notes.append(f"Top {config.TOP_BARS} of {len(totals)}")
    notes += _left_out(len(frame) - len(kept), "a group or value")

    title = f"{_measure_title(measure, combined)} by {group.name}"
    common = dict(
        columns=_source(measure, group), title=title, notes=notes,
        x_title=group.name, y_title=_measure_title(measure, combined),
        y_unit=measure.unit if measure else None,
    )
    complete = len(kept) / len(frame)
    size = totals.abs().max()
    spread = float((totals.max() - totals.min()) / size) if size else 0.0
    base = 0.45 + 0.25 * complete + 0.2 * min(spread, 1.0)
    long_label = max(map(len, shown.index)) > config.MAX_VERTICAL_LABEL
    data = pd.DataFrame({"label": shown.index, "value": shown.to_numpy()})
    bar = ChartSpec(
        Kind.BAR, data=data, has_rest=has_rest, score=base,
        horizontal=long_label or (len(shown) > config.MAX_VERTICAL_BARS and not order), **common,
    )

    if _is_achievement(measure):
        bar.reference = 100.0
        bar.notes.insert(0, _TARGET_NOTE)
        bar.score += 0.3
    # A small "DIFF." beside two large amounts is expected, so leave it out of the comparison.
    sizes = totals[[not DIFFERENCE.match(x) for x in totals.index]].abs()
    if (not combined and 0 < len(sizes) and len(totals) <= config.MAX_ITEM_ROWS
            and sizes.min() > 0 and sizes.max() / sizes.min() > config.WIDE_RANGE):
        # One row per item, with values worlds apart: probably money next to counts.
        bar.notes.append("Sizes vary widely; items may not share a unit")
        return [bar]

    whole = totals.sum()
    fits = additive and len(totals) <= config.MAX_DONUT_SLICES and (kept["value"] >= 0).all() and whole > 0
    if not fits:
        return [bar]
    share = totals / whole
    if share.min() < config.MIN_DONUT_SHARE or share.max() - share.min() < config.MIN_DONUT_SPREAD:
        return [bar]
    slices = pd.DataFrame({"label": totals.index, "value": totals.to_numpy(), "share": share.to_numpy()})
    return [bar, ChartSpec(Kind.DONUT, data=slices, color_index=colors, score=base + 0.03, **common)]


# --------------------------------------------------------------- scatter


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return 0.0
    r = float(np.corrcoef(a, b)[0, 1])
    return r if math.isfinite(r) else 0.0


def _scatters(measures: list[ColumnProfile], df: pd.DataFrame) -> list[ChartSpec]:
    specs = []
    for i, a in enumerate(measures):
        for b in measures[i + 1:]:
            pair = df[[a.name, b.name]].astype("float64")
            kept = pair.dropna()
            if len(kept) < config.MIN_SCATTER_ROWS or kept.nunique().min() < 5:
                continue
            r = _correlation(kept[a.name].to_numpy(), kept[b.name].to_numpy())
            if abs(r) > config.MAX_CORRELATION:
                continue
            notes = [f"{_strength(r)} (r = {r:.2f})"]
            data = kept
            if len(kept) > config.MAX_SCATTER_POINTS:
                data = kept.sample(config.MAX_SCATTER_POINTS, random_state=0).sort_index()
                notes.append(f"Random sample of {len(data):,} from {len(kept):,} rows")
            notes += _left_out(len(pair) - len(kept), "both values")
            specs.append(ChartSpec(
                Kind.SCATTER, f"{b.name} vs {a.name}",
                data.set_axis(["x", "y"], axis=1).reset_index(drop=True), (a.name, b.name),
                x_title=a.name, y_title=b.name, x_unit=a.unit, y_unit=b.unit, notes=notes,
                score=0.3 + 0.15 * len(kept) / len(pair) + 0.5 * abs(r),
            ))
    return specs


def _strength(r: float) -> str:
    if abs(r) < 0.1:
        return "No clear linear relationship"
    level = "Weak" if abs(r) < 0.4 else "Moderate" if abs(r) < 0.7 else "Strong"
    return f"{level} {'positive' if r > 0 else 'negative'} relationship"


# ------------------------------------------------------------- histogram


def _nice_step(raw: float, whole: bool) -> float:
    power = 10.0 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw * (1 - 1e-9))
    return max(1.0, float(math.ceil(step))) if whole else step


def bin_edges(values: np.ndarray, whole: bool) -> np.ndarray:
    """Round-numbered edges, at most MAX_BINS bins, covering every value."""
    low, high = float(values.min()), float(values.max())
    q1, q3 = np.percentile(values, [25, 75])
    width = 2 * (q3 - q1) / len(values) ** (1 / 3)  # Freedman-Diaconis
    wanted = (high - low) / width if width > 0 else math.sqrt(len(values))
    wanted = min(max(wanted, 12), config.MAX_BINS)
    step = _nice_step((high - low) / wanted, whole)
    while True:
        first, last = math.floor(low / step), math.floor(high / step) + 1
        if last - first <= config.MAX_BINS:
            # 3 * 0.1 is 0.30000000000000004: round so values on an edge aren't lost.
            places = max(0, 1 - math.floor(math.log10(step)))
            return np.round(np.arange(first, last + 1) * step, places)
        step = _nice_step(step * 1.01, whole)


def _histogram(measure: ColumnProfile, numbers: pd.Series) -> ChartSpec | None:
    if measure.unique < config.MIN_HISTOGRAM_VALUES:
        return None
    values = numbers.dropna().to_numpy()
    notes, shown = [], values
    p1, p99 = np.percentile(values, [1, 99])
    stretched = values.max() - values.min() > config.SKEW_RANGE_RATIO * (p99 - p1) > 0
    if len(values) >= config.MIN_ROWS_TO_TRIM and stretched:
        shown = values[(values >= p1) & (values <= p99)]
        hidden = len(values) - len(shown)
        notes.append(f"{hidden:,} extreme value{'' if hidden == 1 else 's'} not shown")
    if len(np.unique(shown)) < 3:
        return None
    edges = bin_edges(shown, bool((values % 1 == 0).all()))
    counts, _ = np.histogram(shown, edges)
    notes += _left_out(len(numbers) - len(values), "a value")
    data = pd.DataFrame({"start": edges[:-1], "end": edges[1:], "count": counts})
    return ChartSpec(
        Kind.HISTOGRAM, f"Distribution of {measure.name}", data, (measure.name,),
        x_title=measure.name, y_title="Number of rows", x_unit=measure.unit, notes=notes,
        score=0.45 + 0.2 * len(values) / len(numbers),
    )
