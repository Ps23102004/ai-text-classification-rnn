"""M7: the terminal report.

Same NORMATIVE section order as the HTML report (SPEC.md M7): disclaimer,
reliability, ablation, objections, manifest. Plain ASCII in the chrome, no ANSI
colour, every line fitted to the requested width. Sentence text and objection
quotes are user/model content and are passed through as they are (a document is
allowed to contain characters outside ASCII); nothing this module writes itself
leaves the ASCII range.

Significance is carried by markers and by the printed q-value, never by colour --
there is no colour here at all, which is the strongest form of that rule.
"""
from __future__ import annotations

import math
from typing import Sequence

from thousand_readers.report import common
from thousand_readers.types import PanelResult, SentenceEffect

__all__ = ["render_terminal"]

#: Below this the stat table cannot be laid out honestly, and silently dropping
#: columns would hide intervals -- which is the one thing this report may not do.
MIN_WIDTH: int = 56


def _rule(char: str, width: int) -> str:
    return char * width


def _heading(text: str, width: int, char: str = "-") -> list[str]:
    return [text, _rule(char, min(width, len(text)))]


def _kv_leaders(pairs: Sequence[tuple[str, str]], width: int, indent: str = "  ") -> list[str]:
    """Dotted-leader key/value lines, wrapped if a value is long."""
    key_w = max((len(k) for k, _ in pairs), default=0)
    out: list[str] = []
    for key, value in pairs:
        prefix = f"{indent}{key} {'.' * max(1, key_w - len(key) + 3)} "
        avail = width - len(prefix)
        if avail < 8:
            out.append(f"{indent}{key}:")
            out.extend(common.wrap(value, width, indent=indent + "    "))
            continue
        lines = common.wrap(value, width, indent=" " * len(prefix))
        if not lines:
            out.append(prefix.rstrip())
            continue
        out.append(prefix + lines[0].lstrip())
        out.extend(lines[1:])
    return out


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def _header(result: PanelResult, width: int) -> list[str]:
    m = result.manifest
    title = result.document.title.strip() or result.document.id
    lines = [_rule("=", width), "THOUSAND READERS -- sentence-level ablation measurement"]
    lines.extend(common.wrap(f"document: {title}", width))
    lines.extend(
        common.wrap(
            f"run {m.run_id}  |  {len(result.personas)} sampled personas  |  "
            f"{len(result.effects)} of {result.document.n_sentences} sentences measured  |  "
            f"{m.n_calls_made} reads made",
            width,
        )
    )
    lines.append(_rule("=", width))
    return lines


def _disclaimer_block(result: PanelResult, width: int) -> list[str]:
    lines = _heading("WHAT THIS MEASURES", width)
    lines.extend(common.wrap(result.disclaimer, width))
    return lines


def _band_gauge(spearman_brown: float, width: int) -> list[str]:
    """An ASCII gauge of the 0-1 reliability scale with the run's value marked."""
    inner = max(20, min(64, width - 12))
    if not math.isfinite(spearman_brown):
        return [f"  0.0 [{'?' * inner}] 1.0", "       value not computable"]
    cells = ["-"] * inner
    b60 = min(inner - 1, int(round(0.60 * inner)))
    b80 = min(inner - 1, int(round(0.80 * inner)))
    cells[b60] = "|"
    cells[b80] = "|"
    pos = min(inner - 1, max(0, int(round(min(1.0, max(0.0, spearman_brown)) * (inner - 1)))))
    cells[pos] = "X"
    label = [" "] * inner
    for text, at in (("0.60", b60), ("0.80", b80)):
        start = max(0, min(inner - len(text), at - len(text) // 2))
        for i, ch in enumerate(text):
            label[start + i] = ch
    return [f"  0.0 [{''.join(cells)}] 1.0", "       " + "".join(label).rstrip()]


def _reliability_block(result: PanelResult, width: int) -> list[str]:
    rel = result.reliability
    band = common.reliability_band(rel.spearman_brown)
    lines = _heading("1. PANEL RELIABILITY", width)
    lines.extend(
        common.wrap(
            "Was the instrument stable? Two independent halves of the panel ranked the same "
            "sentences. If they disagree, nothing below is worth reading.",
            width,
        )
    )
    lines.append("")
    lines.extend(
        common.wrap(
            f"Spearman-Brown corrected split-half reliability: "
            f"{common.fmt_plain(rel.spearman_brown)}  --  {band.verdict}",
            width,
            indent="  ",
        )
    )
    lines.extend(_band_gauge(rel.spearman_brown, width))
    lines.append("")
    lines.extend(common.wrap(band.reading, width, indent="  "))
    lines.append("")
    lines.extend(
        _kv_leaders(
            [
                ("spearman-brown", common.fmt_plain(rel.spearman_brown)),
                ("mean split-half r", common.fmt_plain(rel.split_half_r)),
                ("splits averaged", str(rel.n_splits)),
            ],
            width,
        )
    )
    lines.append("")
    lines.extend(common.wrap("method: " + rel.method, width, indent="  "))
    lines.extend(
        common.wrap(
            "This statistic is an average over the splits of one panel, not an estimate of a "
            "population quantity, so it is reported without an interval. Every sentence-level "
            "number below carries one.",
            width,
            indent="  ",
        )
    )
    return lines


def _bar(delta: float, scale: float, cell_width: int) -> str:
    """Diverging ASCII bar centred on a zero rule, '#' scaled to max |delta|."""
    if cell_width < 5:
        return ""
    half = (cell_width - 1) // 2
    if not math.isfinite(delta) or scale <= 0:
        return " " * half + "|" + " " * half
    n = int(round(min(1.0, abs(delta) / scale) * half))
    if delta >= 0:
        return " " * half + "|" + "#" * n + " " * (half - n)
    return " " * (half - n) + "#" * n + "|" + " " * half


def _ablation_block(result: PanelResult, width: int) -> list[str]:
    alpha = result.manifest.stats.alpha
    ranked = common.ranked_effects(result)
    scale = common.delta_scale(result.effects)
    n_flagged = sum(1 for e in result.effects if e.significant)

    lines = _heading(f"2. ABLATION MAP -- {common.DELTA_COLUMN_HEADER}", width)
    lines.extend(
        common.wrap(
            "Each sentence was deleted and the whole panel re-read the document. "
            + common.SIGN_LEGEND,
            width,
        )
    )
    lines.extend(
        common.wrap(
            f"Intervals are {common.fmt_percent(result.manifest.stats.ci_level)} percentile "
            "bootstrap intervals resampling whole personas. A sentence whose interval spans "
            "zero has not been shown to do anything.",
            width,
        )
    )
    lines.extend(
        common.wrap(
            f"Marks: ** q <= {alpha / 5.0:g}, * q <= {alpha:g}, "
            f"'.' did NOT survive FDR correction and is not a finding. "
            f"{n_flagged} of {len(result.effects)} sentences survived. "
            f"Bars are '#' scaled to the largest measured change "
            f"({common.fmt_plain(scale, 2)} z), centred on zero.",
            width,
        )
    )
    lines.append("")

    # Fixed column widths, summed once so the bar column can claim exactly the
    # remainder. Every row is built from these same constants, so the header rule,
    # the header labels and the data rows cannot drift out of alignment.
    prefix_w = 3 + 3 + 2 + 7 + 2 + 18 + 2 + 8 + 2 + 3 + 2  # = 52
    bar_w = max(0, width - prefix_w)
    half = (bar_w - 1) // 2
    if bar_w >= 13:
        lo_label = "-" + common.fmt_plain(scale, 2)
        hi_label = "+" + common.fmt_plain(scale, 2)
        bar_head = f"{lo_label:<{half}}|{hi_label:>{half}}"
    else:
        bar_head = ""
    lines.append(
        (f"   idx  {'delta':>7}  {'95% CI':^18}  {'q':>8}  fdr  {bar_head}").rstrip()
    )
    lines.append(
        ("   ---  " + "-" * 7 + "  " + "-" * 18 + "  " + "-" * 8 + "  ---  " + "-" * bar_w).rstrip()
    )

    for eff in ranked:
        marker = common.significance_marker(eff, alpha) or "."
        ci = (
            f"[{eff.ci_low:>7.3f}, {eff.ci_high:>7.3f}]"
            if _finite_ci(eff)
            else common.fmt_ci(eff.ci_low, eff.ci_high)
        )
        row = (
            f"   {eff.sentence_index:>3}  {common.fmt_signed(eff.mean_z_delta):>7}  "
            f"{ci:<18}  {common.fmt_q(eff.q_value):>8}  {marker:<3}  "
            f"{_bar(eff.mean_z_delta, scale, bar_w)}"
        )
        lines.append(row.rstrip())
        lines.extend(
            common.wrap('"' + " ".join(eff.sentence_text.split()) + '"', width, indent=" " * 8)
        )
        lines.append("")

    lines.extend(common.wrap(common.fdr_footnote(len(result.effects), alpha), width))
    dropped = result.manifest.dropped_sentence_indices
    if dropped:
        lines.append("")
        lines.extend(
            common.wrap(
                f"WARNING: {len(dropped)} sentence(s) were NOT measured in this run "
                f"(indices {', '.join(str(i) for i in dropped)}); the grid limit of "
                f"{result.manifest.grid.max_sentences} sentences was reached and truncation "
                "was explicitly allowed. Their effect is unknown.",
                width,
            )
        )
    return lines


def _finite_ci(eff: SentenceEffect) -> bool:
    return math.isfinite(eff.ci_low) and math.isfinite(eff.ci_high)


def _objections_block(result: PanelResult, width: int) -> list[str]:
    lines = _heading("3. OBJECTION CLUSTERS", width)
    lines.extend(
        common.wrap(
            "Free-text objections from every read, clustered by wording and ranked by persona "
            "share. Cluster labels are the one place this product asks the model to interpret "
            "rather than measure, and every label below is model-proposed.",
            width,
        )
    )
    rows = common.cluster_rows(result)
    if not rows:
        lines.append("")
        lines.extend(common.wrap("No objections were recorded in this run.", width, indent="  "))
        return lines
    for row in rows:
        lines.append("")
        lines.extend(
            common.wrap(f"#{row.rank}  {row.label}  (model-proposed label)", width, indent="  ")
        )
        lines.extend(
            common.wrap(
                f"{common.fmt_percent(row.share)} of objecting personas "
                f"({row.n_personas} of {row.n_personas_objecting}), "
                f"{common.fmt_percent(result.manifest.stats.ci_level)} CI "
                f"[{common.fmt_percent(row.share_low, 1)}, {common.fmt_percent(row.share_high, 1)}]"
                f"  |  {len(row.cluster.member_keys)} reads",
                width,
                indent="      ",
            )
        )
        for ex in row.exemplars:
            lines.extend(common.wrap('"' + " ".join(ex.split()) + '"', width, indent="      "))
    return lines


def _manifest_block(result: PanelResult, width: int) -> list[str]:
    m = result.manifest
    lines = _heading("4. RUN MANIFEST", width)
    dropped = m.dropped_sentence_indices
    if dropped:
        lines.extend(
            common.wrap(
                f"WARNING: dropped sentences {', '.join(str(i) for i in dropped)} -- "
                f"{len(dropped)} sentence(s) were not measured because the grid limit of "
                f"{m.grid.max_sentences} was reached with truncation explicitly allowed.",
                width,
            )
        )
        lines.append("")
    pairs = [
        ("run id", m.run_id),
        ("document", f"{m.document_id} (sha256 {m.document_sha256[:16]})"),
        ("backend", m.backend_name),
        ("model", m.model),
        (
            "grid",
            f"{m.grid.n_personas} personas x ({m.grid.baseline_repeats} baseline + "
            f"{len(result.effects)} x {m.grid.ablated_repeats} ablated) reads, "
            f"max_sentences {m.grid.max_sentences}",
        ),
        ("calls planned", str(m.n_calls_planned)),
        ("calls made", str(m.n_calls_made)),
        ("cache hits", str(m.n_cache_hits)),
        ("panel seed", str(m.grid.panel_seed)),
        ("stats seed", str(m.stats.stats_seed)),
        ("bootstrap draws", str(m.stats.bootstrap_n)),
        ("reliability splits", str(m.stats.reliability_splits)),
        ("alpha (FDR)", f"{m.stats.alpha:g}"),
        ("sd floor / shrink k", f"{m.stats.sd_floor:g} / {m.stats.sd_shrink_k:g}"),
        ("rubric items", ", ".join(result.rubric.item_keys)),
        ("personas / baselines", f"{len(result.personas)} / {len(result.baselines)}"),
        ("sentences measured", f"{len(result.effects)} of {result.document.n_sentences}"),
        ("dropped sentences", ", ".join(str(i) for i in dropped) if dropped else "none"),
        ("started at", m.started_at),
        ("duration", common.fmt_duration(m.duration_s)),
        ("schema version", m.schema_version),
    ]
    lines.extend(_kv_leaders(pairs, width))
    return lines


def _enforce_width(lines: Sequence[str], width: int) -> list[str]:
    """Last-resort guarantee that no line exceeds ``width``.

    Over-long lines are WRAPPED, never truncated: this report may not drop a
    digit of an interval to fit a terminal."""
    out: list[str] = []
    for line in lines:
        if len(line) <= width:
            out.append(line.rstrip() if line.strip() else "")
            continue
        indent = " " * min(8, len(line) - len(line.lstrip()))
        out.extend(common.wrap(line.strip(), width, indent=indent))
    return out


def render_terminal(result: PanelResult, width: int = 100) -> str:
    """Render the whole report as plain ASCII text fitted to ``width`` columns."""
    if width < MIN_WIDTH:
        raise ValueError(f"width must be >= {MIN_WIDTH} to render intervals honestly, got {width}")
    blocks: list[list[str]] = [
        _header(result, width),
        _disclaimer_block(result, width),
        _reliability_block(result, width),
        _ablation_block(result, width),
        _objections_block(result, width),
        _manifest_block(result, width),
    ]
    lines: list[str] = []
    for i, block in enumerate(blocks):
        if i:
            lines.append("")
        lines.extend(block)
    return "\n".join(_enforce_width(lines, width)) + "\n"
