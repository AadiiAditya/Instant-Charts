import io

from openpyxl import Workbook

from autochart.cleaning import clean
from autochart.loader import load_table
from autochart.profiling import profile


def run_csv(text, encoding="utf-8"):
    data = text if isinstance(text, bytes) else text.encode(encoding)
    table = clean(load_table(data, "f.csv"))
    return table, {c.name: c for c in profile(table).columns}


def xlsx(edit):
    book = Workbook()
    edit(book)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def run_xlsx(rows):
    def fill(book):
        for row in rows:
            book.active.append(row)

    table = clean(load_table(xlsx(fill), "f.xlsx"))
    return table, {c.name: c for c in profile(table).columns}


def logged(table, text):
    return any(text in entry for entry in table.log)
