import io
import zipfile

import pytest
from helpers import run_csv
from PIL import Image

from autochart import config, export
from autochart.cleaning import clean
from autochart.loader import load_table
from autochart.profiling import profile
from autochart.recommender import recommend


@pytest.fixture(scope="module")
def data():
    rows = "".join(f"{r},2024-{m:02d}-01,${v * m}\n" for m in range(1, 13) for r, v in (("Zürich", 50), ("東京", 20)))
    table = clean(load_table(("Region “A”,Month,Revenue\n" + rows).encode(), "f.csv"))
    result = profile(table)
    specs = recommend(table, result)
    specs[0].title = "A/B: costs $5 to $9?"
    return table, result, specs


@pytest.fixture(scope="module")
def images(data):
    return export.render_png(data[2])


def test_images_are_high_resolution_and_not_blank(images):
    for image in images:
        picture = Image.open(io.BytesIO(image))
        assert picture.format == "PNG" and picture.width == config.EXPORT_WIDTH * config.EXPORT_SCALE
        assert len(picture.convert("RGB").resize((200, 100)).getcolors(20_000)) > 10


def test_zip(data, images):
    archive = zipfile.ZipFile(io.BytesIO(export.build_zip(data[2], images)))
    names = archive.namelist()
    assert archive.testzip() is None and len(set(names)) == len(data[2])
    assert names[0] == "01 A B costs $5 to $9.png"


def test_pdf_has_every_chart(data, images):
    table, result, specs = data
    pdf = export.build_pdf([export.Part(specs, table, result)], images, "Zürich 東京.csv", "Sheet")
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Subtype /Image") >= len(specs)


def test_pdf_without_system_fonts(data, images, monkeypatch):
    monkeypatch.setattr(export, "_FONT_SETS", ())
    table, result, specs = data
    assert export.build_pdf([export.Part(specs, table, result)], images, "Zürich 東京.csv").startswith(b"%PDF")


def test_failure_is_a_plain_message_and_does_not_block_the_next(data, monkeypatch):
    async def broken(figures):
        raise RuntimeError("secret detail")

    with monkeypatch.context() as m:
        m.setattr(export, "_render", broken)
        with pytest.raises(export.ExportError, match="couldn't be turned into images"):
            export.render_png(data[2])
    assert not export._one_browser.locked()
    with pytest.raises(export.ExportError, match="at least one"):
        export.render_png([])


def test_overview():
    table, _ = run_csv("Year,Sales\n2021,5\n2022,\n2023,7\n")
    assert export.overview(profile(table)) == (
        "3 rows and 2 columns, with Year from 2021 to 2023. 1 value is missing (16.7% of all cells)."
    )


@pytest.mark.parametrize("text, name", [("a/b\\c:d", "a b c d"), ("..", "chart"), ("x" * 200, "x" * 80), ("日本", "日本")])
def test_safe_filename(text, name):
    assert export.safe_filename(text) == name


def test_pdf_covering_several_tables(data, images, monkeypatch):
    table, result, specs = data
    parts = [export.Part(specs, table, result, "One"), export.Part(specs, table, result, "Two")]
    # Count placements: identical pictures are stored in the file only once.
    placed, real = [], export._Report.image
    monkeypatch.setattr(export._Report, "image", lambda *a, **k: placed.append(1) or real(*a, **k))
    assert export.build_pdf(parts, images * 2, "f.csv", None, ["A note"]).startswith(b"%PDF")
    assert len(placed) == 2 * len(specs)
