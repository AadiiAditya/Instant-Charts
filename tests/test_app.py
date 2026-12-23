"""Drive the real app: upload, untick, rename, undo, switch sheets."""

import json

import pytest
from helpers import xlsx
from streamlit.testing.v1 import AppTest

CSV = b"Region,Month,Revenue\n" + b"".join(
    f"{r},2024-{m:02d}-01,{v * m}\n".encode() for m in range(1, 7) for r, v in (("West", 50), ("East", 20))
)


def start(name, data):
    app = AppTest.from_file("../streamlit_app.py", default_timeout=20).run()
    app.file_uploader[0].set_value((name, data, "")).run()
    assert not app.exception
    return app


def figures(app):
    return [json.loads(c.proto.spec)["layout"]["title"]["text"] for c in app.get("plotly_chart")]


def summary(app):
    return next(m.value for m in app.markdown if "charts kept" in m.value)


@pytest.fixture
def app():
    return start("sales.csv", CSV)


def test_untick_and_bring_back(app):
    total = len(app.checkbox)
    assert total >= 3 and len(figures(app)) == total and app.button[0].disabled
    app.checkbox[0].uncheck().run()
    assert len(figures(app)) == total - 1
    assert summary(app).startswith(f"**{total - 1} of {total}")
    app.checkbox[0].check().run()
    assert len(figures(app)) == total and app.button[0].disabled


def test_title_edit_reaches_the_chart_and_can_be_cleared(app):
    original = app.text_input[0].value
    app.text_input[0].set_value("  Q1 <b>story</b> $5  ").run()
    assert "Q1 &lt;b&gt;story&lt;/b&gt; $5" in figures(app)[0]
    assert not app.button[0].disabled
    app.text_input[0].set_value("   ").run()
    assert app.text_input[0].value == original and original in figures(app)[0]
    assert app.button[0].disabled


def test_title_survives_untick(app):
    app.text_input[0].set_value("Mine").run()
    app.checkbox[0].uncheck().run()
    app.checkbox[0].check().run()
    assert app.text_input[0].value == "Mine" and "Mine" in figures(app)[0]


def test_undo_all(app):
    titles = [t.value for t in app.text_input]
    app.text_input[1].set_value("Mine").run()
    app.checkbox[0].uncheck().run()
    app.button[0].click().run()
    assert [t.value for t in app.text_input] == titles
    assert all(c.value for c in app.checkbox) and app.button[0].disabled


def test_all_unticked_warns(app):
    for i in range(len(app.checkbox)):
        app.checkbox[i].uncheck().run()
    assert len(app.warning) == 1 and summary(app).startswith("**0 of")


def test_edits_are_kept_per_sheet_and_cleared_by_a_new_file():
    def fill(book):
        for sheet in (book.active, book.create_sheet("Second")):
            sheet.append(["City", "Sales"])
            for row in (["Rome", 5], ["Oslo", 9], ["Bonn", 30]):
                sheet.append(row)

    app = start("book.xlsx", xlsx(fill))
    app.text_input[0].set_value("Mine").run()
    app.selectbox[0].select("Second").run()
    assert app.text_input[0].value != "Mine"
    app.selectbox[0].select("Sheet").run()
    assert app.text_input[0].value == "Mine" and "Mine" in figures(app)[0]
    app.file_uploader[0].set_value(("other.csv", CSV, "")).run()
    assert not app.exception and app.button[0].disabled


def test_bad_file_shows_a_message():
    app = start("bad.xlsx", b"nope")
    assert "damaged" in app.error[0].value


def test_downloads_follow_the_kept_charts(app):
    assert len(app.get("download_button")) == 2
    assert any("Includes the" in m.value for m in app.markdown)
    for i in range(len(app.checkbox)):
        app.checkbox[i].uncheck().run()
    assert len(app.get("download_button")) == 0


@pytest.fixture
def report():
    from test_tables import REPORT

    def fill(book):
        for row in REPORT:
            book.active.append(row)

    return start("report.xlsx", xlsx(fill))


def test_all_tables_are_charted_together(report):
    assert report.selectbox[0].value == -1
    titles = " ".join(figures(report))
    for part in ("USD by Item", "MTD: TOTAL", "TARGETS MTD: ACHIEVE %", "CASH: VALUE", "VALUE by Item"):
        assert part in titles
    assert len(report.get("download_button")) == 2
    report.checkbox[0].uncheck().run()
    report.text_input[-1].set_value("Last").run()
    assert not report.exception and "Last" in figures(report)[-1]
    report.button[0].click().run()
    assert all(c.value for c in report.checkbox) and "Last" not in figures(report)[-1]


def test_edits_carry_between_all_tables_and_one(report):
    report.selectbox[0].select(2).run()
    assert not report.exception and report.text_input[0].value == "TARGETS MTD: ACHIEVE % by Item"
    report.text_input[0].set_value("Mine").run()
    report.selectbox[0].select(1).run()
    assert "Mine" not in [t.value for t in report.text_input]
    report.selectbox[0].select(-1).run()
    assert "Mine" in [t.value for t in report.text_input]


def test_one_unusable_table_does_not_stop_the_rest(monkeypatch):
    from test_tables import REPORT

    from autochart import cleaning

    real = cleaning.clean

    def clean(raw):
        if raw.name == "MTD":
            raise ValueError("secret detail")
        return real(raw)

    monkeypatch.setattr(cleaning, "clean", clean)

    def fill(book):
        for row in REPORT:
            book.active.append(row)

    app = start("report.xlsx", xlsx(fill))
    assert "processed" in app.warning[0].value and "secret" not in app.warning[0].value
    assert len(figures(app)) >= 4


def test_confusing_sheet_warns_instead_of_charting():
    app = start("odd.csv", b"x,5\n7,y\nTOTAL,z\n3,4\na,9\n8,b\n")
    assert "misleading" in app.warning[0].value and figures(app) == []
