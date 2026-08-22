"""Rendering the calibration for a human: ASCII curve, sweep table, report.

The user is choosing a threshold. They cannot choose one honestly from a single
recommended number, so this module draws them the whole trade-off: the
precision/recall curve as plain ASCII for the terminal, the sweep as a table,
and the operating point with its intervals and -- the number that actually
answers "did we get everything?" -- the estimated count of relevant messages
left below the threshold.

Plain text only, no emoji, no colour codes, nothing that needs a font or a
browser. This has to be readable over ssh and pasteable into an email to a
lawyer. ``curve_points`` returns the same data structurally so M7 can put it in
the report without re-deriving anything.

Additive to SPEC.md (which lists sample.py, session.py, stats.py): the product
brief requires a rendered precision/recall curve as text and as data, and this
is where that lives so ``stats.py`` stays pure statistics.
"""
from __future__ import annotations

import textwrap
from collections.abc import Sequence
from dataclasses import dataclass

from exhibit_a.calibrate.stats import (
    CalibrationSummary,
    MissedEstimate,
    Z_95,
)
from exhibit_a.types import CalibrationResult

PLOT_WIDTH: int = 57
PLOT_HEIGHT: int = 17
_WRAP = 76


@dataclass(frozen=True, slots=True)
class CurvePoint:
    """One point of the sweep, as data for the report."""

    threshold: float
    precision: float
    recall: float
    f1: float
    chosen: bool


def curve_points(result: CalibrationResult) -> tuple[CurvePoint, ...]:
    """The sweep as structured data, with the chosen point flagged."""
    return tuple(
        CurvePoint(
            threshold=t,
            precision=p,
            recall=r,
            f1=f,
            chosen=abs(t - result.chosen_threshold) < 1e-9,
        )
        for t, p, r, f in zip(
            result.thresholds, result.precision, result.recall, result.f1
        )
    )


def _confidence_label(z: float = Z_95) -> str:
    return "95%" if abs(z - Z_95) < 1e-6 else f"z={z:g}"


def render_pr_curve(
    result: CalibrationResult,
    *,
    width: int = PLOT_WIDTH,
    height: int = PLOT_HEIGHT,
) -> str:
    """The precision/recall curve as an ASCII scatter.

    x axis is recall, y axis is precision, both 0..1. Sweep points are '*';
    the chosen operating point is 'O' and always wins the cell it shares.
    """
    if width < 10 or height < 5:
        raise ValueError("plot must be at least 10 wide and 5 tall")
    grid = [[" "] * width for _ in range(height)]

    def cell(recall: float, precision: float) -> tuple[int, int]:
        col = int(round(max(0.0, min(1.0, recall)) * (width - 1)))
        row = int(round((1.0 - max(0.0, min(1.0, precision))) * (height - 1)))
        return row, col

    chosen_cell: tuple[int, int] | None = None
    for point in curve_points(result):
        row, col = cell(point.recall, point.precision)
        if point.chosen:
            chosen_cell = (row, col)
        elif grid[row][col] == " ":
            grid[row][col] = "*"
    if chosen_cell is not None:
        grid[chosen_cell[0]][chosen_cell[1]] = "O"

    lines: list[str] = []
    for i, row_cells in enumerate(grid):
        value = 1.0 - i / (height - 1)
        if i == 0 or i == height - 1 or i == (height - 1) // 2:
            gutter = f"{value:4.2f} |"
        else:
            gutter = "     |"
        lines.append(gutter + "".join(row_cells).rstrip())
    lines.append("     +" + "-" * width)
    # x-axis labels pinned to the ends of the axis, caption centred between.
    axis = [" "] * (6 + width)
    axis[6:10] = list("0.00")
    axis[6 + width - 4: 6 + width] = list("1.00")
    caption = "recall"
    if width >= len(caption) + 12:  # else the caption would eat the labels
        start = 6 + (width - len(caption)) // 2
        axis[start: start + len(caption)] = list(caption)
    lines.append("".join(axis).rstrip())
    lines.append("")
    lines.append(
        "     y axis: precision   x axis: recall   "
        "*  sweep point   O  chosen threshold"
    )
    return "\n".join(lines)


def render_sweep_table(
    result: CalibrationResult, *, every: int = 5, max_rows: int = 24
) -> str:
    """The sweep as a table. Prints every ``every``-th threshold to stay
    readable, always including the first, the last and the chosen row."""
    if every < 1:
        raise ValueError("every must be >= 1")
    points = curve_points(result)
    keep = [
        i
        for i, pt in enumerate(points)
        if i % every == 0 or pt.chosen or i in (0, len(points) - 1)
    ]
    if len(keep) > max_rows:
        stride = (len(keep) + max_rows - 1) // max_rows
        keep = [
            i
            for n, i in enumerate(keep)
            if n % stride == 0 or points[i].chosen
        ]
    header = "  threshold  precision     recall         F1"
    lines = [header, "  " + "-" * (len(header) - 2)]
    for i in keep:
        pt = points[i]
        marker = "  <- chosen" if pt.chosen else ""
        lines.append(
            f"  {pt.threshold:9.2f}  {pt.precision:9.3f}  "
            f"{pt.recall:9.3f}  {pt.f1:9.3f}{marker}"
        )
    return "\n".join(lines)


def _wrap(text: str, indent: str = "  ") -> str:
    return textwrap.fill(
        text, width=_WRAP, initial_indent=indent, subsequent_indent=indent
    )


def render_missed_estimate(missed: MissedEstimate, *, z: float = Z_95) -> str:
    """The headline block: how many relevant messages are below the line.

    Deliberately the loudest thing on the screen. A user who reads nothing else
    should read this.
    """
    conf = _confidence_label(z)
    lines = [
        "ESTIMATED RELEVANT MESSAGES MISSED AT THIS THRESHOLD",
        f"  Best estimate: {missed.point} relevant message(s) were NOT "
        f"selected at threshold {missed.threshold:.2f} "
        f"({conf} interval {missed.low} to {missed.high}).",
        _wrap(
            f"Out of an estimated {missed.estimated_relevant_total:.1f} "
            f"relevant messages among the {missed.judged_population} judged, "
            f"about {missed.estimated_selected_relevant:.1f} were selected "
            f"(recall {missed.recall:.2f}, {conf} CI "
            f"[{missed.recall_ci.low:.2f}, {missed.recall_ci.high:.2f}])."
        ),
    ]
    if missed.point == 0:
        # A zero point estimate is the most dangerous number this tool can
        # print: it reads like "we got everything", which is exactly the
        # claim the product refuses to make. Say what it actually means.
        lines.append(
            _wrap(
                "A best estimate of 0 does NOT mean nothing was missed. It "
                "means no labeled relevant message fell below the threshold; "
                "the interval above is the honest range, and it is not zero."
            )
        )
    if missed.unrepresented_population > 0:
        lines.append(
            _wrap(
                f"{missed.unrepresented_population} judged message(s) fall in "
                "score bands where nothing was labeled, so they are outside "
                "this estimate entirely. Label more messages to bring them in."
            )
        )
    lines.append(_wrap(missed.basis))
    return "\n".join(lines)


def render_calibration_text(
    summary: CalibrationSummary,
    *,
    z: float = Z_95,
    show_curve: bool = True,
) -> str:
    """The whole calibration screen: sample, curve, table, operating point,
    intervals, policy, and the missed-message estimate."""
    result = summary.result
    conf = _confidence_label(z)
    parts: list[str] = []
    parts.append("CALIBRATION ON HAND LABELS")
    parts.append(
        f"  Labeled sample: {result.sample_size} message(s), "
        f"{result.positives_in_sample} labeled relevant."
    )
    parts.append(
        _wrap(
            "Every figure below is estimated from that sample, weighted to "
            "undo the stratified sampling, and applies to the judged messages "
            "in this store."
        )
    )
    parts.append("")
    if show_curve:
        parts.append("PRECISION / RECALL CURVE")
        parts.append(render_pr_curve(result))
        parts.append("")
    parts.append("THRESHOLD SWEEP")
    parts.append(render_sweep_table(result))
    parts.append("")
    parts.append("CHOSEN OPERATING POINT")
    parts.append(f"  Threshold: {result.chosen_threshold:.2f}")
    parts.append(
        f"  Precision: {result.precision_at_chosen:.2f}   {conf} CI "
        f"[{result.precision_ci.low:.2f}, {result.precision_ci.high:.2f}]"
    )
    parts.append(
        f"  Recall:    {result.recall_at_chosen:.2f}   {conf} CI "
        f"[{result.recall_ci.low:.2f}, {result.recall_ci.high:.2f}]"
    )
    parts.append(_wrap(result.policy))
    parts.append("")
    parts.append(render_missed_estimate(summary.missed, z=z))
    return "\n".join(parts)


def render_curve_rows(result: CalibrationResult) -> list[dict[str, float | bool]]:
    """The curve as plain jsonable rows for the report and ``--json``."""
    return [
        {
            "threshold": pt.threshold,
            "precision": pt.precision,
            "recall": pt.recall,
            "f1": pt.f1,
            "chosen": pt.chosen,
        }
        for pt in curve_points(result)
    ]


def format_labeling_prompt(
    window_lines: Sequence[str], *, index: int, total: int
) -> str:
    """Header the CLI prints above a message being labeled. Kept here so the
    labeling UI wording lives with the rest of the calibration text."""
    head = (
        f"Message {index} of {total}. Is this message about the issue? "
        "The model's score is deliberately hidden."
    )
    return "\n".join([head, *window_lines])
