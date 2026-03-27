"""
Build a Sankey diagram from Media Cloud–style crumbs CSVs (fetcher → parser → importer).

Rows are mutually exclusive outcomes: ``app`` is the pipeline stage where the
event was recorded. Weight per row is either the numeric ``count`` column
(aggregated) or ``1`` per CSV line (``count_mode="row"``).
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal, Mapping, Sequence

CountMode = Literal["count", "row"]

try:
    import plotly.graph_objects as go
except ImportError as e:  # pragma: no cover - import guard for clearer errors
    raise ImportError(
        "plotly is required. Install with: pip install -r requirements.txt"
    ) from e


@dataclass(frozen=True)
class CrumbRow:
    date: str
    feed_id: str
    source_id: str
    domain: str
    app: str
    status: str
    count: int


@dataclass(frozen=True)
class PipelineSummary:
    """Aggregates implied by exclusive outcome rows."""

    total: int
    fetch_totals: Mapping[str, int]
    parser_totals: Mapping[str, int]
    importer_totals: Mapping[str, int]

    @property
    def fetch_leak_total(self) -> int:
        return sum(self.fetch_totals.values())

    @property
    def parser_leak_total(self) -> int:
        return sum(self.parser_totals.values())

    @property
    def after_fetch(self) -> int:
        return self.total - self.fetch_leak_total

    @property
    def after_parse(self) -> int:
        return self.after_fetch - self.parser_leak_total

    @property
    def import_created(self) -> int:
        return int(self.importer_totals.get("created", 0))

    @property
    def import_leaks(self) -> Mapping[str, int]:
        return {k: v for k, v in self.importer_totals.items() if k != "created"}


def read_crumbs_csv(path: Path | str) -> list[CrumbRow]:
    path = Path(path)
    rows: list[CrumbRow] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"date", "feed_id", "source_id", "domain", "app", "status", "count"}
        if reader.fieldnames is None:
            raise ValueError(f"No header row in {path}")
        if not required.issubset(set(reader.fieldnames)):
            missing = required - set(reader.fieldnames)
            raise ValueError(f"{path}: missing columns: {sorted(missing)}")
        for raw in reader:
            rows.append(
                CrumbRow(
                    date=raw["date"],
                    feed_id=raw["feed_id"],
                    source_id=raw["source_id"],
                    domain=raw["domain"] or "",
                    app=raw["app"],
                    status=raw["status"],
                    count=int(raw["count"]),
                )
            )
    return rows


def summarize_pipeline(
    rows: Iterable[CrumbRow],
    *,
    count_mode: CountMode = "count",
) -> PipelineSummary:
    fetch: dict[str, int] = defaultdict(int)
    parser: dict[str, int] = defaultdict(int)
    importer: dict[str, int] = defaultdict(int)
    total = 0
    for r in rows:
        w = 1 if count_mode == "row" else r.count
        total += w
        if r.app == "fetcher":
            fetch[r.status] += w
        elif r.app == "parser":
            parser[r.status] += w
        elif r.app == "importer":
            importer[r.status] += w
        else:
            importer[f"unknown-app:{r.app}/{r.status}"] += w
    s = PipelineSummary(
        total=total,
        fetch_totals=dict(fetch),
        parser_totals=dict(parser),
        importer_totals=dict(importer),
    )
    if s.total == 0:
        raise ValueError("No rows or zero total count in crumbs data.")
    if s.after_parse != s.import_created + sum(s.import_leaks.values()):
        # Sanity check; tolerate rounding only if user adds custom rows
        i_sum = s.import_created + sum(s.import_leaks.values())
        raise ValueError(
            f"Inconsistent crumbs: after_parse={s.after_parse} but importer sum={i_sum}"
        )
    return s


def _rgba(h: str, a: float = 1.0) -> str:
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{a})"


def _num_lbl(n: int) -> str:
    """Human-readable count for node labels."""
    return f"{int(n):,}"


def _column_y_centers(weights: Sequence[float], *, margin: float = 0.05) -> list[float]:
    """Vertical band centers in [0, 1], proportional to positive weights."""
    ws = [max(float(w), 0.0) for w in weights]
    total = sum(ws)
    if total <= 0:
        n = len(ws)
        if n == 0:
            return []
        band = (1.0 - 2 * margin) / n
        return [margin + (i + 0.5) * band for i in range(n)]
    avail = 1.0 - 2 * margin
    centers: list[float] = []
    cum = margin
    for w in ws:
        h = avail * (w / total)
        centers.append(cum + h / 2)
        cum += h
    return centers


def build_sankey_figure(
    summary: PipelineSummary,
    *,
    title: str | None = None,
    width: int = 1200,
    height: int = 720,
) -> go.Figure:
    """Three-stage flow: all work → pass fetcher → pass parser → created, with leak splits."""
    n_pipeline, n_pass_fetch, n_pass_parser, n_created = 0, 1, 2, 3
    next_idx = 4

    def add_leak_nodes(stage_label: str, totals: Mapping[str, int]) -> dict[str, int]:
        nonlocal next_idx
        idx: dict[str, int] = {}
        for status in sorted(totals.keys(), key=lambda x: (-totals[x], x)):
            idx[status] = next_idx
            next_idx += 1
        return idx

    fetch_idx = add_leak_nodes("fetcher", summary.fetch_totals)
    parser_idx = add_leak_nodes("parser", summary.parser_totals)
    import_idx = add_leak_nodes("importer", dict(summary.import_leaks))

    labels: list[str] = [
        f"All attempts ({_num_lbl(summary.total)})",
        f"Pass fetcher ({_num_lbl(summary.after_fetch)})",
        f"Pass parser ({_num_lbl(summary.after_parse)})",
        f"Created ({_num_lbl(summary.import_created)})",
    ]
    node_colors: list[str] = [
        _rgba("#4c6ef5"),
        _rgba("#12b886"),
        _rgba("#12b886"),
        _rgba("#2f9e44"),
    ]

    def leak_label(stage: str, status: str, n: int) -> str:
        return f"{stage}: {status} ({_num_lbl(n)})"

    for st in fetch_idx:
        labels.append(leak_label("Fetcher", st, summary.fetch_totals[st]))
        node_colors.append(_rgba("#fa5252"))
    for st in parser_idx:
        labels.append(leak_label("Parser", st, summary.parser_totals[st]))
        node_colors.append(_rgba("#fd7e14"))
    for st in import_idx:
        labels.append(leak_label("Importer", st, summary.import_leaks[st]))
        node_colors.append(_rgba("#e64980"))

    n_nodes = len(labels)
    x_all, x_fetch, x_parser, x_import = 0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0
    node_x = [0.0] * n_nodes
    node_y = [0.5] * n_nodes
    node_x[n_pipeline] = x_all

    w_fetch = [float(summary.after_fetch)] + [
        float(summary.fetch_totals[st]) for st in fetch_idx
    ]
    y_fetch = _column_y_centers(w_fetch)
    node_x[n_pass_fetch] = x_fetch
    node_y[n_pass_fetch] = y_fetch[0]
    for i, st in enumerate(fetch_idx):
        node_x[fetch_idx[st]] = x_fetch
        node_y[fetch_idx[st]] = y_fetch[1 + i]

    w_parser = [float(summary.after_parse)] + [
        float(summary.parser_totals[st]) for st in parser_idx
    ]
    y_parser = _column_y_centers(w_parser)
    node_x[n_pass_parser] = x_parser
    node_y[n_pass_parser] = y_parser[0]
    for i, st in enumerate(parser_idx):
        node_x[parser_idx[st]] = x_parser
        node_y[parser_idx[st]] = y_parser[1 + i]

    w_import = [float(summary.import_created)] + [
        float(summary.import_leaks[st]) for st in import_idx
    ]
    y_import = _column_y_centers(w_import)
    node_x[n_created] = x_import
    node_y[n_created] = y_import[0]
    for i, st in enumerate(import_idx):
        node_x[import_idx[st]] = x_import
        node_y[import_idx[st]] = y_import[1 + i]

    sources: list[int] = []
    targets: list[int] = []
    values: list[int] = []
    link_colors: list[str] = []

    # Stage 1: all attempts split into fetch leaks vs pass fetcher
    if summary.after_fetch > 0:
        sources.append(n_pipeline)
        targets.append(n_pass_fetch)
        values.append(summary.after_fetch)
        link_colors.append(_rgba("#12b886", 0.35))
    for st, val in sorted(summary.fetch_totals.items(), key=lambda x: -x[1]):
        if val <= 0:
            continue
        sources.append(n_pipeline)
        targets.append(fetch_idx[st])
        values.append(val)
        link_colors.append(_rgba("#fa5252", 0.35))

    # Stage 2: pass fetcher → parser leaks + pass parser
    if summary.after_parse > 0:
        sources.append(n_pass_fetch)
        targets.append(n_pass_parser)
        values.append(summary.after_parse)
        link_colors.append(_rgba("#12b886", 0.35))
    for st, val in sorted(summary.parser_totals.items(), key=lambda x: -x[1]):
        if val <= 0:
            continue
        sources.append(n_pass_fetch)
        targets.append(parser_idx[st])
        values.append(val)
        link_colors.append(_rgba("#fd7e14", 0.35))

    # Stage 3: pass parser → created + import leaks
    if summary.import_created > 0:
        sources.append(n_pass_parser)
        targets.append(n_created)
        values.append(summary.import_created)
        link_colors.append(_rgba("#2f9e44", 0.4))
    for st, val in sorted(summary.import_leaks.items(), key=lambda x: -x[1]):
        if val <= 0:
            continue
        sources.append(n_pass_parser)
        targets.append(import_idx[st])
        values.append(val)
        link_colors.append(_rgba("#e64980", 0.35))

    fig = go.Figure(
        data=[
            go.Sankey(
                arrangement="freeform",
                node=dict(
                    pad=18,
                    thickness=20,
                    line=dict(color="rgba(0,0,0,0.25)", width=0.5),
                    label=labels,
                    color=node_colors,
                    x=node_x,
                    y=node_y,
                ),
                link=dict(
                    source=sources,
                    target=targets,
                    value=values,
                    color=link_colors,
                ),
            )
        ]
    )
    fig.update_layout(
        title_text=title or "Pipeline: fetcher → parser → importer",
        font=dict(size=12, family="Inter, system-ui, sans-serif"),
        margin=dict(l=28, r=28, t=56, b=20),
        width=width,
        height=height,
        paper_bgcolor="#fafafa",
    )
    return fig


def export_figure(
    fig: go.Figure,
    out_path: Path | str,
    *,
    fmt: str = "png",
    width: int = 1200,
    height: int = 720,
    scale: float = 2.0,
) -> None:
    """Write ``png`` (Kaleido / Chromium) or static ``html`` (no extra runtime)."""
    path = Path(out_path)
    if fmt == "html":
        fig.write_html(str(path), include_plotlyjs="cdn", full_html=True)
        return
    if fmt != "png":
        raise ValueError(f"Unsupported format: {fmt!r} (use 'png' or 'html')")
    try:
        fig.write_image(str(path), width=width, height=height, scale=scale)
    except Exception as e:
        hint = (
            "PNG needs Kaleido’s bundled browser (often blocked in sandboxes / CI). "
            f"Try: same command with --format html -o {path.with_suffix('.html')}"
        )
        raise RuntimeError(f"{hint}\nOriginal error: {e}") from e


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Build a Sankey PNG from a crumbs CSV (fetcher/parser/importer)."
    )
    parser.add_argument(
        "csv_path",
        nargs="?",
        default="crumbs2.csv",
        help="Input CSV path (default: crumbs2.csv)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output path (default: crumbs_sankey.png or .html from --format)",
    )
    parser.add_argument(
        "--format",
        choices=("png", "html"),
        default="png",
        help="Output format (default: png). html avoids Kaleido/Chromium.",
    )
    parser.add_argument("--title", default=None, help="Figure title")
    parser.add_argument(
        "--count-mode",
        choices=("count", "row"),
        default="count",
        help="Weight links by CSV count column (default) or 1 per data row.",
    )
    parser.add_argument("--width", type=int, default=1200)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--scale", type=float, default=2.0)
    args = parser.parse_args(list(argv) if argv is not None else None)

    out = args.output
    if out is None:
        out = f"crumbs_sankey.{args.format}"

    summary = summarize_pipeline(
        read_crumbs_csv(args.csv_path),
        count_mode=args.count_mode,
    )
    title = args.title
    if title is None:
        mode_note = (
            "weights = Σ count" if args.count_mode == "count" else "weights = 1 per row"
        )
        title = f"Pipeline: fetcher → parser → importer ({mode_note})"
    fig = build_sankey_figure(summary, title=title, width=args.width, height=args.height)
    export_figure(
        fig,
        out,
        fmt=args.format,
        width=args.width,
        height=args.height,
        scale=args.scale,
    )
    print(f"Wrote {out} (total={summary.total})")


if __name__ == "__main__":
    main()
