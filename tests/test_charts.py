import numpy as np
import pandas as pd
import pytest
from helpers import run_csv

from autochart import config
from autochart.charts import compact, draw, full, table_view
from autochart.profiling import profile
from autochart.recommender import Kind, bin_edges, candidates, natural_order, recommend


def build(frame, chosen=False):
    table, _ = run_csv(pd.DataFrame(frame).to_csv(index=False))
    return (recommend if chosen else candidates)(table, profile(table))


def find(specs, kind, *columns):
    return next((s for s in specs if s.kind is kind and set(s.columns) == set(columns)), None)


def sales(n=365):
    rng = np.random.default_rng(1)
    units = rng.integers(1, 50, n)
    return pd.DataFrame({
        "Order ID": np.arange(n) * 7 + 100,
        "Date": pd.date_range("2024-01-01", periods=n).strftime("%Y-%m-%d"),
        "Region": rng.choice(["West", "East", "North"], n, p=[0.6, 0.3, 0.1]),
        "Units": units,
        "Revenue": units * 10 + rng.integers(0, 90, n),
        "Rating": rng.integers(10, 50, n) / 10,
    })


def test_values_match_pandas():
    df = sales()
    specs = build(df)
    donut = find(specs, Kind.DONUT, "Region", "Revenue").data
    expected = df.groupby("Region")["Revenue"].sum()
    assert dict(zip(donut["label"], donut["value"])) == expected.to_dict()
    assert donut["share"].sum() == pytest.approx(1)
    bar = find(specs, Kind.BAR, "Region", "Rating")
    assert bar.title == "Average Rating by Region"
    means = df.groupby("Region")["Rating"].mean()
    assert dict(zip(bar.data["label"], bar.data["value"])) == pytest.approx(means.to_dict())
    line = find(specs, Kind.LINE, "Date", "Revenue")
    months = df.groupby(pd.to_datetime(df["Date"]).dt.to_period("W"))["Revenue"].sum()
    assert line.data["value"].tolist() == months.tolist()
    histogram = find(specs, Kind.HISTOGRAM, "Rating").data
    assert histogram["count"].sum() == len(df)


def test_selection_limits():
    df = sales()
    for i in range(6):
        df[f"Cost {'abcdef'[i]}"] = np.random.default_rng(i).integers(0, 999, len(df))
    chosen = build(df, chosen=True)
    assert 6 <= len(chosen) <= config.MAX_CHARTS
    kinds = [s.kind for s in chosen]
    assert max(map(kinds.count, kinds)) <= config.MAX_PER_KIND
    used = [c for s in chosen for c in s.columns]
    assert max(map(used.count, used)) <= config.MAX_PER_COLUMN
    pairs = [s.columns for s in chosen if s.kind in (Kind.BAR, Kind.DONUT)]
    assert len(pairs) == len(set(pairs))
    assert "Order ID" not in used
    assert len({s.id for s in chosen}) == len(chosen)


@pytest.mark.parametrize("days, unit", [(30, "day"), (300, "week"), (700, "month"), (3000, "quarter"), (9000, "year")])
def test_line_periods_stay_readable(days, unit):
    dates = pd.date_range("2000-01-01", periods=days)
    line = find(build({"Date": dates, "Sales": np.arange(days) % 17 + 1.5}), Kind.LINE, "Date", "Sales")
    assert line.title.endswith(f"by {unit}")
    assert len(line.data) <= config.MAX_LINE_POINTS
    assert line.data["value"].sum() == pytest.approx((np.arange(days) % 17 + 1.5).sum())


def test_incomplete_last_period_is_flagged_only_when_true():
    def notes(dates):
        n = len(dates)
        return find(build({"Date": dates, "Sales": np.arange(n) + 5.5}), Kind.LINE, "Date", "Sales").notes

    assert "last month is incomplete" in notes(pd.date_range("2022-01-01", "2023-12-10"))[0]
    assert notes(pd.date_range("2022-01-01", "2023-12-31")) == []
    assert notes(pd.date_range("2020-01-01", periods=30, freq="MS")) == []


def test_gaps_are_mentioned():
    dates = [d for d in pd.date_range("2024-01-01", periods=30) if d.day != 9]
    line = find(build({"Date": dates, "Sales": np.arange(29) + 5.5}), Kind.LINE, "Date", "Sales")
    assert line.notes == ["1 day with no data"]


def test_years_and_two_dates():
    line = find(build({"Year": [2021, 2022, 2023], "Sales": [5, 7, 6]}), Kind.LINE, "Year", "Sales")
    assert line.title == "Sales by year" and line.data["label"].tolist() == ["2021", "2022", "2023"]
    assert find(build({"Date": ["2024-01-01", "2024-01-02"], "Sales": [5, 7]}), Kind.LINE, "Date", "Sales") is None


def names(n):
    return [f"City {chr(65 + i)}" for i in range(n)]


def test_many_bars_fold_into_the_rest_for_totals_only():
    values = [i * 10 + 1 for i in range(20)]
    total = find(build({"City": names(20) * 2, "Sales": values * 2}), Kind.BAR, "City", "Sales")
    assert len(total.data) == 11 and total.has_rest and total.horizontal
    assert total.data["value"].sum() == 2 * sum(values)
    average = find(build({"City": names(20) * 2, "Rating": values * 2}), Kind.BAR, "City", "Rating")
    assert len(average.data) == 10 and not average.has_rest and "Top 10 of 20" in average.notes


def test_bar_direction():
    def horizontal(labels):
        return find(build({"Team": labels, "Sales": range(5, 5 + len(labels))}), Kind.BAR, "Team", "Sales").horizontal

    assert not horizontal(["Red", "Blue", "Pink"])
    assert horizontal(["Red", "Blue", "A long team name"])
    assert horizontal(["Ax", "Bo", "Cy", "Di", "Ed", "Fi", "Gu"])


@pytest.mark.parametrize("values, allowed", [
    ([50, 30, 20], True), ([50, 30, -5], False), ([500, 300, 2], False), ([33, 33, 34], False),
    ([9, 8, 7, 6, 5, 4, 30], False),
])
def test_donut_rules(values, allowed):
    specs = build({"City": names(len(values)), "Sales": values})
    assert (find(specs, Kind.DONUT, "City", "Sales") is not None) == allowed
    assert find(specs, Kind.BAR, "City", "Sales") is not None


def test_scatter_rules():
    x = np.arange(5000) + 0.5
    noise = np.random.default_rng(0).normal(0, 900, 5000)
    spec = find(build({"Height": x, "Weight": x + noise}), Kind.SCATTER, "Height", "Weight")
    assert len(spec.data) == config.MAX_SCATTER_POINTS and "Strong positive" in spec.notes[0]
    assert find(build({"Height": x, "Weight": x * 2}), Kind.SCATTER, "Height", "Weight") is None
    assert find(build({"Height": x[:19], "Weight": noise[:19]}), Kind.SCATTER, "Height", "Weight") is None


@pytest.mark.parametrize("values, whole", [
    (np.arange(100), True), (np.random.default_rng(0).normal(0, 1e-5, 999), False),
    (np.random.default_rng(0).lognormal(9, 1, 999), False), (np.array([0, 10**9, 5]), True),
    (np.array([1e6 + 0.1, 1e6 + 0.2, 1e6 + 0.3]), False),
])
def test_bins(values, whole):
    edges = bin_edges(values, whole)
    assert 2 <= len(edges) <= config.MAX_BINS + 1
    assert np.histogram(values, edges)[0].sum() == len(values)


def test_outliers_are_trimmed_and_counted():
    values = [*range(200), 10**6]
    spec = find(build({"Sales": values}), Kind.HISTOGRAM, "Sales")
    hidden = len(values) - spec.data["count"].sum()
    assert hidden > 0 and spec.notes[0].startswith(f"{hidden} extreme")


def test_natural_order():
    assert natural_order(["Mar", "Jan", "Feb"]) == ["Jan", "Feb", "Mar"]
    assert natural_order(["10", "2", "1"]) == ["1", "2", "10"]
    assert natural_order(["65+", "18-24", "<18"]) == ["<18", "18-24", "65+"]
    assert natural_order(["West", "East"]) is None
    assert natural_order(["May", "Bob"]) is None


def test_without_measures_rows_are_counted():
    specs = build({"City": ["Rome", "Oslo", "Rome"]}, chosen=True)
    assert specs[0].title == "Number of rows by City"
    assert build({"A": ["x", "x"]}, chosen=True) == []


def test_population_is_not_summed_over_years():
    df = {"Country": ["Fiji", "Peru"] * 3, "Year": [2021, 2021, 2022, 2022, 2023, 2023], "Population": [1, 30, 1, 32, 1, 34]}
    assert find(build(df), Kind.BAR, "Country", "Population").data["value"].tolist() == [32, 1]


def test_every_chart_draws_and_escapes_file_text():
    df = sales().rename(columns={"Region": "<b>Region</b>", "Revenue": "Revenue <a href='x'>"})
    df["<b>Region</b>"] = df["<b>Region</b>"].replace("West", "<i>W</i> %{x}")
    specs = build(df)
    assert {s.kind for s in specs} == set(Kind)
    for spec in specs:
        rendered = draw(spec).to_json()
        assert "<i>W" not in rendered and "\\u003ci\\u003eW" not in rendered
        assert "<a href" not in rendered and "\\u003ca href" not in rendered
        assert len(table_view(spec)) == len(spec.data)


@pytest.mark.parametrize("value, unit, short, long", [
    (1234567, "$", "$1.2M", "$1,234,567"), (-15500, "$", "-$15.5k", "-$15,500"),
    (12.345, "%", "12.35%", "12.35%"), (999999, None, "1M", "999,999"), (0, None, "0", "0"), (737.7, "$", "$737.70", "$737.70"),
    (2500, "USD", "2,500 USD", "2,500 USD"), (3.5e9, None, "3.5B", "3,500,000,000"),
])
def test_number_labels(value, unit, short, long):
    assert (compact(value, unit), full(value, unit)) == (short, long)
