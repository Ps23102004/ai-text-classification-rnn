"""Shared, presentation-neutral computation for both renderers (M7).

ADDITIVE to SPEC.md M7, which lists only ``html.py``, ``terminal.py`` and the
jinja template. Justification: the two renderers must agree exactly on the
things the product's argument depends on -- the reliability band verdict, the
ranking order, which sentences count as flagged, the FDR footnote wording, and
the denominator behind ``persona_share``. Duplicating that logic in two files
is how the HTML report and the terminal report drift apart and start telling the
user different stories. It lives here once; ``html.py`` and ``terminal.py`` are
pure formatting on top of it. No public API from SPEC.md is changed.

Nothing in this module renders markup, and nothing here interprets a number
beyond what SPEC.md fixes.
"""
from __future__ import annotations

import math
import textwrap
from dataclasses import dataclass
from typing import Mapping, Sequence

from thousand_readers.stats.proportions import wilson_interval
from thousand_readers.types import (
    Document,
    ObjectionCluster,
    PanelResult,
    Reliability,
    Sentence,
    SentenceEffect,
)

__all__ = [
    "DELTA_COLUMN_HEADER",
    "ReliabilityBand",
    "reliability_band",
    "fdr_footnote",
    "ClusterRow",
    "cluster_rows",
    "DocSegment",
    "document_segments",
    "ranked_effects",
    "effects_by_index",
    "significance_marker",
    "tint_strength",
    "delta_scale",
    "ci_domain",
    "fmt_signed",
    "fmt_plain",
    "fmt_ci",
    "fmt_q",
    "fmt_percent",
    "fmt_duration",
    "wrap",
]

#: NORMATIVE column header for ``SentenceEffect.mean_z_delta`` (SPEC.md M7 section 3).
DELTA_COLUMN_HEADER: str = "score change when removed (z)"

#: What the sign means, in the one wording both renderers use.
SIGN_LEGEND: str = (
    "Positive means the panel scored the document HIGHER without the sentence, "
    "so the sentence is costing you. Negative means removing it hurt, so it is helping."
)


# ---------------------------------------------------------------------------
# Reliability banding
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReliabilityBand:
    """The plain-language reading of a Spearman-Brown corrected split-half value.

    ``key`` is a stable slug for CSS/markup; ``verdict`` is the short label and
    ``reading`` is the sentence the user actually needs. Thresholds are fixed by
    SPEC.md M7 section 2 and are not tunable: a report that could move its own
    goalposts is not a reliability statement."""

    key: str
    verdict: str
    reading: str


def reliability_band(spearman_brown: float) -> ReliabilityBand:
    """Band a Spearman-Brown value. NaN is reported as unusable, never as good."""
    if not math.isfinite(spearman_brown):
        return ReliabilityBand(
            key="unusable",
            verdict="not computable",
            reading=(
                "The reliability statistic could not be computed for this run, so nothing "
                "below has a demonstrated stability. Do not act on any single sentence."
            ),
        )
    if spearman_brown >= 0.80:
        return ReliabilityBand(
            key="stable",
            verdict="stable instrument",
            reading=(
                "Two independent halves of the panel ranked the sentences the same way. "
                "The ordering below is reproducible at this panel size."
            ),
        )
    if spearman_brown >= 0.60:
        return ReliabilityBand(
            key="moderate",
            verdict="moderate: treat the ranking as approximate",
            reading=(
                "Two halves of the panel broadly agreed but not closely. Trust the top and "
                "bottom of the ranking, not the exact order in the middle."
            ),
        )
    return ReliabilityBand(
        key="unstable",
        verdict="unstable: increase repeats or panel size before trusting any single sentence below",
        reading=(
            "Two halves of the panel did not agree. This run did not measure a stable "
            "signal; the numbers below are mostly noise and no sentence should be edited "
            "on their evidence alone."
        ),
    )


def fdr_footnote(n_sentences: int, alpha: float) -> str:
    """The multiple-comparison footnote, in the wording SPEC.md M7 section 3 fixes."""
    return (
        f"q-values are Benjamini-Hochberg adjusted across all {n_sentences} sentences; "
        f"sentences are flagged only on corrected q <= {alpha:g}. "
        f"{n_sentences} sentences means {n_sentences} simultaneous tests, so an uncorrected "
        "p-value here would be meaningless."
    )


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------


def effects_by_index(result: PanelResult) -> dict[int, SentenceEffect]:
    return {e.sentence_index: e for e in result.effects}


def ranked_effects(result: PanelResult) -> tuple[SentenceEffect, ...]:
    """Effects ordered by ``mean_z_delta`` descending (most costly sentence first).

    Ties break on sentence index so the order is total and reproducible. NaN
    deltas sort last rather than randomly, so a broken cell cannot land on top."""

    def sort_key(e: SentenceEffect) -> tuple[int, float, int]:
        d = e.mean_z_delta
        if not math.isfinite(d):
            return (1, 0.0, e.sentence_index)
        return (0, -d, e.sentence_index)

    return tuple(sorted(result.effects, key=sort_key))


def significance_marker(effect: SentenceEffect, alpha: float) -> str:
    """``**`` for q <= alpha/5, ``*`` for q <= alpha, ``""`` otherwise.

    Driven by ``effect.significant`` (which types.py pins to the corrected
    q-value) so a renderer can never invent a flag the statistics did not make."""
    if not effect.significant:
        return ""
    return "**" if effect.q_value <= alpha / 5.0 else "*"


def delta_scale(effects: Sequence[SentenceEffect], floor: float = 0.5) -> float:
    """Scale for tints and bars: the largest measured |delta|, floored.

    The floor stops a document with no real effects from rendering its largest
    piece of noise at full saturation."""
    finite = [abs(e.mean_z_delta) for e in effects if math.isfinite(e.mean_z_delta)]
    return max(floor, max(finite) if finite else floor)


def ci_domain(effects: Sequence[SentenceEffect], floor: float = 0.2) -> float:
    """Symmetric x-domain covering every CI, so error bars share one scale."""
    vals: list[float] = []
    for e in effects:
        for v in (e.ci_low, e.ci_high, e.mean_z_delta):
            if math.isfinite(v):
                vals.append(abs(v))
    return max(floor, max(vals) if vals else floor) * 1.06


def tint_strength(effect: SentenceEffect, scale: float, unflagged_factor: float = 0.30) -> float:
    """Tint depth in [0, 1] for the ablation map.

    Full saturation is reserved for effects that survived FDR correction; every
    other sentence is drawn faded, so "did not survive correction" is visible in
    the map rather than silently folded in with the real findings."""
    d = effect.mean_z_delta
    if not math.isfinite(d) or scale <= 0:
        return 0.0
    strength = min(1.0, abs(d) / scale)
    if not effect.significant:
        strength *= unflagged_factor
    return round(strength, 4)


# ---------------------------------------------------------------------------
# Document segmentation for the map
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DocSegment:
    """One piece of the document as the ablation map walks it.

    ``sentence is None`` marks the inter-sentence whitespace (paragraph breaks,
    line breaks) that must be reproduced so the map looks like the document."""

    text: str
    sentence: Sentence | None
    effect: SentenceEffect | None


def document_segments(document: Document, effects: Mapping[int, SentenceEffect]) -> tuple[DocSegment, ...]:
    """Walk the document text, alternating gap text and sentence spans.

    Every character of ``document.text`` appears exactly once, in order. A
    sentence with no effect (dropped by grid truncation) yields ``effect=None``
    and must be rendered as explicitly unmeasured, never as a zero effect."""
    segments: list[DocSegment] = []
    cursor = 0
    for s in document.sentences:
        if s.start > cursor:
            segments.append(DocSegment(text=document.text[cursor : s.start], sentence=None, effect=None))
        segments.append(DocSegment(text=s.text, sentence=s, effect=effects.get(s.index)))
        cursor = s.end
    if cursor < len(document.text):
        segments.append(DocSegment(text=document.text[cursor:], sentence=None, effect=None))
    return tuple(segments)


# ---------------------------------------------------------------------------
# Objection clusters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClusterRow:
    """A cluster prepared for display, with an interval on its share.

    ``share_low``/``share_high`` are the Wilson score interval for
    ``n_personas`` of ``n_personas_objecting``. The product's rule is that no
    number is rendered without its interval, and a raw share out of 24 personas
    is exactly the kind of number that reads as precise and is not."""

    cluster: ObjectionCluster
    rank: int
    n_personas: int
    n_personas_objecting: int
    share: float
    share_low: float
    share_high: float
    exemplars: tuple[str, ...]

    @property
    def label(self) -> str:
        return self.cluster.label

    @property
    def label_source(self) -> str:
        return self.cluster.label_source


def objecting_persona_count(clusters: Sequence[ObjectionCluster]) -> int:
    """Distinct personas with any objection: the denominator behind persona_share.

    Counted from the member keys rather than inverting the stored float share,
    because the clustering partitions every objection read into exactly one
    cluster, so the union of member personas IS that denominator."""
    ids: set[str] = set()
    for c in clusters:
        for k in c.member_keys:
            ids.add(k.persona_id)
    return len(ids)


def cluster_rows(result: PanelResult) -> tuple[ClusterRow, ...]:
    """Clusters ranked by persona share descending, each with a Wilson interval."""
    clusters = tuple(result.objection_clusters)
    denom = objecting_persona_count(clusters)
    ordered = sorted(clusters, key=lambda c: (-c.persona_share, c.cluster_id))
    rows: list[ClusterRow] = []
    for rank, c in enumerate(ordered, start=1):
        n = int(c.n_personas)
        if denom >= 1 and 0 <= n <= denom:
            low, high = wilson_interval(n, denom)
        else:
            # Cannot form an honest interval without a sound denominator; say so
            # by widening to the whole range rather than by inventing precision.
            low, high = 0.0, 1.0
        rows.append(
            ClusterRow(
                cluster=c,
                rank=rank,
                n_personas=n,
                n_personas_objecting=denom,
                share=float(c.persona_share),
                share_low=low,
                share_high=high,
                exemplars=tuple(c.exemplars),
            )
        )
    return tuple(rows)


# ---------------------------------------------------------------------------
# Number formatting (shared so both renderers print the same digits)
# ---------------------------------------------------------------------------


def _nan_guard(x: float, dp: int) -> str | None:
    if math.isnan(x):
        return "nan"
    if math.isinf(x):
        return "+inf" if x > 0 else "-inf"
    return None


def fmt_signed(x: float, dp: int = 3) -> str:
    guard = _nan_guard(x, dp)
    return guard if guard is not None else f"{x:+.{dp}f}"


def fmt_plain(x: float, dp: int = 3) -> str:
    guard = _nan_guard(x, dp)
    return guard if guard is not None else f"{x:.{dp}f}"


def fmt_ci(low: float, high: float, dp: int = 3) -> str:
    """The interval, always in ``[lo, hi]`` form. Never call this optional."""
    return f"[{fmt_plain(low, dp)}, {fmt_plain(high, dp)}]"


def fmt_q(q: float) -> str:
    if math.isnan(q):
        return "nan"
    if q < 1e-4:
        return "<0.0001"
    return f"{q:.4f}"


def fmt_percent(x: float, dp: int = 0) -> str:
    guard = _nan_guard(x, dp)
    return guard if guard is not None else f"{x * 100:.{dp}f}%"


def fmt_duration(seconds: float) -> str:
    """``h:mm:ss`` for anything past a minute, seconds with two decimals below it."""
    if not math.isfinite(seconds) or seconds < 0:
        return "unknown"
    if seconds < 60:
        return f"{seconds:.2f} s"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def wrap(text: str, width: int, indent: str = "") -> list[str]:
    """Word-wrap to ``width`` INCLUDING ``indent``, breaking over-long tokens.

    Long tokens are broken rather than allowed to overflow: the terminal
    renderer promises every line fits, and a pasted URL in a user document must
    not be able to break that promise."""
    if width <= len(indent) + 1:
        raise ValueError(f"width {width} too small for indent of {len(indent)}")
    out: list[str] = []
    for para in text.split("\n"):
        if not para.strip():
            out.append(indent.rstrip())
            continue
        out.extend(
            textwrap.wrap(
                para,
                width=width,
                initial_indent=indent,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
                replace_whitespace=True,
                drop_whitespace=True,
            )
            or [indent.rstrip()]
        )
    return out


def reliability_summary(rel: Reliability) -> str:
    """One sentence stating what was correlated with what, for both renderers."""
    return (
        f"Spearman-Brown corrected split-half reliability over {rel.n_splits} random splits "
        f"of the panel; the uncorrected mean split correlation was {fmt_plain(rel.split_half_r)}."
    )
