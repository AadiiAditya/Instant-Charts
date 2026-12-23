"""Draw a ChartSpec with Plotly. All numbers come from the spec; nothing is computed here."""

from __future__ import annotations

import html
import re
import textwrap

import pandas as pd
import plotly.graph_objects as go

from .recommender import ChartSpec, Kind

# Colorblind-checked order. Do not reorder: neighbours were tested as pairs.
PALETTE = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")
SURFACE, INK, MUTED = "#ffffff", "#191919", "#666666"
GRID, BASELINE, REST = "#e7e7e7", "#c2c2c2", "#a6a6a6"
FONT = 'system-ui, -apple-system, "Segoe UI", "Helvetica Neue", Arial, sans-serif'
PLOT_HEIGHT = 300
MAX_TICKS = 6


def safe(text) -> str:
    """Plotly renders some HTML, so text from the file must be escaped."""
    return html.escape(str(text), quote=False)


def shorten(text: str, limit: int = 24) -> str:
    text = str(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _with_unit(sign: str, number: str, unit: str | None) -> str:
    if not unit:
        return sign + number
    if unit == "%":
        return f"{sign}{number}%"
    if re.fullmatch(r"[\d,]+\.\d", number):  # money reads $737.70, not $737.7
        number += "0"
    return f"{sign}{number} {unit}" if unit.isalpha() else f"{sign}{unit}{number}"


def compact(value: float, unit: str | None = None) -> str:
    """Short form for labels: 950, 12.9k, $4.2M."""
    size, suffix = abs(value), ""
    for limit, letter in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e4, "k")):
        if size >= limit * 0.99995:
            size, suffix = size / (1e3 if letter == "k" else limit), letter
            break
    if suffix:
        number = f"{size:.0f}" if size >= 100 else f"{size:.1f}".removesuffix(".0")
    else:
        number = _trim(size, 0 if size >= 1000 else 1 if size >= 100 else 2)
    return _with_unit("-" if value < 0 and number.strip("0.") else "", number + suffix, unit)


def full(value: float, unit: str | None = None) -> str:
    """Precise form for hover."""
    return _with_unit("-" if value < 0 else "", _trim(abs(value), 2 if abs(value) >= 1 else 4), unit)


def _trim(value: float, places: int) -> str:
    text = f"{value:,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def draw(spec: ChartSpec) -> go.Figure:
    fig = go.Figure()
    height = _DRAW[spec.kind](fig, spec) or PLOT_HEIGHT
    title = "<br>".join(safe(x) for x in textwrap.wrap(spec.title, 38)) or " "
    notes = textwrap.wrap(". ".join(spec.notes), 50)
    text = f'<span style="font-size:16px;color:{INK}"><b>{title}</b></span>'
    # Keep a line for notes even when empty, so titles in a row line up.
    joined = "<br>".join(safe(n) for n in notes) or "&nbsp;"
    text += f'<br><span style="font-size:12px;color:{MUTED}">{joined}</span>'
    top = 38 + 22 * (title.count("<br>") + 1) + 17 * max(1, len(notes))
    if fig.layout.showlegend:
        # Legend entries wrap, so allow for as many lines as the names need.
        width = sum(60 + 7 * len(shorten(n)) for n in spec.color_index)
        top += 22 * (width // 340 + 1)
    bottom = 56
    fig.update_layout(
        title=dict(text=text, x=0, xref="container", xanchor="left", yref="container",
                   y=1 - 18 / (top + height + bottom), yanchor="top", pad=dict(l=16)),
        height=top + height + bottom,
        margin=dict(l=16, r=24, t=top, b=bottom),
        paper_bgcolor=SURFACE, plot_bgcolor=SURFACE,
        font=dict(family=FONT, size=12, color=MUTED),
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=BASELINE, font=dict(family=FONT, color=INK)),
        dragmode=False,
    )
    return fig


def _axis(title: str = "", unit: str | None = None, grid: bool = False, **extra) -> dict:
    """Plain numbers up to 10,000, then 10k, 1M, 1B."""
    alpha = bool(unit) and unit != "%" and unit.isalpha()
    if alpha and title:
        title = f"{title} ({unit})"
    return dict(
        title=dict(text=safe(shorten(title, 50)), font=dict(size=12, color=MUTED), standoff=10),
        showgrid=grid, gridcolor=GRID, zeroline=grid, zerolinecolor=BASELINE,
        automargin=True, fixedrange=True, separatethousands=True,
        exponentformat="B", minexponent=4,
        tickprefix=unit if unit and unit != "%" and not alpha else "",
        ticksuffix="%" if unit == "%" else "",
    ) | extra


def _two_lines(label: str) -> str:
    """Put the year underneath, so date labels fit without slanting."""
    return "<br>".join(label.rsplit(" ", 1))


def _line(fig: go.Figure, spec: ChartSpec) -> None:
    data = spec.data
    several = "series" in data
    groups = [(n, data[data["series"] == n]) for n in spec.color_index] if several else [("", data)]
    for name, part in groups:
        color = PALETTE[spec.color_index.get(name, 0)]
        few = len(part) <= 15
        fig.add_scatter(
            x=part["period"], y=part["value"], name=safe(shorten(name)),
            mode="lines+markers" if few else "lines",
            line=dict(color=color, width=2),
            marker=dict(size=8, color=color, line=dict(color=SURFACE, width=2)),
            customdata=[[safe(p), full(v, spec.y_unit)] for p, v in zip(part["label"], part["value"])],
            hovertemplate="%{customdata[1]}" + ("" if several else "<br>%{customdata[0]}<extra></extra>"),
        )
    # Ticks sit on real periods and use the period's own name, so none are implied.
    ticks = data.drop_duplicates("period").sort_values("period")
    ticks = ticks.iloc[:: -(-len(ticks) // MAX_TICKS)]
    fig.update_layout(
        showlegend=several, hovermode="x unified" if several else "closest",
        legend=dict(orientation="h", x=0, xanchor="left", y=1.02, yanchor="bottom"),
        xaxis=_axis(tickvals=ticks["period"], ticktext=[_two_lines(x) for x in ticks["label"]], tickangle=0,
                    showline=True, linecolor=BASELINE),
        yaxis=_axis(spec.y_title, spec.y_unit, grid=True),
    )


def _bar(fig: go.Figure, spec: ChartSpec) -> int | None:
    data, n = spec.data, len(spec.data)
    # Bars sit at numbered positions, so labels that shorten to the same text stay separate.
    spots = list(range(n))
    names = [safe(shorten(x)) for x in data["label"]]
    colors = [PALETTE[0]] * n
    if spec.has_rest:
        colors[-1] = REST
    labelled = spec.horizontal or n <= 12
    height = max(160, 34 * n) if spec.horizontal else PLOT_HEIGHT
    room = height if spec.horizontal else 450
    fig.add_bar(
        x=data["value"] if spec.horizontal else spots,
        y=spots if spec.horizontal else data["value"],
        orientation="h" if spec.horizontal else "v",
        width=min(0.72, n * (22 if spec.horizontal else 60 if spec.reference else 36) / room),
        marker=dict(color=colors, cornerradius=4),
        text=[compact(v, spec.y_unit) for v in data["value"]] if labelled else None,
        # Inside the bar when there is a target line, which would cut through labels above it.
        textposition="auto" if spec.reference else "outside", insidetextanchor="end",
        insidetextfont=dict(color=SURFACE), outsidetextfont=dict(color=INK), textangle=0, cliponaxis=False,
        customdata=[[safe(a), full(v, spec.y_unit)] for a, v in zip(data["label"], data["value"])],
        hovertemplate="%{customdata[0]}<br><b>%{customdata[1]}</b><extra></extra>",
    )
    category = _axis("" if spec.horizontal else spec.x_title, tickvals=spots, ticktext=names,
                     tickangle=0, range=[n - 0.5, -0.5] if spec.horizontal else [-0.5, n - 0.5])
    # Leave room beyond the longest bar for its label.
    low, high = min(0, data["value"].min()), max(0, data["value"].max())
    if spec.reference:
        high = max(high, spec.reference)
    pad = (high - low or 1) * 0.16
    limits = [low - (pad if low < 0 else 0), high + (pad if high > 0 else 0)]
    value = _axis(spec.y_title, spec.y_unit, grid=not labelled, range=limits,
                  zeroline=True, zerolinecolor=BASELINE, showticklabels=not labelled)
    if spec.horizontal:
        fig.update_layout(xaxis=value, yaxis=category)
    else:
        fig.update_layout(xaxis=category, yaxis=value)
    if spec.reference:
        # The line is explained under the title, where no bar can cover the words.
        add = fig.add_vline if spec.horizontal else fig.add_hline
        add(spec.reference, line=dict(color=INK, width=1.5, dash="6px,4px"))
    fig.update_layout(showlegend=False)
    return height


def _donut(fig: go.Figure, spec: ChartSpec) -> None:
    data = spec.data
    fig.add_pie(
        labels=[safe(x) for x in data["label"]], values=data["value"],
        text=[f"{safe(shorten(x, 18))}<br><b>{s:.0%}</b>" for x, s in zip(data["label"], data["share"])],
        textinfo="text", textposition="outside", textfont=dict(color=INK, size=12),
        marker=dict(colors=[PALETTE[spec.color_index[x]] for x in data["label"]],
                    line=dict(color=SURFACE, width=2)),
        hole=0.62, domain=dict(y=[0.1, 0.9]), sort=False, direction="clockwise", automargin=True,
        customdata=[f"{full(v, spec.y_unit)} ({s:.1%})" for v, s in zip(data["value"], data["share"])],
        hovertemplate="%{label}<br><b>%{customdata}</b><extra></extra>",
    )
    fig.add_annotation(text=f"<b>{compact(data['value'].sum(), spec.y_unit)}</b>", x=0.5, y=0.5,
                       showarrow=False, font=dict(size=20, color=INK))
    fig.update_layout(showlegend=False)


def _scatter(fig: go.Figure, spec: ChartSpec) -> None:
    data = spec.data
    fig.add_scatter(
        x=data["x"], y=data["y"], mode="markers",
        marker=dict(size=8, color=PALETTE[0], opacity=0.25 if len(data) > 500 else 0.55,
                    line=dict(color=SURFACE, width=1)),
        customdata=[[full(x, spec.x_unit), full(y, spec.y_unit)] for x, y in zip(data["x"], data["y"])],
        hovertemplate="%{xaxis.title.text}: <b>%{customdata[0]}</b><br>"
                      "%{yaxis.title.text}: <b>%{customdata[1]}</b><extra></extra>",
    )
    fig.update_layout(
        showlegend=False, hovermode="closest",
        xaxis=_axis(spec.x_title, spec.x_unit, grid=True, zeroline=False),
        yaxis=_axis(spec.y_title, spec.y_unit, grid=True, zeroline=False),
    )


def _histogram(fig: go.Figure, spec: ChartSpec) -> None:
    data = spec.data
    width = data["end"] - data["start"]
    fig.add_bar(
        x=data["start"] + width / 2, y=data["count"], width=width,
        marker=dict(color=PALETTE[0], line=dict(color=SURFACE, width=2)),
        customdata=[
            [f"{full(a, spec.x_unit)} to under {full(b, spec.x_unit)}", f"{c:,}"]
            for a, b, c in zip(data["start"], data["end"], data["count"])
        ],
        hovertemplate="%{customdata[0]}<br><b>%{customdata[1]} rows</b><extra></extra>",
    )
    fig.update_layout(
        showlegend=False, bargap=0,
        xaxis=_axis(spec.x_title, spec.x_unit),
        yaxis=_axis(spec.y_title, grid=True, rangemode="tozero"),
    )


_DRAW = {
    Kind.LINE: _line, Kind.BAR: _bar, Kind.DONUT: _donut,
    Kind.SCATTER: _scatter, Kind.HISTOGRAM: _histogram,
}


def table_view(spec: ChartSpec) -> pd.DataFrame:
    """The plotted numbers with readable headings."""
    d = spec.data
    unit = f" ({spec.y_unit})" if spec.y_unit else ""
    if spec.kind is Kind.LINE:
        out = {"Period": d["label"]}
        if "series" in d:
            out[spec.columns[1]] = d["series"]
        out[spec.y_title + unit] = d["value"]
    elif spec.kind is Kind.SCATTER:
        out = {spec.x_title: d["x"], spec.y_title: d["y"]}
    elif spec.kind is Kind.HISTOGRAM:
        out = {"From": d["start"], "To under": d["end"], "Rows": d["count"]}
    else:
        out = {spec.x_title: d["label"], spec.y_title + unit: d["value"]}
        if spec.kind is Kind.DONUT:
            out["Share (%)"] = (d["share"] * 100).round(1)
    return pd.DataFrame(out)
