# Auto-chart

Upload an Excel (.xlsx) or CSV file and get up to eight charts, chosen automatically from the columns.
Untick charts you don't want and edit their titles. Then download them as a PDF report or a ZIP of PNG images.

## Run it on your computer

```bash
~/.local/bin/uv venv --python 3.13 .venv
```

```bash
~/.local/bin/uv pip install --python .venv/bin/python -r requirements-dev.txt
```

```bash
.venv/bin/plotly_get_chrome -y
```

That fetches a copy of Chrome, which draws the exported images.

```bash
.venv/bin/streamlit run streamlit_app.py
```

## Test it

```bash
.venv/bin/python -m pytest
```

## Deploy it

1. Push this folder to a GitHub repository.
2. On [share.streamlit.io](https://share.streamlit.io), create an app from that repository with `streamlit_app.py` as the main file.
3. Under advanced settings, choose Python 3.13.

## Where things are

| File | Purpose |
|---|---|
| `streamlit_app.py` | Interface |
| `autochart/loader.py` | Reads the file into raw rows |
| `autochart/tables.py` | Splits sheets that hold several tables |
| `autochart/parsing.py` | Recognises numbers and dates |
| `autochart/cleaning.py` | Fixes layout problems and logs each change |
| `autochart/profiling.py` | Decides each column's role, and sum or average |
| `autochart/recommender.py` | Chooses the charts and computes what each one plots |
| `autochart/charts.py` | Draws them |
| `autochart/export.py` | Builds the PDF report and the ZIP of images |
| `packages.txt` | Chromium and fonts that Streamlit Cloud needs for exports |
| `autochart/config.py` | All thresholds |
