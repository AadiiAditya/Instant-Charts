"""Read uploaded bytes into a raw grid. No interpretation of values happens here."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field

from openpyxl import load_workbook

from . import config

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old .xls and encrypted .xlsx
CORRUPT = "This Excel file couldn't be read. It may be damaged. Try re-saving it in Excel."


class LoadError(Exception):
    """A problem with the file, worded so it can be shown to the user as is."""


@dataclass
class RawTable:
    rows: list[list]
    notes: list[str] = field(default_factory=list)
    # Set by tables.py when a sheet holds several tables.
    name: str = ""
    section: str = ""  # heading that belongs in chart titles, such as "MTD"
    has_header: bool = False  # the first row is known to be the header


def is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def is_excel(data: bytes, filename: str) -> bool:
    """Decide by content, so a mislabelled file still opens. Rejects unusable files."""
    if not data.strip():
        raise LoadError("This file is empty.")
    if len(data) > config.MAX_UPLOAD_MB * 1024**2:
        raise LoadError(f"This file is larger than {config.MAX_UPLOAD_MB} MB.")
    if data.startswith(OLE_MAGIC):
        if "EncryptedPackage".encode("utf-16-le") in data:
            raise LoadError(
                "This workbook is password-protected. Remove the password and try again."
            )
        raise LoadError(
            "This is an older Excel file (.xls). Open it in Excel and save it as .xlsx."
        )
    if data.startswith(b"PK"):
        return True
    if filename.lower().endswith((".xlsx", ".xlsm")):
        raise LoadError(CORRUPT)
    return False


def _open_workbook(data: bytes, *, values: bool):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unzipped = sum(item.file_size for item in archive.infolist())
        if unzipped > config.MAX_UNZIPPED_MB * 1024**2:
            raise LoadError("This workbook is too large to process here.")
        return load_workbook(io.BytesIO(data), read_only=True, data_only=values)
    except LoadError:
        raise
    except Exception as exc:  # openpyxl raises many types on damaged files
        raise LoadError(CORRUPT) from exc


def list_sheets(data: bytes, filename: str) -> list[str]:
    """Visible worksheet names, or an empty list for a CSV file."""
    if not is_excel(data, filename):
        return []
    book = _open_workbook(data, values=True)
    names = [s.title for s in book.worksheets if s.sheet_state == "visible"]
    book.close()
    if not names:
        raise LoadError("This workbook has no visible worksheets.")
    return names


def load_table(data: bytes, filename: str, sheet: str | None = None) -> RawTable:
    if is_excel(data, filename):
        table = _read_excel(data, sheet)
    else:
        table = _read_csv(data)
    if not any(table.rows):
        raise LoadError(
            "This sheet is empty." if sheet else "This file has no data in it."
        )
    return table


def _trim(row: list) -> list:
    while row and is_blank(row[-1]):
        row.pop()
    return row


def _collect(rows) -> list[list]:
    """Trim trailing blanks and stop before a huge table exhausts memory."""
    out, cells = [], 0
    for row in rows:
        row = _trim(list(row))
        cells += len(row) + 1
        if cells > config.MAX_CELLS:
            raise LoadError(
                "This table is too large to process here. Try a file with fewer rows or columns."
            )
        out.append(row)
    while out and not out[-1]:
        out.pop()
    return out


# ---------------------------------------------------------------- Excel


def _is_percent_format(fmt) -> bool:
    # Ignore a % that is quoted or escaped: that is a literal, not a scale.
    return isinstance(fmt, str) and "%" in re.sub(r'"[^"]*"|\\.', "", fmt)


def _excel_value(cell):
    value = cell.value
    if type(value) in (int, float) and _is_percent_format(cell.number_format):
        # Excel stores 45% as 0.45. Emit what the user sees, like a CSV would.
        return f"{round(value * 100, 10)}%"
    return value


def _read_excel(data: bytes, sheet: str | None) -> RawTable:
    book = _open_workbook(data, values=True)
    try:
        ws = book[sheet] if sheet else book.worksheets[0]
        ws.reset_dimensions()  # some exporters record the wrong table size
        rows = _collect([_excel_value(c) for c in row] for row in ws.iter_rows())
        title = ws.title
    except LoadError:
        raise
    except Exception as exc:
        raise LoadError(CORRUPT) from exc
    finally:
        book.close()
    table = RawTable(rows)
    missing = _uncalculated_formulas(data, title, rows)
    if missing:
        table.notes.append(
            f"{missing:,} formula cells have no saved result, so they are treated as missing. "
            "Open and save the file in Excel to fix this."
        )
    return table


def _uncalculated_formulas(data: bytes, title: str, rows: list[list]) -> int:
    """Count formulas with no stored result (files written by software, not Excel)."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        has_formula = any(
            name.startswith("xl/worksheets/") and _contains(archive, name, (b"<f>", b"<f "))
            for name in archive.namelist()
        )
    if not has_formula:
        return 0
    book = _open_workbook(data, values=False)
    try:
        ws = book[title]
        ws.reset_dimensions()
        count = 0
        for r, row in enumerate(ws.iter_rows(values_only=True)):
            for c, value in enumerate(row):
                if isinstance(value, str) and value.startswith("="):
                    stored = rows[r][c] if r < len(rows) and c < len(rows[r]) else None
                    count += stored is None
        return count
    finally:
        book.close()


def _contains(archive: zipfile.ZipFile, name: str, needles: tuple[bytes, ...]) -> bool:
    tail = b""
    with archive.open(name) as stream:
        while chunk := stream.read(1 << 20):
            block = tail + chunk
            if any(n in block for n in needles):
                return True
            tail = block[-8:]
    return False


# ------------------------------------------------------------------ CSV


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    head = data[:4000]
    if head.count(0) > len(head) * 0.2:  # UTF-16 without its marker
        little = head[1::2].count(0) >= head[0::2].count(0)
        text = data.decode("utf-16-le" if little else "utf-16-be", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    sample = text[:4000]
    odd = sum(ch == "\ufffd" or (ord(ch) < 32 and ch not in "\t\r\n\f") for ch in sample)
    if odd > len(sample) * 0.05:
        raise LoadError("This doesn't look like a CSV file. Please upload a .csv or .xlsx file.")
    return text.replace("\0", "")


def _detect_delimiter(text: str) -> str:
    """Pick the delimiter that splits the first rows most consistently."""
    head = "\n".join(text[:200_000].splitlines()[:100])
    best, best_score = ",", (0.0, 0)
    for delimiter in (",", ";", "\t", "|"):
        widths = [
            len(row)
            for row in csv.reader(io.StringIO(head), delimiter=delimiter)
            if any(not is_blank(v) for v in row)
        ]
        split = Counter(w for w in widths if w > 1)
        if not split:
            continue
        width, hits = split.most_common(1)[0]
        score = (hits / len(widths), width)
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _read_csv(data: bytes) -> RawTable:
    text = _decode(data)
    csv.field_size_limit(config.MAX_UPLOAD_MB * 1024**2)
    try:
        # Excel's optional "sep=;" first line names the delimiter outright.
        hint = re.match(r"\s*sep=(.)\r?\n", text)
        if hint:
            text, delimiter = text[hint.end():], hint.group(1)
        else:
            delimiter = _detect_delimiter(text)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        return RawTable(_collect(reader))
    except csv.Error as exc:
        raise LoadError("This CSV file couldn't be read. Try re-exporting it.") from exc
