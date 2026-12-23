import datetime as dt

import pytest
from helpers import run_csv, xlsx

from autochart.charts import draw
from autochart.cleaning import clean
from autochart.loader import RawTable, load_table
from autochart.profiling import profile
from autochart.recommender import recommend
from autochart.tables import largest, split_tables

# A made-up store report: same shape as a real one, invented numbers.
REPORT = [
    ["DAILY REPORT"],
    ["SHOP 1", None, "DATE", dt.datetime(2026, 1, 5)],
    [],
    [None, "USD", "EUR"], ["RINGS", 900, 800], ["CHAINS", 40], ["INVOICES", 12, "88%"],
    [],
    ["MANUAL", "USD", "EUR"], ["RINGS", None, "-"], ["CHAINS"], ["INVOICES"],
    [],
    ["MTD", "TOTAL", "AVG / DAY"], ["RINGS", 9000, 1800], ["CHAINS", 400, 80], ["INVOICES", 60, 12],
    [],
    ["TARGETS"],
    ["MTD", "TARGET", "ACHIEVE %"], ["RINGS", 12000, "75%"], ["CHAINS", 320, "125%"],
    [],
    [None, "VALUE", "REMARKS"], ["CASH AS PER TILL", 500], ["COUNTED CASH", 498], ["DIFF.", -2, "-"],
    [],
    [None, "VALUE", "REMARKS"], ["CARD", 700], ["TERMINAL", 700], ["DIFF.", 0],
]


def split(rows):
    return split_tables(RawTable([list(r) for r in rows]))


def analyze(raw):
    table = clean(raw)
    result = profile(table)
    return table, result, recommend(table, result)


def test_report_is_split_and_named():
    tables = split(REPORT)
    assert [t.name for t in tables] == [
        "USD: RINGS, CHAINS…", "MTD", "TARGETS MTD", "CASH", "VALUE: CARD, TERMINAL…",
    ]
    notes = " ".join(tables[0].notes)
    assert "Found 6 separate tables" in notes and "MANUAL" in notes and "SHOP 1" in notes
    assert tables[largest(tables)].name == "MTD"
    assert [len(t.rows) - 1 for t in tables if t.name in ("MTD", "TARGETS MTD")] == [3, 2]


def test_unfilled_table_is_not_glued_onto_the_one_above():
    table, result, specs = analyze(split(REPORT)[0])
    assert table.df["Item"].tolist() == ["RINGS", "CHAINS", "INVOICES"]
    assert not result.confusing and specs[0].title == "USD by Item"


def test_totals_and_averages_of_unlike_items_are_flagged():
    tables = {t.name: analyze(t)[1].unlike_items for t in split(REPORT)}
    assert tables["MTD"] and tables["CASH"] and not tables["TARGETS MTD"]


def test_report_survives_excel():
    def fill(book):
        for row in REPORT:
            book.active.append(row)

    assert len(split_tables(load_table(xlsx(fill), "r.xlsx"))) == 5


def test_achievement_is_compared_with_100_percent():
    _, _, specs = analyze(next(t for t in split(REPORT) if t.name == "TARGETS MTD"))
    best = specs[0]
    assert best.title == "TARGETS MTD: ACHIEVE % by Item"
    assert best.reference == 100 and "Dashed line: 100% of target" in best.notes
    assert dict(zip(best.data["label"], best.data["value"])) == {"CHAINS": 125, "RINGS": 75}
    assert "Dashed line" in draw(best).to_json() and len(draw(best).layout.shapes) == 1


def test_report_values_are_not_combined_or_called_totals():
    _, _, specs = analyze(next(t for t in split(REPORT) if t.name == "MTD"))
    total = next(s for s in specs if "TOTAL" in s.title)
    assert total.title == "MTD: TOTAL by Item"
    assert dict(zip(total.data["label"], total.data["value"])) == {"RINGS": 9000, "CHAINS": 400, "INVOICES": 60}
    assert any("share a unit" in n for n in total.notes)
    assert all(s.kind != "donut" for s in specs)


def test_small_difference_row_is_not_a_unit_problem():
    rows = [["Check", "VALUE"], ["CASH", 87000], ["COUNTED", 87004], ["DIFF.", 4]]
    assert all("share a unit" not in n for s in analyze(RawTable(rows))[2] for n in s.notes)


def test_actual_against_target_columns():
    _, specs = None, analyze(RawTable([["Team", "Actual", "Target"], ["A", 50, 100], ["B", 90, 60]]))[2]
    best = specs[0]
    assert best.title == "Actual as % of Target by Team"
    assert best.data["value"].tolist() == [150, 50]


@pytest.mark.parametrize("rows", [
    # blank rows inside one table
    [["Region", "Sales"], ["West", 1], ["East", 2], [], ["West", 3], ["East", 4]],
    # text-only data row after a blank row
    [["Region", "Status"], ["West", 1], ["East", 2], [], ["West", "pending"], ["East", 4], ["West", 5]],
    # the same header repeated on each page
    [["Region", "Sales"], ["West", 1], ["East", 2], [], ["Region", "Sales"], ["North", 3], ["South", 4]],
    # title and details above a table
    [["Report"], ["By", "Bob"], [], ["Region", "Sales"], ["West", 1], ["East", 2]],
    # all text
    [["Name", "City"], ["Al", "Rome"], [], ["Bo", "Oslo"], ["Cy", "Bonn"], ["Di", "Bern"]],
    # a spacer column
    [["Region", "Sales", None, "Units", "Cost"], ["West", 1, None, 2, 3], ["East", 2, None, 5, 6]],
])
def test_ordinary_sheets_are_left_alone(rows):
    raw = RawTable(rows)
    assert split_tables(raw) == [raw]


def test_side_by_side_tables():
    tables = split([
        ["Region", "Sales", None, "Month", "Cost"],
        ["West", 1, None, "Jan", 7], ["East", 2, None, "Feb", 8],
        [None, None, None, "Mar", 9], [None, None, None, "Apr", 10],
    ])
    assert [t.rows[0] for t in tables] == [["Region", "Sales"], ["Month", "Cost"]]
    assert clean(tables[1]).df["Cost"].sum() == 34


def test_jumbled_sheet_gives_no_charts():
    _, result, specs = analyze(RawTable([["x", 5], [7, "y"], ["TOTAL", "z"], [3, 4], ["a", 9], [8, "b"]]))
    assert result.confusing and specs == []


def test_codes_and_bands_are_still_categories():
    _, columns = run_csv("Shop,Band,Sales\n001,18-24,5\n002,25-34,6\n001,18-24,8\n")
    assert not columns["Shop"].mixed and columns["Shop"].role == "Category"
    assert columns["Band"].role == "Category"
