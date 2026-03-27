# Crumbs Sankey

Small utility for turning a **crumbs** CSV (fetcher → parser → importer pipeline outcomes) into a **Sankey diagram**: where volume enters, passes each stage, and splits into per-status leaks. Node labels include counts.

## Setup

Use a virtualenv (recommended on macOS / PEP 668 systems):

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Dependencies: **Plotly** (figure) and **Kaleido** (PNG export via a headless browser).

## CSV format

The script expects a header row with at least:

| Column    | Meaning |
|-----------|---------|
| `date`    | Any string (passed through) |
| `feed_id` | Identifier |
| `source_id` | Identifier |
| `domain`  | May be empty |
| `app`     | Stage: `fetcher`, `parser`, or `importer` |
| `status`  | Outcome at that stage (e.g. `http-404`, `too-short`, `created`) |
| `count`   | Numeric weight for that row (see `--count-mode`) |

Rows are treated as **mut-exclusive outcomes**: each row’s weight is rolled into that `(app, status)` bucket. The implied flow is: everything that isn’t a fetcher failure **passes fetch**; everything that isn’t a parser failure **passes parse**; importer `created` is success, other importer statuses are import-stage leaks.

## Command line

```bash
# Default: read crumbs2.csv, write crumbs_sankey.png (weights = sum of count column)
python crumbs_sankey.py

python crumbs_sankey.py path/to/crumbs.csv -o out.png

# One weight per CSV row (ignore magnitude of count)
python crumbs_sankey.py crumbs.csv --count-mode row -o by_rows.png

# Static HTML (no Kaleido/Chromium; good for CI or locked-down environments)
python crumbs_sankey.py crumbs.csv --format html -o report.html

# Customize figure
python crumbs_sankey.py crumbs.csv --title "Nightly index" --width 1400 --height 800 --scale 2 -o nightly.png
```

If **`--title` is omitted**, the title notes whether weights are **Σ count** or **1 per row**. If you set `--title` explicitly, that string is used as-is.

### Flags

| Flag | Default | Description |
|------|---------|--------------|
| `csv_path` | `crumbs2.csv` | Input file |
| `-o`, `--output` | `crumbs_sankey.<format>` | Output path |
| `--format` | `png` | `png` or `html` |
| `--count-mode` | `count` | `count` = use `count` column; `row` = 1 per row |
| `--title` | (auto) | Figure title |
| `--width`, `--height` | 1200 × 720 | Pixel size |
| `--scale` | `2` | PNG only; DPI-style multiplier for `write_image` |

## Python API

```python
from pathlib import Path
from crumbs_sankey import (
    read_crumbs_csv,
    summarize_pipeline,
    build_sankey_figure,
    export_figure,
)

rows = read_crumbs_csv(Path("crumbs.csv"))
summary = summarize_pipeline(rows, count_mode="count")  # or "row"
fig = build_sankey_figure(summary, title="Pipeline")
export_figure(fig, "out.png", fmt="png", width=1200, height=720, scale=2)
```

## PNG troubleshooting

PNG export needs Kaleido to launch Chromium/Chrome. If that fails (sandbox, missing browser, permissions), use **`--format html`** and open the file in a browser, or run locally outside restricted environments.
