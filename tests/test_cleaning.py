import datetime as dt

import pandas as pd
import pytest
from helpers import logged, run_csv, run_xlsx, xlsx

from autochart.cleaning import clean
from autochart.loader import load_table


def column(values, name="X"):
    rows = "\n".join(f'"{v}",k{i}' for i, v in enumerate(values))
    table, _ = run_csv(f"{name},Key\n{rows}\n")
    return table, table.df[name]


def test_messy_report():
    table, cols = run_csv(
        "Sales report 2024,,,\n,,,\nRegion,Date,Sales,Sales\n"
        'West,01/15/2024,"$1,200.50",1\n,,,\nEast,01/20/2024,($500),2\n'
        "west,02/28/2024,N/A,3\nTotal,,$700.50,6\nSource: finance team,,,\n"
    )
    assert table.df.shape == (3, 4)
    assert list(table.df.columns) == ["Region", "Date", "Sales", "Sales (2)"]
    assert table.df["Sales"].sum() == pytest.approx(700.50)
    assert table.df["Sales"].isna().sum() == 1
    assert table.df["Region"].tolist() == ["West", "East", "West"]
    assert table.df["Date"].max() == pd.Timestamp("2024-02-28")
    assert table.units["Sales"] == "$"
    for text in ("title row", "blank row", "total", "footnote", "duplicate", "capital"):
        assert logged(table, text), text


@pytest.mark.parametrize(
    "values, expected",
    [
        (["1,234", "5,678"], [1234, 5678]),
        (["1,00,000", "2,50,000"], [100000, 250000]),
        (["1 234", "5\u00a0678"], [1234, 5678]),
        (["45%", "50%"], [45, 50]),
        (["USD 5", "7 USD"], [5, 7]),
        (["€5", "-€7"], [5, -7]),
        (["12-", "\u22123"], [-12, -3]),
        (["1.5e3", "2"], [1500, 2]),
        (["12,5", "3,25"], [12.5, 3.25]),
    ],
)
def test_number_formats(values, expected):
    assert column(values)[1].tolist() == expected


@pytest.mark.parametrize("values", [
    ["00123", "45678"], ["12345678901234567890", "2"], ["$5", "€7"], ["555-1234", "555-9999"],
    ["1.2.10", "1.3.11"], ["10-20", "20-30"],
])
def test_not_numbers_or_dates(values):
    assert column(values)[1].tolist() == values


def test_ninety_percent_rule():
    table, s = column([*range(19), "oops"])
    assert s.isna().sum() == 1 and logged(table, "oops")
    _, s = column([*range(8), "oops", "huh"])
    assert s.dtype == "str"


def test_na_is_a_label_in_text_but_missing_in_numbers():
    assert column(["NA", "EU", "NA"])[1].tolist() == ["NA", "EU", "NA"]
    assert column(["NA", "5", "6"])[1].isna().sum() == 1


@pytest.mark.parametrize(
    "values, expected, note",
    [
        (["13/01/2024", "02/03/2024"], "2024-03-02", "day/month"),
        (["01/13/2024", "02/03/2024"], "2024-02-03", None),
        (["01/02/2024", "02/03/2024"], "2024-02-03", "two ways"),
        (["2024-01-05", "2024-03-02T10:30:00Z"], "2024-03-02 10:30", None),
        (["5 Jan 2024", "2 March 2024"], "2024-03-02", None),
        (["Jan 5, 2024", "Mar 2, 2024"], "2024-03-02", None),
        (["Jan-24", "Mar-24"], "2024-03-01", None),
        (["Q1 2024", "Q2 2024"], "2024-04-01", None),
        (["1/13/24 3:05 PM", "2/3/24 12:00 AM"], "2024-02-03", None),
    ],
)
def test_date_formats(values, expected, note):
    table, s = column(values)
    assert s[1] == pd.Timestamp(expected)
    assert note is None or logged(table, note)


def test_excel_serials_need_a_date_name():
    assert column([45000, 45001], "Order Date")[1][0] == pd.Timestamp("2023-03-15")
    assert column([45000, 45001], "Sales")[1].tolist() == [45000, 45001]


def test_group_totals_removed_but_brand_kept():
    table, _ = run_csv("Region,Sales\nWest,1\nWest,2\nWest Total,3\nEast,4\nEast Total,4\nGrand Total,7\n")
    assert table.df["Sales"].sum() == 7
    table, _ = run_csv("Brand,Sales\nShell,1\nTotal,2\nBP,3\n")
    assert len(table.df) == 3


def test_headers():
    table, _ = run_csv("Region,2023,2024\nWest,1,2\nEast,3,4\n")
    assert list(table.df.columns) == ["Region", "2023", "2024"]
    table, _ = run_csv("West,10\nEast,20\n")
    assert len(table.df) == 2 and logged(table, "no header")
    table, _ = run_csv("West,2024-01-05\nEast,2024-01-06\n")
    assert len(table.df) == 2
    table, _ = run_csv(",Sales\n0,5\n1,6\n")
    assert list(table.df.columns) == ["Column 1", "Sales"]


def test_excel_types():
    table, cols = run_xlsx([
        ["When", "OK", "Mixed", "Err"],
        [dt.datetime(2024, 1, 5), True, 5, 1],
        [dt.datetime(2024, 1, 6), False, "abc", "#DIV/0!"],
    ])
    assert table.df["When"][1] == pd.Timestamp("2024-01-06")
    assert table.df["OK"].tolist() == [True, False]
    assert table.df["Mixed"].tolist() == ["5", "abc"]
    assert table.df["Err"].isna().sum() == 1


def test_excel_percent_cells_match_what_is_shown():
    def edit(book):
        for row in (["Margin"], [0.45], [0.07]):
            book.active.append(row)
        for r in (2, 3):
            book.active.cell(r, 1).number_format = "0%"

    table = clean(load_table(xlsx(edit), "f.xlsx"))
    assert table.df["Margin"].tolist() == [45, 7] and table.units == {"Margin": "%"}
