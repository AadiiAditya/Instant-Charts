"""Parse columns of text as numbers or dates. Decisions are made per column, not per cell."""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass, field

from . import config

# Always missing, in any column.
MISSING = {
    "", "n/a", "#n/a", "n.a.", "null", "nan", "-", "--", "—", "–", "not available",
    "#div/0!", "#ref!", "#value!", "#name?", "#num!", "#null!",
}
# Missing among numbers or dates, but possibly a real label in text ("NA" = North America).
SOFT_MISSING = {"na", "none", "nil", "?", "tbd", "missing"}


@dataclass
class Parsed:
    values: dict  # original value -> parsed value; values that failed are absent
    ratio: float  # share of cells that parsed
    unit: str | None = None
    notes: list[str] = field(default_factory=list)


def _ratio(counts: Counter, values: dict) -> float:
    total = sum(counts.values())
    return sum(n for v, n in counts.items() if v in values) / total if total else 0.0


# -------------------------------------------------------------- numbers

_SYMBOLS = "$€£¥₹₩₽₺₪฿₫₦"
_CODES = "USD|EUR|GBP|INR|JPY|CNY|AUD|CAD|CHF|SGD|AED|BRL|MXN|ZAR|SEK|NOK|DKK|PLN"
_CURRENCY = re.compile(rf"(?:US|CA|AU|A|C)?[{_SYMBOLS}]|\b(?:{_CODES})\b|(?<=\d)(?:{_CODES})$|^(?:{_CODES})(?=\d)")
_US = re.compile(r"(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})?(?:\.\d*)?(?:[eE][+-]?\d+)?")
_EU = re.compile(r"(?:\d+|\d{1,3}(?:\.\d{3})+)?(?:,\d+)?")
_EU_EVIDENCE = re.compile(r"\d,\d{1,2}$|\d,\d{4,}$|\d\.\d{3},\d+$|^0,\d+$|\d\.\d{3}\.\d{3}$")
_US_EVIDENCE = re.compile(r"\d\.\d{1,2}$|\d\.\d{4,}$|\d,\d{3}\.\d+$|^0?\.\d+$|\d,\d{3},\d{3}$")


def _split_number(text: str):
    """'($1,200)' -> (negative, '1,200', '$'), or None if it can't be a number."""
    s = re.sub(r"\s", "", text).replace("\u2212", "-").replace("'", "")
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    unit = None
    found = _CURRENCY.search(s)
    if found:
        unit = found.group()
        s = s[: found.start()] + s[found.end():]
    elif s.endswith("%"):
        unit, s = "%", s[:-1]
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    if s.endswith("-"):
        negative, s = True, s[:-1]
    if s[:1] in "+-" and s:
        negative, s = negative or s[0] == "-", s[1:]
    if not s or not re.fullmatch(r"[\d.,eE+-]+", s) or not re.search(r"\d", s):
        return None
    return negative, s, unit


def parse_numbers(counts: Counter) -> Parsed:
    values, pieces = {}, {}
    for v in counts:
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            pieces[v] = None
        elif isinstance(v, str) and (split := _split_number(v)):
            pieces[v] = split

    text = {v: p for v, p in pieces.items() if p}
    plain = [p[1] for p in text.values() if p[2] is None]
    # 00123 is a code, and 16+ digits lose precision as numbers.
    if any(re.fullmatch(r"0\d+", s) or re.fullmatch(r"\d{16,}", s) for s in plain):
        return Parsed({}, 0.0)

    eu = sum(bool(_EU_EVIDENCE.search(p[1])) for p in text.values())
    us = sum(bool(_US_EVIDENCE.search(p[1])) for p in text.values())
    european = eu > us

    units = Counter()
    for v, p in text.items():
        units[p[2]] += counts[v]
    marked = {u for u in units if u}
    if len(marked - {"%"}) > 1:
        listed = ", ".join(sorted(marked - {"%"}))
        return Parsed({}, 0.0, notes=[f"mixes currencies ({listed}), so it was kept as text"])
    native = sum(counts[v] for v, p in pieces.items() if p is None)
    percent = units["%"] > units[None] + native
    currency = next(iter(marked - {"%"}), None)
    unit = "%" if percent else currency

    for v, p in pieces.items():
        if p is None:
            number, this_unit = float(v), None
        else:
            negative, s, this_unit = p
            pattern = _EU if european else _US
            if not pattern.fullmatch(s):
                continue
            s = s.replace(".", "").replace(",", ".") if european else s.replace(",", "")
            try:
                number = float(s)
            except ValueError:
                continue
            number = -number if negative else number
        # A bare 0.45 among percentages could mean 0.45% or 45%, so don't guess.
        if number != 0 and (this_unit == "%") != percent:
            continue
        if number - number != 0:  # inf or nan
            continue
        values[v] = number
    notes = ["uses a comma as the decimal mark"] if european else []
    return Parsed(values, _ratio(counts, values), unit, notes)


# ---------------------------------------------------------------- dates

_MONTHS = {
    m: i
    for i, names in enumerate(
        ("jan january", "feb february", "mar march", "apr april", "may", "jun june",
         "jul july", "aug august", "sep sept september", "oct october", "nov november",
         "dec december"), 1)
    for m in names.split()
}
_TIME = r"(?:[T,\s]+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:\.\d+)?)?\s*(?P<ap>[AaPp]\.?[Mm]\.?)?\s*(?:Z|UTC|[+-]\d{2}:?\d{2})?)?"
_WEEKDAY = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
_MON = r"(?P<mon>[A-Za-z]{3,9})\.?"
_YMD = re.compile(rf"(?P<y>\d{{4}})[-/.](?P<m>\d{{1,2}})(?:[-/.](?P<d>\d{{1,2}}){_TIME})?")
_NUMERIC = re.compile(rf"(?P<a>\d{{1,2}})(?P<sep>[-/.])(?P<b>\d{{1,2}})(?P=sep)(?P<y>\d{{4}}|\d{{2}}){_TIME}")
_NAMED = [
    re.compile(p, re.I)
    for p in (
        rf"{_WEEKDAY}(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[-\s/]+{_MON}[-\s,/]+(?P<y>\d{{4}}|\d{{2}}){_TIME}",
        rf"{_WEEKDAY}{_MON}\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}}){_TIME}",
        rf"{_MON}[-\s,/']+(?P<y>\d{{4}}|\d{{2}})",
    )
]
_QUARTER = re.compile(r"Q(?P<q1>[1-4])[-\s/']*(?P<y1>\d{4})|(?P<y2>\d{4})[-\s/]*Q(?P<q2>[1-4])", re.I)
_COMPACT = re.compile(r"(\d{4})(\d{2})(\d{2})")


def _year(text: str) -> int:
    year = int(text)
    return year if len(text) == 4 else year + (1900 if year >= 69 else 2000)


def _build(y: int, m: int, d: int, g: dict | None = None):
    hour = minute = second = 0
    if g and g.get("h"):
        hour, minute, second = int(g["h"]), int(g["mi"]), int(g["s"] or 0)
        if g.get("ap"):
            hour = hour % 12 + (12 if g["ap"][0] in "pP" else 0)
    if not config.MIN_YEAR <= y <= config.MAX_YEAR:
        return None
    try:
        return dt.datetime(y, m, d, hour, minute, second)
    except ValueError:
        return None


def _parse_named(text: str):
    """Dates whose day/month order is not in doubt."""
    if m := _YMD.fullmatch(text):
        return _build(int(m["y"]), int(m["m"]), int(m["d"] or 1), m.groupdict())
    if m := _QUARTER.fullmatch(text):
        return _build(int(m["y1"] or m["y2"]), int(m["q1"] or m["q2"]) * 3 - 2, 1)
    for pattern in _NAMED:
        if m := pattern.fullmatch(text):
            month = _MONTHS.get(m["mon"].lower())
            if month:
                g = m.groupdict()
                return _build(_year(g["y"]), month, int(g.get("d") or 1), g)
    return None


def _excel_serial(value) -> float | None:
    """Excel stores dates as day numbers. 20,000 to 80,000 covers 1954 to 2119."""
    if isinstance(value, str) and re.fullmatch(r"\d{5}(?:\.\d+)?", value):
        value = float(value)
    return value if type(value) in (int, float) and 20_000 <= value < 80_000 else None


def parse_dates(counts: Counter, name: str) -> Parsed:
    values, numeric, native, notes = {}, {}, 0, []
    date_named = bool(re.search(r"(?:^|[^a-z])date|date$|timestamp", name, re.I))
    serials = 0
    for v in counts:
        serial = _excel_serial(v) if date_named else None
        if serial is not None:
            values[v] = dt.datetime(1899, 12, 30) + dt.timedelta(days=serial)
            serials += 1
        elif isinstance(v, dt.datetime):
            values[v] = v.replace(tzinfo=None)
            native += 1
        elif isinstance(v, dt.date):
            values[v] = dt.datetime(v.year, v.month, v.day)
            native += 1
        elif isinstance(v, str):
            text = v.strip()
            if m := _NUMERIC.fullmatch(text):
                # 1.2.10 is more likely a version number than a date.
                if m["sep"] != "." or len(m["y"]) == 4:
                    numeric[v] = m
            elif date_named and (m := _COMPACT.fullmatch(text)):
                parsed = _build(*map(int, m.groups()))
                if parsed:
                    values[v] = parsed
            elif parsed := _parse_named(text):
                values[v] = parsed
        elif date_named and type(v) is int:
            if m := _COMPACT.fullmatch(str(v)):
                parsed = _build(*map(int, m.groups()))
                if parsed:
                    values[v] = parsed
    if serials:
        notes.append("held Excel day numbers, which were read as dates")

    if numeric:
        day_first_votes = sum(counts[v] for v, m in numeric.items() if int(m["a"]) > 12)
        month_first_votes = sum(counts[v] for v, m in numeric.items() if int(m["b"]) > 12)
        day_first = day_first_votes > month_first_votes
        if not day_first_votes and not month_first_votes:
            day_first = all(m["sep"] == "." for m in numeric.values())
            if any(m["a"] != m["b"] for m in numeric.values()):
                order = "day/month" if day_first else "month/day"
                notes.append(f"has dates that could be read two ways; assumed {order}/year")
        elif day_first:
            notes.append("was read as day/month/year")
        for v, m in numeric.items():
            d, mo = (m["a"], m["b"]) if day_first else (m["b"], m["a"])
            parsed = _build(_year(m["y"]), int(mo), int(d), m.groupdict())
            if parsed:
                values[v] = parsed
        if native:
            notes.append("mixes real Excel dates with dates typed as text; check the day/month order")
    return Parsed(values, _ratio(counts, values), notes=notes)
