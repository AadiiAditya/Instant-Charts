"""Turn the kept charts into a ZIP of PNG images or a PDF report, entirely in memory."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import re
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import TableBordersLayout, XPos, YPos
from fpdf.fonts import FontFace
from kaleido import Kaleido

from . import config
from .charts import compact, draw, full
from .cleaning import CleanTable
from .profiling import DatasetProfile, Role
from .recommender import ChartSpec


class ExportError(Exception):
    """A failed export, worded for the user."""


@dataclass
class Part:
    """One table and the charts kept from it."""

    specs: list[ChartSpec]
    table: CleanTable
    profile: DatasetProfile
    name: str = ""  # only needed when the report covers several tables


# ---------------------------------------------------------------- images

# Each render opens a browser. One at a time keeps a small server within its memory.
_one_browser = threading.Lock()


async def _render(figures: list) -> list[bytes]:
    # mathjax=False: it would be fetched from the internet, and "$5 to $9" is not a formula.
    async with Kaleido(n=1, mathjax=False, timeout=config.EXPORT_TIMEOUT) as browser:
        return [
            await browser.calc_fig(figure, opts={
                "format": "png", "width": config.EXPORT_WIDTH,
                "height": figure.layout.height, "scale": config.EXPORT_SCALE,
            })
            for figure in figures
        ]


def render_png(specs: list[ChartSpec]) -> list[bytes]:
    if not specs:
        raise ExportError("Keep at least one chart to export.")
    if not _one_browser.acquire(timeout=config.EXPORT_TIMEOUT):
        raise ExportError("The server is busy with other exports. Please try again in a minute.")
    try:
        limit = max(config.EXPORT_TIMEOUT, config.EXPORT_TIMEOUT_PER_CHART * len(specs))
        return asyncio.run(asyncio.wait_for(_render([draw(s) for s in specs]), limit))
    except Exception as exc:
        raise ExportError("The charts couldn't be turned into images. Please try again.") from exc
    finally:
        _one_browser.release()


# ------------------------------------------------------------------- zip


def safe_filename(text: str, fallback: str = "chart") -> str:
    """A name that Windows, macOS and Linux all accept."""
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', " ", text)
    text = re.sub(r"\s+", " ", text)[:80].strip(" .")
    return text or fallback


def build_zip(specs: list[ChartSpec], images: list[bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:  # PNGs are already compressed
        for i, (spec, image) in enumerate(zip(specs, images, strict=True), 1):
            archive.writestr(f"{i:02d} {safe_filename(spec.title)}.png", image)
    return out.getvalue()


# ------------------------------------------------------------------- pdf

# (regular, bold, fallback for other alphabets). The Linux fonts come from packages.txt.
_FONT_SETS = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
     "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/msyh.ttc"),
)
_INK, _MUTED, _LINE = (25, 25, 25), (102, 102, 102), (226, 226, 226)
_MARGIN = 16
_GAP, _MAX_GAP = 6, 30  # millimetres between charts


class _Report(FPDF):
    def __init__(self, name: str):
        super().__init__(format="A4")
        self.name = name
        self.family, self.unicode = "Helvetica", False
        for regular, bold, fallback in _FONT_SETS:
            if Path(regular).exists() and Path(bold).exists():
                self.add_font("Report", "", regular)
                self.add_font("Report", "B", bold)
                if Path(fallback).exists():
                    self.add_font("Fallback", "", fallback)
                    self.set_fallback_fonts(["Fallback"], exact_match=False)
                self.family, self.unicode = "Report", True
                break
        self.set_margins(_MARGIN, _MARGIN)
        self.set_auto_page_break(True, 18)
        self.set_title(self.text(f"Data report: {name}"))
        self.set_lang("en")
        self.alias_nb_pages()

    def text(self, value) -> str:  # type: ignore[override]
        """Built-in PDF fonts only cover Western European letters, so replace the rest."""
        value = re.sub(r"[\x00-\x1f\x7f]", " ", str(value))
        if self.unicode:
            return value
        value = value.translate(str.maketrans({"“": '"', "”": '"', "’": "'", "…": "...", "–": "-", "—": "-"}))
        return value.encode("latin-1", "replace").decode("latin-1")

    def font(self, size: float, bold: bool = False, color=_INK) -> None:
        self.set_font(self.family, "B" if bold else "", size)
        self.set_text_color(*color)

    def footer(self) -> None:
        self.set_y(-12)
        self.font(8, color=_MUTED)
        width = self.epw / 2
        self.cell(width, 5, _shorten(self, self.name, width - 4))
        self.cell(width, 5, f"Page {self.page_no()} of {{nb}}", align="R")

    def paragraph(self, value: str, size=10, bold=False, color=_INK, after=2.0) -> None:
        self.font(size, bold, color)
        self.multi_cell(0, size * 0.5, self.text(value), align="L",
                        new_x=XPos.LMARGIN, new_y=YPos.NEXT, wrapmode="WORD")
        self.ln(after)

    def heading(self, value: str) -> None:
        if self.get_y() > self.page_break_trigger - 30:  # don't strand a heading at the page end
            self.add_page()
        self.ln(3)
        self.paragraph(value, 13, bold=True)

    def grid(self, header: list[str], rows: list[list[str]], widths: tuple, numeric_from: int) -> None:
        self.font(9)
        self.set_draw_color(*_LINE)
        align = ["LEFT" if i < numeric_from else "RIGHT" for i in range(len(header))]
        with self.table(
            col_widths=widths, text_align=align, line_height=5, padding=(1.2, 1.5),
            borders_layout=TableBordersLayout.HORIZONTAL_LINES,
            headings_style=FontFace(emphasis="BOLD", color=_MUTED),
        ) as table:
            for row in (header, *rows):
                table.row([self.text(v) for v in row])
        self.ln(2)


def _shorten(pdf: _Report, value: str, width: float) -> str:
    value = pdf.text(value)
    if pdf.get_string_width(value) <= width:
        return value
    while value and pdf.get_string_width(value + "...") > width:
        value = value[:-1]
    return value.rstrip() + "..."


def _day(value) -> str:
    return str(value) if isinstance(value, int) else f"{value.day} {value:%b} {value.year}"


def overview(profile: DatasetProfile) -> str:
    rows, columns = profile.rows, len(profile.columns)
    text = f"{rows:,} row{'' if rows == 1 else 's'} and {columns} column{'' if columns == 1 else 's'}"
    dates = profile.by_role(Role.DATE)
    if dates:
        d = dates[0]
        text += f", with {d.name} from {_day(d.stats['min'])} to {_day(d.stats['max'])}"
    cells = profile.missing_cells
    if cells:
        share = 100 * cells / (rows * columns)
        shown = f"{share:.1f}%" if share >= 0.1 else "under 0.1%"
        text += f". {cells:,} value{' is' if cells == 1 else 's are'} missing ({shown} of all cells)."
    else:
        text += ". No values are missing."
    return text


def _summary(pdf: _Report, parts: list[Part], sheet: str | None, notes: list[str]) -> None:
    several = len(parts) > 1
    charts = sum(len(p.specs) for p in parts)
    pdf.add_page()
    pdf.paragraph("Data report", 11, color=_MUTED, after=0.5)
    pdf.paragraph(pdf.name, 20, bold=True, after=1)
    details = [f"Sheet: {sheet}"] if sheet else []
    details += [f"{len(parts)} tables"] if several else []
    details += [f"Created {_day(dt.date.today())}", f"{charts} chart{'' if charts == 1 else 's'}"]
    pdf.paragraph("  |  ".join(details), 9, color=_MUTED, after=4)
    if not several:
        pdf.paragraph(overview(parts[0].profile))

    def named(part: Part, column: str) -> str:
        return f"{part.name}: {column}" if several else column

    limit = config.MAX_SUMMARY_ROWS * (3 if several else 1)
    measures = [(p, c) for p in parts for c in p.profile.by_role(Role.MEASURE)]
    if measures:
        pdf.heading("Numbers at a glance")
        shown = measures[:limit]
        header = ["Column", "Total", "Average", "Lowest", "Highest", "Missing"]
        rows = [
            [named(p, c.name),
             compact(c.stats["sum"], c.unit) if c.aggregation == "sum" and not p.profile.unlike_items else "",
             "" if p.profile.unlike_items else compact(c.stats["mean"], c.unit),
             full(c.stats["min"], c.unit), full(c.stats["max"], c.unit), f"{c.missing:,}"]
            for p, c in shown
        ]
        # A column with nothing in it is only noise.
        keep = [i for i in range(len(header)) if i not in (1, 2) or any(r[i] for r in rows)]
        widths = (30, 14, 14, 16, 16, 10)
        pdf.grid([header[i] for i in keep], [[r[i] for i in keep] for r in rows],
                 tuple(widths[i] for i in keep), 1)
        _and_more(pdf, len(measures) - limit)
        if any(p.profile.unlike_items for p, _ in shown):
            pdf.paragraph("Totals and averages are left out where a table's rows may not share a unit, "
                          "such as money next to counts.", 8, color=_MUTED)
        if any(c.aggregation != "sum" and not p.profile.unlike_items for p, c in shown):
            pdf.paragraph("Totals are left blank where adding the values up isn't meaningful or isn't "
                          "clearly safe, such as prices, rates and scores.", 8, color=_MUTED)

    # Names that never repeat aren't groups: "DIAMONDS (1), GOLD (1)" says nothing.
    groups = [(p, c) for p in parts for c in p.profile.by_role(Role.CATEGORY)
              if c.stats.get("top") and max(c.stats["top"].values()) > 1]
    if groups:
        pdf.heading("Groups")
        pdf.grid(
            ["Column", "Most common", "Different values", "Missing"],
            [
                [named(p, c.name),
                 ", ".join(f"{str(k)[:40]} ({n:,})" for k, n in list(c.stats["top"].items())[:3]),
                 f"{c.unique:,}", f"{c.missing:,}"]
                for p, c in groups[:limit]
            ],
            (26, 46, 17, 11), 2,
        )
        _and_more(pdf, len(groups) - limit)

    pdf.heading("How the data was prepared")
    notes = notes or ["Nothing needed fixing."]
    for note in notes[: config.MAX_SUMMARY_NOTES]:
        pdf.paragraph(f"\u00b7  {note}", 9, after=0.8)
    _and_more(pdf, len(notes) - config.MAX_SUMMARY_NOTES)


def _and_more(pdf: _Report, count: int) -> None:
    if count > 0:
        pdf.paragraph(f"And {count:,} more.", 8, color=_MUTED)


def build_pdf(
    parts: list[Part], images: list[bytes], name: str, sheet: str | None = None,
    notes: list[str] | None = None,
) -> bytes:
    """`images` holds every part's charts in order. `notes` says how the data was prepared."""
    pdf = _Report(name)
    _summary(pdf, parts, sheet, parts[0].table.log if notes is None else notes)
    specs = [s for p in parts for s in p.specs]
    room = pdf.page_break_trigger - pdf.t_margin
    pages: list[list] = []
    left = 0.0
    for spec, image in zip(specs, images, strict=True):
        height = pdf.epw * draw(spec).layout.height / config.EXPORT_WIDTH
        scale = min(1, room / height)
        if not pages or height * scale + _GAP > left:
            pages.append([])
            left = room + _GAP
        pages[-1].append((spec, image, pdf.epw * scale, height * scale))
        left -= height * scale + _GAP
    for page in pages:
        pdf.add_page()
        # Share out spare space between charts so pages don't look top-heavy.
        spare = room - sum(height for *_, height in page)
        gap = min(_MAX_GAP, spare / max(1, len(page) - 1))
        y = pdf.t_margin
        for spec, image, width, height in page:
            pdf.image(io.BytesIO(image), x=pdf.l_margin, y=y, w=width, h=height,
                      alt_text=pdf.text(spec.title))
            y += height + gap
    return bytes(pdf.output())
