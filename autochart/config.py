"""Every tunable threshold in one place."""

# Loading limits: the app runs on a small shared server.
# MAX_UPLOAD_MB must match maxUploadSize in .streamlit/config.toml.
MAX_UPLOAD_MB = 25
MAX_UNZIPPED_MB = 400
MAX_CELLS = 4_000_000

# Cleaning
HEADER_FILL_RATIO = 0.7  # a header row fills at least this share of the usual width
MIN_PARSE_RATIO = 0.9  # convert a column only if this share of its values parse
MIN_YEAR, MAX_YEAR = 1900, 2100

# Profiling
MAX_CATEGORIES = 30
LONG_TEXT_CHARS = 60
MIN_SEQUENCE_ROWS = 10  # 1, 2, 3... over this many rows is a row number

MAX_ITEM_ROWS = 20  # a table this short with one row per item may mix units between rows
WIDE_RANGE = 100  # largest / smallest value that suggests it does

# Chart selection
MAX_CHARTS = 8
MAX_PER_KIND = 3
MAX_PER_COLUMN = 3
# Only the most promising columns are tried, to keep wide tables fast.
MAX_MEASURES_TRIED = 8
MAX_CATEGORIES_TRIED = 6
MAX_DATES_TRIED = 2

# Line charts
MIN_LINE_POINTS = 3
MAX_LINE_POINTS = 60
MAX_LINE_SERIES = 5
MIN_PERIODS_FILLED = 0.8  # use longer periods if more than a fifth would be empty
EDGE_TOLERANCE_DAYS = 3  # a month ending on a weekend still counts as complete

# Bar and donut charts
TOP_BARS = 10
MAX_VERTICAL_BARS = 6
MAX_VERTICAL_LABEL = 12
MAX_DONUT_SLICES = 6
MIN_DONUT_SHARE = 0.03
MIN_DONUT_SPREAD = 0.05  # slices closer than this look identical; use bars

# Scatter charts
MIN_SCATTER_ROWS = 20
MAX_SCATTER_POINTS = 2000
MAX_CORRELATION = 0.999  # above this, one column is just a copy of the other

# Histograms
MIN_HISTOGRAM_VALUES = 10
MAX_BINS = 30
SKEW_RANGE_RATIO = 1.5  # full range vs the 1st-99th percentile range
MIN_ROWS_TO_TRIM = 100

# Exports
EXPORT_WIDTH = 800  # chart width in layout pixels
EXPORT_SCALE = 3  # image pixels per layout pixel, so PNGs are 2400 wide
EXPORT_TIMEOUT = 60  # seconds, for drawing a table's worth of charts
EXPORT_TIMEOUT_PER_CHART = 5  # used instead when that comes to more
MAX_SUMMARY_ROWS = 10
MAX_SUMMARY_NOTES = 12

# Sheets with several tables
MAX_TABLES_TOGETHER = 12  # more than this are viewed one at a time
MAX_CHARTS_TOGETHER = 4  # per table, when all are shown
