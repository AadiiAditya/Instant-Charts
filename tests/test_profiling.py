import pytest
from helpers import run_csv

from autochart.profiling import Role


def role(name, values):
    rows = "\n".join(f'"{v}",k{i}' for i, v in enumerate(values))
    return run_csv(f"{name},Key\n{rows}\n")[1][name]


@pytest.mark.parametrize(
    "name, values, expected",
    [
        ("Order ID", [101, 205, 309], Role.IDENTIFIER),
        ("customerId", ["a1", "b2", "c3"], Role.IDENTIFIER),
        ("ZIP", [90210, 10001, 60601], Role.IDENTIFIER),
        ("Latitude", [40.1, 41.2, 42.3], Role.IDENTIFIER),
        ("Row", range(1, 15), Role.IDENTIFIER),
        ("Region", ["W", "E", "W"], Role.CATEGORY),
        ("Store", [1, 2, 1, 3], Role.CATEGORY),
        ("City", [f"City {i}x" for i in range(40)], Role.TEXT),
        ("Comment", ["word " * 30, "text " * 30], Role.TEXT),
        ("Active", ["Yes", "no", "yes"], Role.YES_NO),
        ("Flag", [0, 1, 1], Role.YES_NO),
        ("Currency", ["USD", "USD"], Role.CONSTANT),
        ("Number of orders", [5, 9, 7], Role.MEASURE),
        ("Units per week", [5, 9, 7], Role.MEASURE),
    ],
)
def test_roles(name, values, expected):
    assert role(name, values).role == expected


def test_year_is_a_date():
    column = role("Fiscal Year", [2022, 2023, 2024])
    assert column.role == Role.DATE and column.is_year


@pytest.mark.parametrize(
    "name, values, expected",
    [
        ("Revenue", [100, 250, 75], "sum"),
        ("Quantity", [1, 5, 3], "sum"),
        ("Total Price", [10, 20, 35], "sum"),
        ("Unit Price", [1.5, 2.5, 9], "average"),
        ("Unit cost", [1.5, 2.5, 9], "average"),
        ("Rating", [1, 5, 3], "average"),
        ("Revenue per user", [1, 5, 3], "average"),
        ("Sales Growth", [1, 5, 3], "average"),
        ("Sales", ["10%", "20%", "15%"], "average"),
        ("Wibble", [1, 5, 3], "average"),
    ],
)
def test_aggregation(name, values, expected):
    assert role(name, values).aggregation == expected


def test_stats_and_missing():
    column = role("Sales", [10, "", 30, 20])
    assert column.stats["sum"] == 60 and column.stats["median"] == 20
    assert column.missing == 1 and column.missing_pct == 25.0
