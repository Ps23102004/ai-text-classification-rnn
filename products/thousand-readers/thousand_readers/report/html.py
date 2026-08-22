"""M7: the self-contained HTML report.

Section order is NORMATIVE (SPEC.md M7): disclaimer, then reliability, then the
ablation map, then objection clusters, then the run manifest. The order is the
product's argument -- you are told whether the instrument was stable, and what
it does not claim, before you are shown a single sentence-level number.

Self-containment is a hard constraint: no http(s) or protocol-relative URLs, no
``@import``, no webfonts, no scripts. Everything is inline CSS and inline SVG,
and the file opens identically on a laptop with no network.
"""
from __future__ import annotations

import html as _htmllib
import math
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markupsafe import Markup, escape

from thousand_readers.report import common
from thousand_readers.types import PanelResult, SentenceEffect

__all__ = ["render_html", "write_html"]

_TEMPLATE_DIR: Path = Path(__file__).resolve().parent / "templates"
_TEMPLATE_NAME: str = "report.html.j2"

#: Table snippet length. The full sentence is always in the map above and in the
#: row's title attribute; the table is for comparing numbers, not for reading.
_SNIPPET_CHARS: int = 104

_ERRORBAR_W: int = 240
_ERRORBAR_H: int = 20


def _environment() -> Environment:
    # autoescape ON: document text, objection quotes and model-proposed labels are
    # all untrusted input. Markup() is used deliberately and only for markup this
    # module builds itself, where every interpolated string is escape()d by hand.
    return Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=select_autoescape(default=True, default_for_string=True),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def _text_markup(text: str) -> Markup:
    """Escape for TEXT content only, leaving quote characters as typed.

    Used for the validity disclaimer, which SPEC.md requires to appear verbatim
    in the report. markupsafe's escape() also rewrites apostrophes to &#39;,
    which would silently mangle "the model's simulated panel" and break the one
    string in this product that must never be paraphrased. Escaping &, < and >
    keeps the output structurally safe even if a caller supplies a custom
    disclaimer, while leaving the shipped constant byte-identical. Autoescape
    stays ON for everything else."""
    return Markup(_htmllib.escape(text, quote=False))


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= _SNIPPET_CHARS:
        return flat
    return flat[: _SNIPPET_CHARS - 3].rstrip() + "..."


def _direction(effect: SentenceEffect) -> str:
    """Colour family: positive delta = costing you (warm), negative = helping (cool)."""
    if effect.mean_z_delta > 0:
        return "pos"
    if effect.mean_z_delta < 0:
        return "neg"
    return "zero"


def _stat_title(effect: SentenceEffect, alpha: float) -> str:
    marker = common.significance_marker(effect, alpha)
    flag = "flagged after FDR correction" if effect.significant else "not flagged after FDR correction"
    return (
        f"Sentence {effect.sentence_index}. "
        f"{common.DELTA_COLUMN_HEADER}: {common.fmt_signed(effect.mean_z_delta)} "
        f"(95% CI {common.fmt_ci(effect.ci_low, effect.ci_high)}), "
        f"q = {common.fmt_q(effect.q_value)}{(' ' + marker) if marker else ''}, {flag}. "
        f"{effect.n_reads} reads from {effect.n_personas} personas."
    )


def _annotation(effect: SentenceEffect, alpha: float) -> str:
    marker = common.significance_marker(effect, alpha)
    tail = f" {marker}" if marker else ""
    return (
        f"{common.fmt_signed(effect.mean_z_delta, 2)} "
        f"{common.fmt_ci(effect.ci_low, effect.ci_high, 2)} "
        f"q {common.fmt_q(effect.q_value)}{tail}"
    )


def _document_html(result: PanelResult) -> Markup:
    """The ablation map: the document, tinted sentence by sentence.

    Built here rather than in the template because the map is inside a
    ``white-space: pre-wrap`` block, where template indentation would become
    visible whitespace in the rendered document."""
    alpha = result.manifest.stats.alpha
    effects = common.effects_by_index(result)
    scale = common.delta_scale(result.effects)
    parts: list[str] = []
    for seg in common.document_segments(result.document, effects):
        if seg.sentence is None:
            parts.append(str(escape(seg.text)))
            continue
        eff = seg.effect
        if eff is None:
            parts.append(
                f'<span class="sent sent-unmeasured" title="Sentence {seg.sentence.index}: '
                f'not measured in this run (dropped by the grid limit); its effect is unknown.">'
                f"{escape(seg.text)}"
                f'<span class="ann ann-unmeasured">not measured</span></span>'
            )
            continue
        klass = "sent sent-" + _direction(eff) + (" sent-flagged" if eff.significant else " sent-unflagged")
        marker = common.significance_marker(eff, alpha)
        marker_html = f'<sup class="mark">{escape(marker)}</sup>' if marker else ""
        parts.append(
            f'<span class="{klass}" style="--tint:{common.tint_strength(eff, scale)}"'
            f' title="{escape(_stat_title(eff, alpha))}">'
            f"{escape(seg.text)}{marker_html}"
            f'<span class="ann">{escape(_annotation(eff, alpha))}</span></span>'
        )
    return Markup("".join(parts))


def _errorbar_svg(effect: SentenceEffect, domain: float) -> Markup:
    """One inline SVG error bar, drawn on the x-domain shared by every row.

    Colour comes from ``currentColor`` so the light and dark palettes drive it
    from CSS; the bar is never the only carrier of significance (the row also
    prints the marker and the q-value)."""
    w, h = _ERRORBAR_W, _ERRORBAR_H
    pad = 5.0
    mid_y = h / 2.0
    centre = w / 2.0
    span = centre - pad

    def x_of(v: float) -> float:
        if domain <= 0:
            return centre
        return centre + max(-1.0, min(1.0, v / domain)) * span

    lo = x_of(effect.ci_low)
    hi = x_of(effect.ci_high)
    dot = x_of(effect.mean_z_delta)
    label = (
        f"{common.fmt_signed(effect.mean_z_delta)}, 95% CI "
        f"{common.fmt_ci(effect.ci_low, effect.ci_high)}"
    )
    cls = "bar bar-" + _direction(effect) + ("" if effect.significant else " bar-unflagged")
    return Markup(
        f'<svg class="{cls}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
        f'aria-label="{escape(label)}">'
        f'<title>{escape(label)}</title>'
        f'<line class="zero" x1="{centre:.1f}" y1="1" x2="{centre:.1f}" y2="{h - 1}"></line>'
        f'<line class="whisker" x1="{lo:.2f}" y1="{mid_y:.1f}" x2="{hi:.2f}" y2="{mid_y:.1f}"></line>'
        f'<line class="cap" x1="{lo:.2f}" y1="{mid_y - 4:.1f}" x2="{lo:.2f}" y2="{mid_y + 4:.1f}"></line>'
        f'<line class="cap" x1="{hi:.2f}" y1="{mid_y - 4:.1f}" x2="{hi:.2f}" y2="{mid_y + 4:.1f}"></line>'
        f'<circle class="point" cx="{dot:.2f}" cy="{mid_y:.1f}" r="3.2"></circle>'
        "</svg>"
    )


def _build_context(result: PanelResult) -> dict[str, Any]:
    manifest = result.manifest
    alpha = manifest.stats.alpha
    rel = result.reliability
    band = common.reliability_band(rel.spearman_brown)
    ranked = common.ranked_effects(result)
    domain = common.ci_domain(result.effects)

    rows: list[dict[str, Any]] = []
    for rank, eff in enumerate(ranked, start=1):
        rows.append(
            {
                "rank": rank,
                "index": eff.sentence_index,
                "snippet": _snippet(eff.sentence_text),
                "full": " ".join(eff.sentence_text.split()),
                "delta": common.fmt_signed(eff.mean_z_delta),
                "ci": common.fmt_ci(eff.ci_low, eff.ci_high),
                "q": common.fmt_q(eff.q_value),
                "p": common.fmt_q(eff.p_value),
                "marker": common.significance_marker(eff, alpha),
                "significant": eff.significant,
                "direction": _direction(eff),
                "n_reads": eff.n_reads,
                "n_personas": eff.n_personas,
                "svg": _errorbar_svg(eff, domain),
                "title": _stat_title(eff, alpha),
            }
        )

    clusters: list[dict[str, Any]] = []
    for row in common.cluster_rows(result):
        clusters.append(
            {
                "rank": row.rank,
                "label": row.label,
                "label_source": row.label_source,
                "share": common.fmt_percent(row.share),
                "share_ci": (
                    f"{common.fmt_percent(row.share_low)} to {common.fmt_percent(row.share_high)}"
                ),
                "share_pct": round(max(0.0, min(1.0, row.share)) * 100.0, 2),
                "low_pct": round(max(0.0, min(1.0, row.share_low)) * 100.0, 2),
                "high_pct": round(max(0.0, min(1.0, row.share_high)) * 100.0, 2),
                "n_personas": row.n_personas,
                "n_objecting": row.n_personas_objecting,
                "n_reads": len(row.cluster.member_keys),
                "exemplars": list(row.exemplars),
            }
        )

    n_total = result.document.n_sentences
    n_measured = len(result.effects)
    n_flagged = sum(1 for e in result.effects if e.significant)
    dropped = tuple(manifest.dropped_sentence_indices)

    return {
        "title": result.document.title.strip() or result.document.id,
        "document_id": result.document.id,
        "disclaimer": _text_markup(result.disclaimer),
        "sign_legend": common.SIGN_LEGEND,
        "delta_header": common.DELTA_COLUMN_HEADER,
        "alpha": f"{alpha:g}",
        "alpha_strong": f"{alpha / 5.0:g}",
        "ci_level": common.fmt_percent(manifest.stats.ci_level),
        "reliability": {
            "spearman_brown": common.fmt_plain(rel.spearman_brown),
            "split_half_r": common.fmt_plain(rel.split_half_r),
            "n_splits": rel.n_splits,
            "method": rel.method,
            "summary": common.reliability_summary(rel),
            "band_key": band.key,
            "verdict": band.verdict,
            "reading": band.reading,
            # Gauge position; a non-finite reliability parks the marker at zero and the
            # band verdict above it already says the statistic is not computable.
            "marker_pct": round(max(0.0, min(1.0, rel.spearman_brown)) * 100.0, 2)
            if math.isfinite(rel.spearman_brown)
            else 0.0,
        },
        "document_html": _document_html(result),
        "rows": rows,
        "fdr_note": common.fdr_footnote(n_measured, alpha),
        "clusters": clusters,
        "n_total": n_total,
        "n_measured": n_measured,
        "n_flagged": n_flagged,
        "dropped": dropped,
        "manifest": {
            "run_id": manifest.run_id,
            "document_id": manifest.document_id,
            "document_sha256": manifest.document_sha256,
            "backend": manifest.backend_name,
            "model": manifest.model,
            "grid": (
                f"{manifest.grid.n_personas} personas x "
                f"({manifest.grid.baseline_repeats} baseline + "
                f"{n_measured} x {manifest.grid.ablated_repeats} ablated) reads"
            ),
            "panel_seed": manifest.grid.panel_seed,
            "stats_seed": manifest.stats.stats_seed,
            "max_sentences": manifest.grid.max_sentences,
            "bootstrap_n": manifest.stats.bootstrap_n,
            "reliability_splits": manifest.stats.reliability_splits,
            "sd_floor": common.fmt_plain(manifest.stats.sd_floor, 2),
            "sd_shrink_k": common.fmt_plain(manifest.stats.sd_shrink_k, 1),
            "calls_planned": manifest.n_calls_planned,
            "calls_made": manifest.n_calls_made,
            "cache_hits": manifest.n_cache_hits,
            "started_at": manifest.started_at,
            "duration": common.fmt_duration(manifest.duration_s),
            "schema_version": manifest.schema_version,
            "n_personas": len(result.personas),
            "n_baselines": len(result.baselines),
            "rubric_items": ", ".join(result.rubric.item_keys),
        },
    }


def render_html(result: PanelResult) -> str:
    """Render the full self-contained HTML report as a string."""
    env = _environment()
    template = env.get_template(_TEMPLATE_NAME)
    return template.render(**_build_context(result))


def write_html(result: PanelResult, path: str | Path) -> Path:
    """Render and write the report; returns the path written."""
    out = Path(path)
    if out.parent and not out.parent.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(result), encoding="utf-8")
    return out
