"""Auto-chart: upload a spreadsheet, get charts. This file holds the interface only."""

import logging
import re
from dataclasses import dataclass, replace

import streamlit as st

from autochart import config
from autochart.charts import draw, table_view
from autochart.cleaning import CleanTable, clean
from autochart.export import ExportError, Part, build_pdf, build_zip, render_png, safe_filename
from autochart.loader import LoadError, RawTable, list_sheets, load_table
from autochart.profiling import DatasetProfile, Role, profile
from autochart.recommender import ChartSpec, recommend
from autochart.tables import largest, split_tables

log = logging.getLogger("autochart")
PREVIEW_ROWS = 100
MAX_TITLE = 120


def plain(text: str) -> str:
    """Show names from the file literally rather than as Markdown or LaTeX."""
    return re.sub(r"([\\`*_{}\[\]<>()#+\-!|$~:])", r"\\\1", text)


def explain(exc: Exception) -> str:
    """A message for the user, never a stack trace."""
    if isinstance(exc, LoadError):
        return str(exc)
    # Log only the error type and place: messages can contain the user's data.
    tb = exc.__traceback__
    while tb.tb_next:
        tb = tb.tb_next
    log.error("%s at %s:%s", type(exc).__name__, tb.tb_frame.f_code.co_filename, tb.tb_lineno)
    return "Something in this file couldn't be processed. Try re-saving it, or upload a simpler version."


def friendly(action, *args):
    """Run a step on user data. Any failure becomes a message."""
    try:
        return action(*args)
    except Exception as exc:
        st.error(plain(explain(exc)))
    st.stop()


@dataclass
class View:
    """One table as shown on the page."""

    key: str | None  # edits are stored under this
    name: str
    table: CleanTable | None = None
    result: DatasetProfile | None = None
    charts: list = ()  # (spec, figure) pairs
    problem: str = ""  # why it has no charts


def find_tables(data: bytes, filename: str, sheet: str | None):
    return split_tables(load_table(data, filename, sheet))


def analyze(raw: RawTable):
    table = clean(raw)
    result = profile(table)
    specs = recommend(table, result)
    return table, result, [(spec, draw(spec)) for spec in specs]


def why_no_charts(result: DatasetProfile) -> str:
    if result.confusing:
        return ("This doesn't look like a simple table, so no charts were drawn: they would be misleading. "
                "Charts need column names in one row, with one kind of value under each.")
    return "No columns in this table can be charted. It needs dates, groups or numbers that vary."


def view_all(tables: list[RawTable], keys: list[str]) -> list[View]:
    """Every table on the sheet. One bad table doesn't stop the rest."""
    views = []
    for raw, key in zip(tables, keys):
        try:
            table, result, charts = analyze(raw)
            views.append(View(key, raw.name, table, result, charts[: config.MAX_CHARTS_TOGETHER],
                              "" if charts else why_no_charts(result)))
        except Exception as exc:
            views.append(View(key, raw.name, problem=explain(exc)))
    return views


def remember(key, action, *args):
    """Keep results in this visitor's session. st.cache_data is shared by all visitors."""
    store = st.session_state.setdefault("results", {})
    if key not in store:
        store[key] = action(*args)
    return store[key]


# ---- Reviewing charts. Edits are stored per sheet as {chart id: {"keep": bool, "title": str}}.
# They live outside the widgets because Streamlit forgets a widget's value once it is off screen,
# for example after switching sheets.


def edits_for(sheet: str | None) -> dict:
    return st.session_state.setdefault("edits", {}).setdefault(sheet, {})


def save_edit(sheet: str | None, spec: ChartSpec, name: str, key: str) -> None:
    value = st.session_state[key]
    edit = edits_for(sheet).setdefault(spec.id, {})
    if name == "title":
        value = value.strip()
    unchanged = value == (True if name == "keep" else spec.title) or value == ""
    if unchanged:
        edit.pop(name, None)
    else:
        edit[name] = value
    if not edit:
        edits_for(sheet).pop(spec.id)
    # Clearing the box brings the original title back, so show it there again.
    if name == "title" and value == "":
        st.session_state[key] = spec.title


def reset_edits(sheets: list) -> None:
    for sheet in sheets:
        edits_for(sheet).clear()
    # New widget keys make every tick and title box start again from its original value.
    st.session_state["resets"] = st.session_state.get("resets", 0) + 1


def reviewed(spec: ChartSpec, sheet: str | None) -> tuple[bool, ChartSpec]:
    """Whether the chart is kept, and the chart with any new title."""
    edit = edits_for(sheet).get(spec.id, {})
    return edit.get("keep", True), replace(spec, title=edit.get("title", spec.title))


def show_chart(original: ChartSpec, figure, sheet: str | None, key: str) -> None:
    keep, spec = reviewed(original, sheet)
    key = f"{key}-{st.session_state.get('resets', 0)}"
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.checkbox(
                "Keep", value=keep, key=f"keep-{key}", width="content",
                on_change=save_edit, args=(sheet, original, "keep", f"keep-{key}"),
            )
            if keep:
                st.text_input(
                    "Chart title", value=spec.title, key=f"title-{key}", max_chars=MAX_TITLE,
                    label_visibility="collapsed", placeholder=original.title,
                    on_change=save_edit, args=(sheet, original, "title", f"title-{key}"),
                )
            else:
                st.caption(f"{plain(spec.title)} (left out)")
        if not keep:
            return
        # theme=None keeps our own styling, so the screen matches later exports.
        st.plotly_chart(
            figure if spec.title == original.title else friendly(draw, spec),
            width="stretch", theme=None, key=f"chart-{key}",
            config={"displaylogo": False, "modeBarButtons": [["toImage"]]},
        )
        with st.expander("See the numbers"):
            st.dataframe(table_view(spec), hide_index=True, width="stretch")


def review_charts(views: list[View], file_id: str) -> list[list[ChartSpec]]:
    """Show every chart with its controls. Returns each view's kept charts, ready to export."""
    kept = [[spec for keep, spec in (reviewed(s, v.key) for s, _ in v.charts) if keep] for v in views]
    total, count = sum(len(v.charts) for v in views), sum(map(len, kept))
    if total:
        summary, reset = st.columns([4, 1], vertical_alignment="center")
        summary.write(f"**{count} of {total} charts kept.** Untick any you don't want. To rename one, edit its title and press Enter.")
        # Always shown: if it came and went, the charts would jump just as someone clicks one.
        reset.button("Undo all changes", on_click=reset_edits, args=([v.key for v in views],),
                     width="stretch", disabled=not any(edits_for(v.key) for v in views))
    for view in views:
        if len(views) > 1:
            st.markdown(f"#### {plain(view.name)}")
        if view.problem:
            (st.warning if view.result is None or view.result.confusing else st.info)(plain(view.problem))
        for start in range(0, len(view.charts), 2):
            for slot, (spec, figure) in zip(st.columns(2), view.charts[start:start + 2]):
                with slot:
                    show_chart(spec, figure, view.key, f"{file_id}-{view.key}-{spec.id}")
    if total and not count:
        st.warning("Every chart is unticked. Keep at least one to have something to export.")
    return kept


def show_downloads(parts: list[Part], keys: list, name: str, place: str | None, notes: list[str]) -> None:
    """Files are built when a button is clicked, so reviewing charts stays fast."""
    # Read session state now: the click runs on another thread, where it isn't available.
    results = st.session_state["results"]
    kept = [s for p in parts for s in p.specs]
    wanted = tuple((key, s.id, s.title) for key, p in zip(keys, parts) for s in p.specs)

    def images() -> list[bytes]:
        # The second download reuses the first one's images unless something changed.
        saved = results.get("images")
        if saved is None or saved[0] != wanted:
            saved = (wanted, render_png(kept))
            results["images"] = saved
        return saved[1]

    def attempt(build) -> bytes:
        try:
            return build(images())
        except ExportError as exc:
            log.error("Export failed: %s", type(exc.__cause__).__name__)
            raise
        except Exception as exc:
            log.error("Export failed: %s", type(exc).__name__)
            raise ExportError("The file couldn't be built.") from None

    stem = safe_filename(re.sub(r"\.(xlsx|csv)$", "", name, flags=re.I), "data")
    if place:
        stem = safe_filename(f"{stem} - {place}")
    count = f"{len(kept)} chart{'' if len(kept) == 1 else 's'}"
    st.subheader("Download")
    st.write(f"Includes the {count} you kept. Building the file takes a few seconds.")
    pdf, images_zip = st.columns(2)
    pdf.download_button(
        "PDF report", lambda: attempt(lambda i: build_pdf(parts, i, name, place, notes)),
        f"{stem} report.pdf", "application/pdf", key="pdf", type="primary", width="stretch",
        icon=":material/picture_as_pdf:", on_click="ignore", help="The charts plus a summary of your data.",
    )
    images_zip.download_button(
        "PNG images (ZIP)", lambda: attempt(lambda i: build_zip(kept, i)),
        f"{stem} charts.zip", "application/zip", key="zip", width="stretch",
        icon=":material/folder_zip:", on_click="ignore", help="One high-resolution image per chart.",
    )


def show_columns(result: DatasetProfile) -> None:
    use = {"sum": "Add up", "average": "Average"}
    st.dataframe(
        [
            {
                "Column": c.name,
                "Role": c.role.value,
                "Combine by": use.get(c.aggregation, ""),
                "Unit": c.unit or "",
                "Different values": c.unique,
                "Missing": c.missing_pct,
                "Why": c.reason[:1].upper() + c.reason[1:],
            }
            for c in result.columns
        ],
        hide_index=True,
        width="stretch",
        column_config={"Missing": st.column_config.NumberColumn(format="%.1f%%")},
    )


def show_preview(table: CleanTable, result: DatasetProfile) -> None:
    if result.rows > PREVIEW_ROWS:
        st.caption(f"First {PREVIEW_ROWS} of {result.rows:,} rows")
    date_only = {
        c.name: st.column_config.DateColumn()
        for c in result.by_role(Role.DATE)
        if not c.is_year and (table.df[c.name].dropna().dt.normalize() == table.df[c.name].dropna()).all()
    }
    st.dataframe(
        table.df.head(PREVIEW_ROWS), hide_index=True, width="stretch", column_config=date_only
    )


st.set_page_config(page_title="Auto-chart", page_icon=":material/bar_chart:", layout="wide")
st.title("Auto-chart")
st.write("Upload a spreadsheet. You get cleaned data and ready-made charts, with nothing to set up.")

upload = st.file_uploader(
    "Excel or CSV file",
    type=["xlsx", "csv"],
    max_upload_size=config.MAX_UPLOAD_MB,
    help="Your file is processed in memory for this session only. It is not saved.",
)
if upload is None:
    st.session_state.pop("results", None)
    st.stop()

if st.session_state.get("file_id") != upload.file_id:
    st.session_state["file_id"] = upload.file_id
    st.session_state["results"] = {}
    st.session_state["edits"] = {}

data = upload.getvalue()
with st.spinner("Reading your file…"):
    sheets = friendly(remember, "sheets", list_sheets, data, upload.name)
sheet = sheets[0] if sheets else None
if len(sheets) > 1:
    sheet = st.selectbox("Sheet to analyze", sheets, key=f"sheet-{upload.file_id}")

with st.spinner("Cleaning and checking your data…"):
    tables = friendly(remember, ("tables", sheet), find_tables, data, upload.name, sheet)
ALL = -1
together = len(tables) <= config.MAX_TABLES_TOGETHER
chosen = 0
if len(tables) > 1:
    chosen = st.selectbox(
        f"This sheet has {len(tables)} tables. Show", [ALL] * together + list(range(len(tables))),
        index=0 if together else largest(tables),
        format_func=lambda i: "All tables" if i == ALL else tables[i].name,
        key=f"table-{upload.file_id}-{sheet}",
    )
# A table's edits are stored under its own name, so they carry over between "All tables" and its own view.
view_keys = [" - ".join(x for x in (sheet, t.name) if x) or None for t in tables]
with st.spinner("Choosing your charts…"):
    if chosen == ALL:
        views = remember(("all", sheet), view_all, tables, view_keys)
        place = sheet
    else:
        table, result, charts = friendly(remember, ("analysis", sheet, chosen), analyze, tables[chosen])
        views = [View(view_keys[chosen], tables[chosen].name, table, result, charts,
                      "" if charts else why_no_charts(result))]
        place = view_keys[chosen]
read = [v for v in views if v.result is not None]

first, second, third, fourth = st.columns(4)
if chosen == ALL:
    first.metric("Tables", f"{len(views):,}")
    second.metric("Rows", f"{sum(v.result.rows for v in read):,}")
else:
    first.metric("Rows", f"{views[0].result.rows:,}")
    second.metric("Columns", f"{len(views[0].result.columns):,}")
third.metric("Missing values", f"{sum(v.result.missing_cells for v in read):,}")
fourth.metric("Columns to chart", sum(
    len(v.result.by_role(Role.DATE, Role.MEASURE, Role.CATEGORY, Role.YES_NO)) for v in read
))

if chosen == ALL:
    # Notes about the sheet are the same for every table, so say them once.
    shared = len(tables[0].notes)
    notes = tables[0].notes + [f"{v.name}: {entry}" for v in read for entry in v.table.log[shared:]]
else:
    notes = views[0].table.log

st.subheader("Your charts")
kept_charts = review_charts(views, upload.file_id)
exported = [(v.key, Part(specs, v.table, v.result, v.name)) for v, specs in zip(views, kept_charts) if specs]
if exported:
    show_downloads([p for _, p in exported], [k for k, _ in exported], upload.name, place, notes)

st.subheader("What we cleaned")
if notes:
    st.markdown("\n".join(f"- {plain(entry)}" for entry in notes))
else:
    st.write("Nothing needed fixing.")

if chosen == ALL:
    st.subheader("The data in each table")
    for view in read:
        with st.expander(plain(view.name)):
            show_preview(view.table, view.result)
            show_columns(view.result)
else:
    st.subheader("How each column will be used")
    show_columns(views[0].result)
    st.subheader("Data preview")
    show_preview(views[0].table, views[0].result)
