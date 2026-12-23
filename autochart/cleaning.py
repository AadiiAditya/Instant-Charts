"""Turn a raw grid into a typed table, recording every change made."""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from . import config
from .loader import LoadError, RawTable, is_blank
from .parsing import MISSING, SOFT_MISSING, parse_dates, parse_numbers

_TOTAL_LAST = re.compile(r"(?:grand\s+)?(?:sub-?\s?)?(?:totals?|sum|average|avg|mean)\s*:?", re.I)
_TOTAL_ANYWHERE = re.compile(r"(?:grand\s+totals?|sub-?\s?totals?)\s*:?", re.I)
_GROUP_TOTAL = re.compile(r"(.+?)\s+(?:sub-?)?total", re.I)
DIFFERENCE = re.compile(r"diff|variance|short|over\b", re.I)  # a row comparing the rows above it
_FOOTNOTE = re.compile(r"(?:sources?|notes?|generated|prepared|exported)\b|\*", re.I)


@dataclass
class CleanTable:
    df: pd.DataFrame
    log: list[str] = field(default_factory=list)
    units: dict[str, str] = field(default_factory=dict)  # column -> "$", "%", ...
    section: str = ""  # heading for chart titles when the sheet holds several tables


def clean(raw: RawTable) -> CleanTable:
    log = list(raw.notes)
    rows = [r for r in raw.rows if any(not is_blank(v) for v in r)]
    blank_rows = len(raw.rows) - len(rows)
    if not rows:
        raise LoadError("This sheet is empty.")

    if raw.has_header:
        names, body = [None if is_blank(v) else label(v) for v in rows[0]], rows[1:]
    else:
        names, body = _split_header(rows, log)
    if blank_rows:
        log.append(f"Removed {_n(blank_rows, 'blank row')}.")
    body = _drop_summary_rows(names, body, log)
    if not body:
        raise LoadError("This table has column names but no rows of data.")

    width = max(len(names), max(map(len, body)))
    names += [None] * (width - len(names))
    columns = [[r[i] if i < len(r) else None for r in body] for i in range(width)]
    names, columns = _drop_empty_columns(names, columns, log)
    if not columns:
        raise LoadError("This table has column names but no rows of data.")
    names = _unique_names(names, log)

    units: dict[str, str] = {}
    data = {n: _convert(n, c, log, units) for n, c in zip(names, columns)}
    return CleanTable(pd.DataFrame(data), log, units, raw.section)


def _n(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


# ---------------------------------------------------------------- layout


def _filled(row: list) -> list:
    return [v for v in row if not is_blank(v)]


def could_be_header(row: list) -> bool:
    """Text, plus years or dates as in 'Region | 2023 | 2024'. Other numbers mean data."""
    cells = _filled(row)
    labels = 0
    for v in cells:
        if isinstance(v, str) and not parse_numbers(Counter([v])).values:
            labels += not parse_dates(Counter([v]), "").values
            continue
        if isinstance(v, (dt.date, dt.datetime)):
            continue
        try:
            number = float(v)
        except (TypeError, ValueError):
            return False
        if isinstance(v, bool) or number != int(number) or not config.MIN_YEAR <= number <= config.MAX_YEAR:
            return False
    period_columns = len(cells) - labels
    # One text cell beside one date or year is a data row such as "West, 2024-01-05".
    return labels > 0 and (period_columns == 0 or period_columns >= 2)


def _split_header(rows: list[list], log: list[str]) -> tuple[list, list[list]]:
    widths = sorted(len(_filled(r)) for r in rows[:50])
    usual = widths[int(len(widths) * 0.75)] if len(widths) > 1 else widths[0]
    needed = max(1, usual * config.HEADER_FILL_RATIO)
    # Everything above the first full-width row is a title or note. Look only near the top.
    start = next((i for i, r in enumerate(rows[:20]) if len(_filled(r)) >= needed), 0)
    if start and not could_be_header(rows[start]):
        # An unnamed index column leaves the header one cell short: ",Sales".
        above = rows[start - 1]
        if is_blank(above[0]) and len(above) >= needed and could_be_header(above):
            start -= 1
    if start:
        log.append(f"Skipped {_n(start, 'title row')} above the table.")
    if could_be_header(rows[start]):
        header = [None if is_blank(v) else label(v) for v in rows[start]]
        body = rows[start + 1:]
        repeats = [r for r in body if [None if is_blank(v) else label(v) for v in r] == header]
        if repeats:
            body = [r for r in body if r not in repeats]
            log.append(f"Removed {_n(len(repeats), 'repeated header row')}.")
        return header, body
    log.append("Found no header row, so columns were given numbered names.")
    return [None] * len(rows[start]), rows[start:]


def label(value) -> str:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value)).strip()


def _drop_summary_rows(names: list, body: list[list], log: list[str]) -> list[list]:
    def first(row):
        for i, v in enumerate(row):
            if not is_blank(v):
                return i, v.strip() if isinstance(v, str) else v
        return 0, None

    footers = 0
    while len(names) > 1 and len(body) > 1:
        text = first(body[-1])[1]
        if len(_filled(body[-1])) == 1 and isinstance(text, str) and _FOOTNOTE.match(text):
            body = body[:-1]
            footers += 1
        else:
            break
    if footers:
        log.append(f"Removed {_n(footers, 'footnote row')} below the table.")

    totals = 0
    while len(body) > 1:
        text = first(body[-1])[1]
        if isinstance(text, str) and _TOTAL_LAST.fullmatch(text):
            body = body[:-1]
            totals += 1
        else:
            break

    labels = {(i, label(v).casefold()) for r in body for i, v in enumerate(r) if isinstance(v, str)}

    def is_total(row):
        i, text = first(row)
        if not isinstance(text, str):
            return False
        if _TOTAL_ANYWHERE.fullmatch(text):
            return True
        # Excel's Subtotal tool writes "West Total" below the West rows.
        group = _GROUP_TOTAL.fullmatch(text)
        return bool(group) and (i, group[1].casefold()) in labels

    kept = [r for r in body if not is_total(r)]
    if kept:
        totals += len(body) - len(kept)
        body = kept
    if totals:
        log.append(f"Excluded {_n(totals, 'total or summary row')} so nothing is counted twice.")
    return body


def _drop_empty_columns(names, columns, log):
    keep = [i for i, c in enumerate(columns) if any(not _missing(v) for v in c)]
    named = [names[i] for i in range(len(names)) if i not in set(keep) and names[i]]
    if named:
        log.append(f"Removed {_n(len(named), 'empty column')}: {', '.join(named)}.")
    return [names[i] for i in keep], [columns[i] for i in keep]


def _unique_names(names: list, log: list[str]) -> list[str]:
    result, taken = [], {n for n in names if n}
    used: set[str] = set()
    renamed = blank = 0
    for i, name in enumerate(names, 1):
        if not name:
            blank += 1
            name = f"Column {i}"
            while name in taken or name in used:
                name += "_"
        elif name in used:
            renamed += 1
            k = 2
            while f"{name} ({k})" in used or f"{name} ({k})" in taken:
                k += 1
            name = f"{name} ({k})"
        used.add(name)
        result.append(name)
    if renamed:
        log.append(f"Renamed {_n(renamed, 'duplicate column name')}.")
    if blank and blank < len(names):
        log.append(f"Named {_n(blank, 'column')} that had no header.")
    return result


# ---------------------------------------------------------------- values


def _missing(value) -> bool:
    if value is None or value != value:
        return True
    return isinstance(value, str) and value.strip().casefold() in MISSING


def _soft_missing(value) -> bool:
    return isinstance(value, str) and value.strip().casefold() in SOFT_MISSING


def _convert(name: str, cells: list, log: list[str], units: dict) -> pd.Series:
    # Key by type as well as value: Python treats True == 1 as the same dict key.
    cells = [None if _missing(v) else v.strip() if isinstance(v, str) else v for v in cells]
    if all(isinstance(v, bool) for v in cells if v is not None):
        return pd.Series(cells, dtype="boolean")
    if any(isinstance(v, bool) for v in cells):
        cells = [str(v) if isinstance(v, bool) else v for v in cells]
    counts = Counter(v for v in cells if v is not None and not _soft_missing(v))

    if counts:
        for kind, parse in (("date", parse_dates), ("number", parse_numbers)):
            parsed = parse(counts, name) if kind == "date" else parse(counts)
            accepted = parsed.ratio >= config.MIN_PARSE_RATIO
            if accepted or (kind == "number" and not parsed.values):
                log.extend(f"“{name}” {note}." for note in parsed.notes)
            if not accepted:
                continue
            failed = Counter({v: n for v, n in counts.items() if v not in parsed.values})
            if failed:
                shown = ", ".join(f"“{str(v)[:30]}”" for v, _ in failed.most_common(3))
                log.append(
                    f"“{name}”: {_n(sum(failed.values()), 'value')} couldn't be read as a "
                    f"{kind} and {'is' if failed.total() == 1 else 'are'} treated as missing ({shown})."
                )
            values = [parsed.values.get(v) if v is not None else None for v in cells]
            if kind == "date":
                return pd.Series(pd.to_datetime(values), name=name)
            if parsed.unit:
                units[name] = parsed.unit
            series = pd.Series(values, dtype="float64")
            if series.notna().all() and (series % 1 == 0).all() and series.abs().max() < 2**53:
                series = series.astype("int64")
            return series
    return _text_column(name, cells, log)


def _text_column(name: str, cells: list, log: list[str]) -> pd.Series:
    text = [None if v is None else label(v) for v in cells]
    # "West", "west" and "WEST" are one category. Skip codes, where case can matter.
    counts = Counter(v for v in text if v is not None)
    if len(counts) <= 500 and not any(re.search(r"\d", v) for v in counts):
        spelling: dict[str, str] = {}
        for v, _ in counts.most_common():
            spelling.setdefault(v.casefold(), v)
        merged = len(counts) - len(spelling)
        if merged:
            text = [None if v is None else spelling[v.casefold()] for v in text]
            log.append(f"“{name}”: merged {_n(merged, 'spelling')} that differed only by capital letters.")
    return pd.Series(text, dtype="str")
