import pytest
from helpers import run_csv, xlsx

from autochart.cleaning import clean
from autochart.loader import OLE_MAGIC, LoadError, list_sheets, load_table


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "cp1252"])
def test_encodings(encoding):
    table, _ = run_csv("City,Sales\nMálaga,10\nZürich,20\n", encoding)
    assert table.df["City"].tolist() == ["Málaga", "Zürich"]
    assert table.df["Sales"].sum() == 30


@pytest.mark.parametrize("sep", [",", ";", "\t", "|"])
def test_delimiters(sep):
    table, _ = run_csv(f"City{sep}Sales\nRome{sep}10\nOslo{sep}20\n")
    assert list(table.df.columns) == ["City", "Sales"]


def test_semicolons_with_decimal_commas():
    table, _ = run_csv("City;Sales\nRome;1.234,50\nOslo;20,25\nBonn;3,10\n")
    assert table.df["Sales"].sum() == pytest.approx(1257.85)


def test_uneven_rows_and_quoted_commas():
    table, _ = run_csv('A,B,C\n1,"x, y",3\n4\n5,z,6,extra\n')
    assert table.df.shape == (3, 4)
    assert table.df["B"][0] == "x, y"


@pytest.mark.parametrize(
    "data, name, message",
    [
        (b"", "a.csv", "empty"),
        (b"  \n \n", "a.csv", "empty"),
        (b",,,\n,,\n", "a.csv", "no data"),
        (b"not a workbook", "a.xlsx", "damaged"),
        (b"PK\x03\x04broken", "a.xlsx", "damaged"),
        (OLE_MAGIC + b"\0" * 99, "a.xlsx", "older Excel"),
        (OLE_MAGIC + "EncryptedPackage".encode("utf-16-le"), "a.xlsx", "password"),
        (bytes(range(1, 32)) * 50, "a.csv", "doesn't look like"),
        (b"A,B\n", "a.csv", "no rows"),
    ],
)
def test_bad_files_get_plain_messages(data, name, message):
    with pytest.raises(LoadError, match=message):
        clean(load_table(data, name))


def test_sheets_skip_hidden_and_load_by_name():
    def edit(book):
        book.active.title = "One"
        book.active.append(["A"])
        two = book.create_sheet("Two")
        two.append(["B", "C"])
        two.append([1, 2])
        book.create_sheet("Secret").sheet_state = "hidden"

    data = xlsx(edit)
    assert list_sheets(data, "f.xlsx") == ["One", "Two"]
    assert load_table(data, "f.xlsx", "Two").rows[0] == ["B", "C"]


def test_empty_sheet():
    with pytest.raises(LoadError, match="empty"):
        load_table(xlsx(lambda b: None), "f.xlsx", "Sheet")


def test_uncalculated_formulas_are_reported():
    def edit(book):
        for row in (["A", "B"], [1, "=A2*2"], [2, "=A3*2"]):
            book.active.append(row)

    assert "2 formula cells" in load_table(xlsx(edit), "f.xlsx").notes[0]
