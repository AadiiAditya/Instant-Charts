"""Find separate tables stacked on one sheet, as in a daily report.

Splitting an ordinary table by mistake is worse than missing a report, so a sheet is only split
when at least two places look like the top of a table and their headers differ.
"""

from __future__ import annotations

from collections import Counter

from .cleaning import DIFFERENCE, could_be_header, label
from .loader import RawTable, is_blank
from .parsing import MISSING, parse_numbers

MIN_TABLE_ROWS = 2
_SCAN = 20  # rows below a header to look at when judging it


def _filled(row: list) -> int:
    return sum(not is_blank(v) for v in row)


def _cell(row: list, i: int):
    return row[i] if i < len(row) else None


def _number(value) -> float | None:
    if is_blank(value) or isinstance(value, bool):
        return None
    return next(iter(parse_numbers(Counter([value])).values.values()), None)


def _is_title(rows: list[list], i: int) -> bool:
    """A lone text cell with nothing above it, such as TARGETS."""
    if not 0 <= i < len(rows) or _filled(rows[i]) != 1 or (i > 0 and _filled(rows[i - 1])):
        return False
    value = next(v for v in rows[i] if not is_blank(v))
    return isinstance(value, str) and _number(value) is None


def _starts_block(rows: list[list], i: int) -> bool:
    """Shaped like a header row: only text, with nothing directly above but a title."""
    row = rows[i]
    if not _filled(row) or (i > 0 and _filled(rows[i - 1]) and not _is_title(rows, i - 1)):
        return False
    if _filled(row) < 2 and not is_blank(_cell(row, 0)):
        return False
    if any(isinstance(v, str) and v.strip() and v.strip().casefold() in MISSING for v in row):
        return False
    return could_be_header(row)


def _is_header(rows: list[list], i: int) -> bool:
    if not _starts_block(rows, i):
        return False
    row, body = rows[i], []
    for below in rows[i + 1: i + 1 + _SCAN]:
        if not _filled(below):
            break
        body.append(below)
    columns = [c for c, v in enumerate(row) if c > 0 and not is_blank(v)]
    return len(body) >= MIN_TABLE_ROWS and any(
        _number(_cell(b, c)) is not None for b in body for c in columns
    )


def _column_names(row: list) -> tuple[str, ...]:
    """The names after the first cell, without trailing blanks."""
    names = ["" if is_blank(v) else label(v).casefold() for v in row[1:]]
    while names and not names[-1]:
        names.pop()
    return tuple(names)


def _find_headers(rows: list[list]) -> list[int]:
    starts = [i for i in range(len(rows)) if _is_header(rows, i)]
    # A table nobody filled in has no numbers to recognize it by, but its column names match
    # another table's. Missing it would glue it onto the table above.
    known = {_column_names(rows[i]) for i in starts} - {()}
    if known:
        sure = set(starts)
        starts = [i for i in range(len(rows))
                  if i in sure or (_column_names(rows[i]) in known and _starts_block(rows, i))]
    if len(starts) < 2:
        return starts
    # A data row with only text after a blank row can look like a header. Its first cell gives
    # it away: "West" also appears elsewhere in that column.
    tops = set(starts)
    seen = {label(r[0]).casefold() for i, r in enumerate(rows) if i not in tops and r and not is_blank(r[0])}
    return [i for i in starts if is_blank(_cell(rows[i], 0)) or label(rows[i][0]).casefold() not in seen]


def _side_by_side(rows: list[list]) -> list[list[list]]:
    """Split where an empty column separates tables that start or end on different rows."""
    width = max(map(len, rows), default=0)
    used = [any(not is_blank(_cell(r, c)) for r in rows) for c in range(width)]
    groups, start = [], None
    for c in range(width + 1):
        if c < width and used[c]:
            start = c if start is None else start
        elif start is not None:
            groups.append((start, c))
            start = None
    if len(groups) < 2 or any(b - a < 2 for a, b in groups):
        return [rows]
    parts = [[r[a:b] for r in rows] for a, b in groups]
    spans = []
    for part in parts:
        heads = _find_headers(part)
        if not heads:
            return [rows]
        spans.append((heads, max(i for i, r in enumerate(part) if _filled(r))))
    first, last = spans[0]
    # One table with a spacer column starts and ends on the same rows throughout.
    if all(heads == first and abs(end - last) < 2 for heads, end in spans[1:]):
        return [rows]
    return parts


_LINK_WORDS = {"and", "the", "for", "per", "total"}


def _shared_word(items: list[str]) -> str:
    """'CASH' for the rows CASH AS PER POS, PHYSICAL CASH and DIFF."""
    items = [x for x in items if not DIFFERENCE.match(x)]
    if len(items) < 2 or any(len(x.split()) < 2 for x in items):
        return ""
    others = [set(x.casefold().split()) for x in items[1:]]
    return next((w for w in items[0].split() if len(w) > 2 and w.isalpha()
                 and w.casefold() not in _LINK_WORDS and all(w.casefold() in o for o in others)), "")


def split_tables(raw: RawTable) -> list[RawTable]:
    """The sheet's tables, or the sheet unchanged when it holds just one."""
    found, outside = [], []
    for rows in _side_by_side(raw.rows):
        starts = _find_headers(rows)
        begins = [i - 1 if _is_title(rows, i - 1) else i for i in starts]
        for k, i in enumerate(starts):
            end = begins[k + 1] if k + 1 < len(starts) else len(rows)
            title = label(next(v for v in rows[i - 1] if not is_blank(v))) if begins[k] < i else ""
            body = rows[i + 1: end]
            while body and not _filled(body[-1]):
                body.pop()
            found.append((title, rows[i], body))
        outside += [r for r in rows[: begins[0] if begins else len(rows)] if _filled(r)]

    headers = {tuple("" if is_blank(v) else label(v).casefold() for v in h) for _, h, _ in found}
    if len(headers) < 2:  # none, one, or one table whose header repeats on every page
        return [raw]

    items = [{label(r[0]).casefold() for r in body if r and isinstance(r[0], str)} for _, _, body in found]
    tables, names, empty = [], Counter(), []
    for k, (title, header, body) in enumerate(found):
        first = "" if is_blank(_cell(header, 0)) else label(header[0])
        # "MTD | TOTAL" above the same items as "DTD | TARGET": the corner names the table,
        # not the column of items under it.
        shares_items = any(
            j != k and len(items[k] & other) >= max(2, len(items[k]) / 2)
            and (is_blank(_cell(found[j][1], 0)) or label(found[j][1][0]) != first)
            for j, other in enumerate(items)
        )
        section = " ".join(x for x in (title, first if shares_items else "") if x)
        if not first and not section:
            section = _shared_word([label(r[0]) for r in body if r and not is_blank(r[0])])
        name = section or first
        if not name:
            shown = [label(r[0]) for r in body if r and not is_blank(r[0])][:2]
            heading = next(label(v) for v in header if not is_blank(v))
            name = f"{heading}: {', '.join(shown)}…" if shown else heading
        names[name] += 1
        if names[name] > 1:
            name = f"{name} ({names[name]})"
        if not any(_number(v) for r in body for v in r[1:]):
            empty.append(name)
            continue
        header = list(header)
        if not first or shares_items:
            header[0] = "Item"
        tables.append(RawTable([header, *body], list(raw.notes), name=name, section=section, has_header=True))
    if not tables:
        return [raw]

    notes = [f"Found {len(found)} separate tables on this sheet. Each one is analyzed on its own."]
    if empty:
        notes.append(f"Skipped {len(empty)} with no numbers filled in: {', '.join(empty)}.")
    if outside:
        text = "; ".join(" ".join(label(v) for v in r if not is_blank(v)) for r in outside[:4])
        notes.append(f"Text outside the tables was left out: {text[:200]}.")
    for table in tables:
        table.notes += notes
    return tables


def largest(tables: list[RawTable]) -> int:
    """The table holding the most numbers, the best one to show first."""
    counts = [sum(_number(v) is not None for r in t.rows[1:500] for v in r) for t in tables]
    return counts.index(max(counts))
