"""The contract for Thousand Readers. Every other module builds against this file.

DESIGN OVERVIEW (normative)
===========================

Ablation design
---------------
A run measures ONE document against ONE panel of personas.

* The document is segmented into sentences with exact character spans
  (``Sentence.start``/``Sentence.end`` index into ``Document.text``; the invariant
  ``sentence.text == document.text[start:end]`` is enforced by ``Document``).
* The variant set is: the BASELINE (the untouched document, ``ablated_index=None``,
  variant id ``"baseline"``) plus one variant per sentence i with EXACTLY sentence i
  deleted (variant id ``"ablate_{i:03d}"``). Variant text is reconstructed by code
  (module M2), never by a model.
* Every persona reads every variant: ``baseline_repeats`` times for the baseline,
  ``ablated_repeats`` times for each ablation. The baseline gets more repeats because
  it is the reference measurement for z-scoring; its per-persona mean and sd must be
  the most precise numbers in the run.
* One (persona, variant, repeat) triple is one ``Read``, keyed by ``ReadKey``. The
  seed for a read is ``read_seed(persona.seed, variant_id, repeat_index)`` -- the
  single normative formula, used by the scheduler and relied on for cache resume.

Scoring and sign conventions
----------------------------
* Each read fills the fixed ``Rubric``; the scalar analysed downstream is the
  COMPOSITE: the plain mean of the rubric item scores (``Rubric.composite``).
* Per persona p, the baseline reads give ``PersonaBaseline`` (mean_p, sd_p). Every
  ablated read x by p is z-scored as ``z = (composite(x) - mean_p) / sd_used_p``.
  Centering per persona is what makes a constitutionally harsh persona unable to
  skew the panel. ``sd_used_p`` is the shrunk/floored sd (see M5 spec); both raw and
  used sd are recorded in ``PersonaBaseline``.
* ``SentenceEffect.mean_z_delta`` for sentence i is the mean over personas of the
  per-persona mean z of reads of variant ``ablate_i``. The baseline z is 0 by
  construction, so this IS the measured change caused by removal.

      mean_z_delta > 0  =>  the panel scored the document HIGHER with the sentence
                            removed  =>  the sentence is COSTING you.
      mean_z_delta < 0  =>  removal hurt  =>  the sentence is helping.

  Reports must always label this quantity as "score change when removed" and never
  silently flip its sign.
* Ground-truth files (``GroundTruth``) use the OPPOSITE, authoring-natural sign:
  ``effect`` is the sentence's contribution to the composite while PRESENT
  (positive = helps). The simulator applies the negation internally; the expected
  per-persona z-delta when ablating sentence i is ``-sensitivity_p * effect_i / sd_p``.

Statistical honesty (types-level commitments)
---------------------------------------------
* ``SentenceEffect.significant`` is True ONLY when the Benjamini-Hochberg adjusted
  ``q_value`` clears the run's alpha. There is no field for "significant before
  correction" on purpose.
* Every effect carries a bootstrap CI whose resampling unit is the PERSONA (reads
  within a persona are correlated; see M5).
* ``PanelResult.disclaimer`` defaults to ``VALIDITY_DISCLAIMER`` and reports must
  render it before any number.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

import numpy as np
import numpy.typing as npt

SCHEMA_VERSION: str = "1"

BASELINE_VARIANT_ID: str = "baseline"

#: The honesty rule, verbatim. Single source of truth: the HTML report, the terminal
#: report, the CLI and the README must use this text (or include it unchanged).
VALIDITY_DISCLAIMER: str = (
    "Thousand Readers measures what one language model, prompted to role-play readers, "
    "believes about your document. Every number in this report describes the model's "
    "simulated panel, not real people. It does not predict human behaviour, and no claim "
    "of human predictive validity is made or implied. Treat flagged sentences as leads "
    "to investigate with real readers, not as facts about your audience."
)

#: Canonical objection tags used by fixture ground truth and the simulator's
#: objection templates. The simulator must have templates for each of these and a
#: generic fallback for unknown tags.
OBJECTION_TAGS: frozenset[str] = frozenset(
    {
        "salary_demand",
        "desperation",
        "arrogance",
        "overclaim",
        "jargon",
        "vague_filler",
        "generic_flattery",
        "buzzword",
        "pushy_cta",
    }
)


def stable_seed(*parts: object) -> int:
    """Deterministic 63-bit seed from arbitrary parts.

    Uses sha256, NOT the built-in ``hash()`` (which is salted per process for str).
    Stable across processes, platforms and Python versions; safe for
    ``numpy.random.default_rng``.
    """
    joined = "\x1f".join(str(p) for p in parts)
    digest = hashlib.sha256(joined.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") >> 1


def ablation_variant_id(sentence_index: int) -> str:
    """Variant id for the deletion of sentence ``sentence_index``."""
    if sentence_index < 0:
        raise ValueError(f"sentence_index must be >= 0, got {sentence_index}")
    return f"ablate_{sentence_index:03d}"


def read_seed(persona_seed: int, variant_id: str, repeat_index: int) -> int:
    """THE normative per-read seed formula. The scheduler (M4) must use exactly this."""
    return stable_seed("read", persona_seed, variant_id, repeat_index)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tuple_of_pairs(pairs: Iterable[Sequence[Any]]) -> tuple[tuple[str, str], ...]:
    return tuple((str(a), str(b)) for a, b in pairs)


# ---------------------------------------------------------------------------
# Persona axes and personas (M1 provides DEFAULT_AXES and the sampler)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AxisLevel:
    """One level of one sampling axis, with the prompt fragment it contributes."""

    axis: str
    name: str
    prompt_fragment: str

    def __post_init__(self) -> None:
        if not self.axis or not self.name:
            raise ValueError("AxisLevel.axis and .name must be non-empty")
        if not self.prompt_fragment.strip():
            raise ValueError(f"AxisLevel {self.axis}={self.name} has an empty prompt_fragment")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "AxisLevel":
        return cls(axis=str(d["axis"]), name=str(d["name"]), prompt_fragment=str(d["prompt_fragment"]))


@dataclass(frozen=True)
class PersonaAxis:
    """An explicit sampling axis: role, seniority, skepticism, time_pressure,
    domain_familiarity. Personas are SAMPLED across the product of these axes,
    never hand-written."""

    name: str
    description: str
    levels: tuple[AxisLevel, ...]

    def __post_init__(self) -> None:
        if len(self.levels) < 2:
            raise ValueError(f"axis {self.name!r} needs >= 2 levels")
        names = [lv.name for lv in self.levels]
        if len(set(names)) != len(names):
            raise ValueError(f"axis {self.name!r} has duplicate level names")
        for lv in self.levels:
            if lv.axis != self.name:
                raise ValueError(f"level {lv.name!r} claims axis {lv.axis!r}, expected {self.name!r}")

    @property
    def level_names(self) -> tuple[str, ...]:
        return tuple(lv.name for lv in self.levels)

    def level(self, name: str) -> AxisLevel:
        for lv in self.levels:
            if lv.name == name:
                return lv
        raise KeyError(f"axis {self.name!r} has no level {name!r}")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "PersonaAxis":
        return cls(
            name=str(d["name"]),
            description=str(d["description"]),
            levels=tuple(AxisLevel.from_dict(x) for x in d["levels"]),
        )


@dataclass(frozen=True)
class Persona:
    """One sampled reader.

    ``assignment`` maps axis name -> level name, stored as a tuple of pairs sorted
    by axis name (normalized in __post_init__) so personas are hashable and their
    ids are derivable deterministically. ``system_prompt`` is the fully rendered
    preamble; backends MUST send it first and unchanged for every read by this
    persona, so it forms a stable, cacheable prompt prefix. ``seed`` is the stable
    per-persona seed (derived by M1 via ``stable_seed``)."""

    id: str
    assignment: tuple[tuple[str, str], ...]
    system_prompt: str
    seed: int

    def __post_init__(self) -> None:
        norm = tuple(sorted(_tuple_of_pairs(self.assignment)))
        axes = [a for a, _ in norm]
        if len(set(axes)) != len(axes):
            raise ValueError(f"persona {self.id!r}: duplicate axis in assignment")
        if not self.id:
            raise ValueError("persona id must be non-empty")
        if not self.system_prompt.strip():
            raise ValueError(f"persona {self.id!r} has an empty system_prompt")
        object.__setattr__(self, "assignment", norm)

    @property
    def axes(self) -> dict[str, str]:
        return dict(self.assignment)

    def level(self, axis: str) -> str:
        for a, lv in self.assignment:
            if a == axis:
                return lv
        raise KeyError(f"persona {self.id!r} has no axis {axis!r}")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Persona":
        return cls(
            id=str(d["id"]),
            assignment=_tuple_of_pairs(d["assignment"]),
            system_prompt=str(d["system_prompt"]),
            seed=int(d["seed"]),
        )


# ---------------------------------------------------------------------------
# Document, sentences, ablation variants (M2 constructs these)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Sentence:
    """A sentence with its exact character span in the ORIGINAL document text.

    The span includes any leading list marker ("- ", "1. ") so deleting the
    sentence deletes the whole list item. It never includes surrounding
    whitespace between sentences."""

    index: int
    text: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError("sentence index must be >= 0")
        if not (0 <= self.start < self.end):
            raise ValueError(f"sentence {self.index}: invalid span [{self.start}, {self.end})")
        if len(self.text) != self.end - self.start:
            raise ValueError(
                f"sentence {self.index}: text length {len(self.text)} != span length {self.end - self.start}"
            )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Sentence":
        return cls(index=int(d["index"]), text=str(d["text"]), start=int(d["start"]), end=int(d["end"]))


@dataclass(frozen=True)
class Document:
    """A segmented document. Enforces that spans are exact, ascending and
    non-overlapping, and that indices run 0..n-1. This makes a mis-segmented
    document unrepresentable, not merely discouraged."""

    id: str
    title: str
    text: str
    sentences: tuple[Sentence, ...]

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("document id must be non-empty")
        if not self.sentences:
            raise ValueError(f"document {self.id!r} has no sentences")
        prev_end = -1
        for i, s in enumerate(self.sentences):
            if s.index != i:
                raise ValueError(f"document {self.id!r}: sentence indices must be 0..n-1 in order; got {s.index} at position {i}")
            if s.start < 0 or s.end > len(self.text):
                raise ValueError(f"document {self.id!r}: sentence {i} span out of bounds")
            if s.start <= prev_end:
                raise ValueError(f"document {self.id!r}: sentence {i} overlaps or precedes previous sentence")
            if self.text[s.start : s.end] != s.text:
                raise ValueError(f"document {self.id!r}: sentence {i} text does not match its span")
            prev_end = s.end

    @property
    def n_sentences(self) -> int:
        return len(self.sentences)

    @property
    def text_sha256(self) -> str:
        return sha256_text(self.text)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Document":
        return cls(
            id=str(d["id"]),
            title=str(d["title"]),
            text=str(d["text"]),
            sentences=tuple(Sentence.from_dict(x) for x in d["sentences"]),
        )


@dataclass(frozen=True)
class DocumentVariant:
    """The document with exactly one sentence deleted, or the baseline.

    ``text`` is reconstructed by M2's ``build_variant`` (span removal plus the
    documented whitespace seam cleanup) and must differ from the baseline by
    exactly the deleted sentence."""

    document_id: str
    ablated_index: int | None
    text: str

    def __post_init__(self) -> None:
        if self.ablated_index is not None and self.ablated_index < 0:
            raise ValueError("ablated_index must be None or >= 0")
        if not self.text.strip():
            raise ValueError("variant text must be non-empty")

    @property
    def variant_id(self) -> str:
        if self.ablated_index is None:
            return BASELINE_VARIANT_ID
        return ablation_variant_id(self.ablated_index)

    @property
    def is_baseline(self) -> bool:
        return self.ablated_index is None

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["variant_id"] = self.variant_id
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "DocumentVariant":
        idx = d["ablated_index"]
        return cls(
            document_id=str(d["document_id"]),
            ablated_index=None if idx is None else int(idx),
            text=str(d["text"]),
        )


# ---------------------------------------------------------------------------
# Rubric
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RubricItem:
    """One fixed question every persona answers on an integer scale with anchors."""

    key: str
    question: str
    scale_min: int
    scale_max: int
    anchors: tuple[tuple[int, str], ...]

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("rubric item key must be non-empty")
        if self.scale_min >= self.scale_max:
            raise ValueError(f"rubric item {self.key!r}: scale_min must be < scale_max")
        pts = [int(p) for p, _ in self.anchors]
        if len(set(pts)) != len(pts):
            raise ValueError(f"rubric item {self.key!r}: duplicate anchor points")
        for p in pts:
            if not (self.scale_min <= p <= self.scale_max):
                raise ValueError(f"rubric item {self.key!r}: anchor {p} outside scale")
        object.__setattr__(
            self, "anchors", tuple(sorted((int(p), str(t)) for p, t in self.anchors))
        )

    def clamp(self, value: float) -> int:
        return int(min(self.scale_max, max(self.scale_min, round(value))))

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "RubricItem":
        return cls(
            key=str(d["key"]),
            question=str(d["question"]),
            scale_min=int(d["scale_min"]),
            scale_max=int(d["scale_max"]),
            anchors=tuple((int(p), str(t)) for p, t in d["anchors"]),
        )


@dataclass(frozen=True)
class Rubric:
    """The fixed rubric. The scalar analysed by M5 is ``composite``: the plain mean
    of item scores. Item-level scores remain available on each Read."""

    items: tuple[RubricItem, ...]

    def __post_init__(self) -> None:
        if not self.items:
            raise ValueError("rubric must have at least one item")
        keys = [it.key for it in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("rubric item keys must be unique")

    @property
    def item_keys(self) -> tuple[str, ...]:
        return tuple(it.key for it in self.items)

    def composite(self, scores: Mapping[str, float]) -> float:
        vals: list[float] = []
        for it in self.items:
            if it.key not in scores:
                raise KeyError(f"scores missing rubric item {it.key!r}")
            v = float(scores[it.key])
            if not (it.scale_min <= v <= it.scale_max):
                raise ValueError(f"score for {it.key!r} out of range: {v}")
            vals.append(v)
        return float(sum(vals) / len(vals))

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Rubric":
        return cls(items=tuple(RubricItem.from_dict(x) for x in d["items"]))


DEFAULT_RUBRIC: Rubric = Rubric(
    items=(
        RubricItem(
            key="clarity",
            question="How clear and easy to follow was this document?",
            scale_min=1,
            scale_max=7,
            anchors=((1, "confusing throughout"), (4, "readable with some effort"), (7, "immediately clear")),
        ),
        RubricItem(
            key="credibility",
            question="How credible and trustworthy did the writer seem?",
            scale_min=1,
            scale_max=7,
            anchors=((1, "did not believe them"), (4, "mixed"), (7, "fully credible")),
        ),
        RubricItem(
            key="interest",
            question="How engaging was it -- did you want to keep reading?",
            scale_min=1,
            scale_max=7,
            anchors=((1, "lost me in the first lines"), (4, "skimmed parts"), (7, "held me to the end")),
        ),
        RubricItem(
            key="intent_to_act",
            question="How likely would you be to take the next step (reply, shortlist, fund, book the call)?",
            scale_min=1,
            scale_max=7,
            anchors=((1, "would not act"), (4, "might act"), (7, "would act promptly")),
        ),
    )
)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadKey:
    """Identity of one read within a run: used for grid dedup and cache resume.
    Hashable; the only type that should ever be used as a dict/set key for reads."""

    persona_id: str
    variant_id: str
    repeat_index: int

    def __post_init__(self) -> None:
        if self.repeat_index < 0:
            raise ValueError("repeat_index must be >= 0")
        if not self.persona_id or not self.variant_id:
            raise ValueError("persona_id and variant_id must be non-empty")

    def as_string(self) -> str:
        return f"{self.persona_id}__{self.variant_id}__r{self.repeat_index}"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ReadKey":
        return cls(
            persona_id=str(d["persona_id"]),
            variant_id=str(d["variant_id"]),
            repeat_index=int(d["repeat_index"]),
        )


@dataclass(frozen=True)
class Read:
    """One persona reading one variant once: rubric scores, one free-text
    objection ("the single biggest objection, one sentence"), and the seed that
    produced it. Not hashable in practice (dict field); key by ``key``."""

    key: ReadKey
    scores: Mapping[str, int]
    objection: str
    seed: int
    model: str
    latency_s: float = 0.0

    def __post_init__(self) -> None:
        if not self.scores:
            raise ValueError(f"read {self.key.as_string()}: empty scores")
        for k, v in self.scores.items():
            if int(v) != v:
                raise ValueError(f"read {self.key.as_string()}: score {k}={v!r} is not an integer")

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key.to_dict(),
            "scores": {str(k): int(v) for k, v in self.scores.items()},
            "objection": self.objection,
            "seed": self.seed,
            "model": self.model,
            "latency_s": self.latency_s,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Read":
        return cls(
            key=ReadKey.from_dict(d["key"]),
            scores={str(k): int(v) for k, v in dict(d["scores"]).items()},
            objection=str(d["objection"]),
            seed=int(d["seed"]),
            model=str(d["model"]),
            latency_s=float(d.get("latency_s", 0.0)),
        )


# ---------------------------------------------------------------------------
# Statistics outputs (M5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PersonaBaseline:
    """A persona's own reference measurement on the unablated document.

    ``sd_raw`` is the sample sd of the baseline composites; ``sd_used`` is the
    shrunk-and-floored value actually used as the z-score denominator (see M5 --
    with few baseline repeats a raw per-persona sd is too noisy to divide by)."""

    persona_id: str
    mean: float
    sd_raw: float
    sd_used: float
    n_reads: int

    def __post_init__(self) -> None:
        if self.n_reads < 2:
            raise ValueError(f"baseline for {self.persona_id!r} needs >= 2 reads, got {self.n_reads}")
        if self.sd_used <= 0:
            raise ValueError(f"baseline for {self.persona_id!r}: sd_used must be > 0")
        if self.sd_raw < 0:
            raise ValueError(f"baseline for {self.persona_id!r}: sd_raw must be >= 0")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "PersonaBaseline":
        return cls(
            persona_id=str(d["persona_id"]),
            mean=float(d["mean"]),
            sd_raw=float(d["sd_raw"]),
            sd_used=float(d["sd_used"]),
            n_reads=int(d["n_reads"]),
        )


@dataclass(frozen=True)
class SentenceEffect:
    """The measured effect of deleting one sentence.

    Sign convention (normative, see module docstring): ``mean_z_delta`` is the mean
    z-scored composite of reads WITHOUT the sentence; positive means the document
    scored better without it, i.e. the sentence is costing you.

    ``significant`` is True only when ``q_value`` (Benjamini-Hochberg adjusted over
    all sentences in the run) is <= the run's alpha. It must NEVER be set from the
    raw p-value."""

    sentence_index: int
    sentence_text: str
    mean_z_delta: float
    ci_low: float
    ci_high: float
    n_reads: int
    n_personas: int
    p_value: float
    q_value: float
    significant: bool

    def __post_init__(self) -> None:
        if self.ci_low > self.ci_high:
            raise ValueError(f"sentence {self.sentence_index}: ci_low > ci_high")
        for name in ("p_value", "q_value"):
            v = getattr(self, name)
            if not (0.0 <= v <= 1.0):
                raise ValueError(f"sentence {self.sentence_index}: {name}={v} outside [0, 1]")
        if self.n_reads < 1 or self.n_personas < 1:
            raise ValueError(f"sentence {self.sentence_index}: n_reads and n_personas must be >= 1")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "SentenceEffect":
        return cls(
            sentence_index=int(d["sentence_index"]),
            sentence_text=str(d["sentence_text"]),
            mean_z_delta=float(d["mean_z_delta"]),
            ci_low=float(d["ci_low"]),
            ci_high=float(d["ci_high"]),
            n_reads=int(d["n_reads"]),
            n_personas=int(d["n_personas"]),
            p_value=float(d["p_value"]),
            q_value=float(d["q_value"]),
            significant=bool(d["significant"]),
        )


@dataclass(frozen=True)
class Reliability:
    """Split-half reliability of the per-sentence effect ranking. Reported FIRST in
    every rendering: if the instrument was not stable, no single number below it
    deserves trust. ``method`` documents the splitting scheme in plain language."""

    split_half_r: float
    spearman_brown: float
    n_splits: int
    method: str

    def __post_init__(self) -> None:
        if not (-1.0 <= self.split_half_r <= 1.0):
            raise ValueError("split_half_r must be in [-1, 1]")
        if self.n_splits < 1:
            raise ValueError("n_splits must be >= 1")
        if not self.method.strip():
            raise ValueError("reliability method description must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Reliability":
        return cls(
            split_half_r=float(d["split_half_r"]),
            spearman_brown=float(d["spearman_brown"]),
            n_splits=int(d["n_splits"]),
            method=str(d["method"]),
        )


@dataclass(frozen=True)
class ObjectionCluster:
    """A cluster of free-text objections. ``label`` is proposed by one model call
    and ``label_source`` must say so; the honest quantity is ``persona_share`` --
    the fraction of distinct personas that raised an objection in this cluster."""

    cluster_id: int
    label: str
    label_source: str
    member_keys: tuple[ReadKey, ...]
    n_personas: int
    persona_share: float
    exemplars: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.member_keys:
            raise ValueError(f"cluster {self.cluster_id}: no members")
        if not (0.0 <= self.persona_share <= 1.0):
            raise ValueError(f"cluster {self.cluster_id}: persona_share outside [0, 1]")
        if "model" not in self.label_source.lower():
            raise ValueError(
                f"cluster {self.cluster_id}: label_source must state the label is model-proposed, got {self.label_source!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ObjectionCluster":
        return cls(
            cluster_id=int(d["cluster_id"]),
            label=str(d["label"]),
            label_source=str(d["label_source"]),
            member_keys=tuple(ReadKey.from_dict(x) for x in d["member_keys"]),
            n_personas=int(d["n_personas"]),
            persona_share=float(d["persona_share"]),
            exemplars=tuple(str(x) for x in d["exemplars"]),
        )


# ---------------------------------------------------------------------------
# Run configuration, manifest, cost
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GridConfig:
    """The read grid. Defaults are the shipped honest grid: ~1,800 short reads for
    a 25-sentence document (32 personas x (6 baseline + 25 x 2 ablated)). The
    baseline gets more repeats than each ablation because every z-score divides by
    the baseline sd -- the reference measurement must be the most precise."""

    n_personas: int = 32
    ablated_repeats: int = 2
    baseline_repeats: int = 6
    max_sentences: int = 25
    panel_seed: int = 1234

    def __post_init__(self) -> None:
        if self.n_personas < 2:
            raise ValueError("n_personas must be >= 2")
        if self.ablated_repeats < 1:
            raise ValueError("ablated_repeats must be >= 1")
        if self.baseline_repeats < 2:
            raise ValueError("baseline_repeats must be >= 2 (sd needs >= 2 reads)")
        if self.max_sentences < 1:
            raise ValueError("max_sentences must be >= 1")

    def reads_per_persona(self, n_sentences: int) -> int:
        k = min(n_sentences, self.max_sentences)
        return self.baseline_repeats + k * self.ablated_repeats

    def total_reads(self, n_sentences: int) -> int:
        return self.n_personas * self.reads_per_persona(n_sentences)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "GridConfig":
        return cls(
            n_personas=int(d["n_personas"]),
            ablated_repeats=int(d["ablated_repeats"]),
            baseline_repeats=int(d["baseline_repeats"]),
            max_sentences=int(d["max_sentences"]),
            panel_seed=int(d["panel_seed"]),
        )


@dataclass(frozen=True)
class StatsConfig:
    """Estimation settings. ``sd_floor`` and ``sd_shrink_k`` govern the baseline sd
    shrinkage (M5); ``bootstrap_n`` resamples PERSONAS."""

    bootstrap_n: int = 2000
    ci_level: float = 0.95
    alpha: float = 0.05
    reliability_splits: int = 20
    sd_floor: float = 0.25
    sd_shrink_k: float = 4.0
    stats_seed: int = 7

    def __post_init__(self) -> None:
        if not (0.5 < self.ci_level < 1.0):
            raise ValueError("ci_level must be in (0.5, 1)")
        if not (0.0 < self.alpha < 0.5):
            raise ValueError("alpha must be in (0, 0.5)")
        if self.bootstrap_n < 100:
            raise ValueError("bootstrap_n must be >= 100")
        if self.reliability_splits < 1:
            raise ValueError("reliability_splits must be >= 1")
        if self.sd_floor <= 0:
            raise ValueError("sd_floor must be > 0")

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "StatsConfig":
        return cls(
            bootstrap_n=int(d["bootstrap_n"]),
            ci_level=float(d["ci_level"]),
            alpha=float(d["alpha"]),
            reliability_splits=int(d["reliability_splits"]),
            sd_floor=float(d["sd_floor"]),
            sd_shrink_k=float(d["sd_shrink_k"]),
            stats_seed=int(d["stats_seed"]),
        )


@dataclass(frozen=True)
class CostEstimate:
    """What a run will actually cost, computed BEFORE any call is made.
    ``n_calls`` includes the single cluster-labeling call. ``assumptions`` states
    the latency/concurrency/token arithmetic in plain language so the number can
    be argued with."""

    n_calls: int
    est_prompt_tokens: int
    est_completion_tokens: int
    est_wall_clock_s: float
    grid: GridConfig
    assumptions: str

    @property
    def est_total_tokens(self) -> int:
        return self.est_prompt_tokens + self.est_completion_tokens

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["est_total_tokens"] = self.est_total_tokens
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "CostEstimate":
        return cls(
            n_calls=int(d["n_calls"]),
            est_prompt_tokens=int(d["est_prompt_tokens"]),
            est_completion_tokens=int(d["est_completion_tokens"]),
            est_wall_clock_s=float(d["est_wall_clock_s"]),
            grid=GridConfig.from_dict(d["grid"]),
            assumptions=str(d["assumptions"]),
        )


@dataclass(frozen=True)
class RunManifest:
    """Provenance for a run. ``dropped_sentence_indices`` is non-empty ONLY when the
    user explicitly allowed truncation past ``max_sentences``; the panel must never
    silently truncate the grid."""

    run_id: str
    document_id: str
    document_sha256: str
    backend_name: str
    model: str
    grid: GridConfig
    stats: StatsConfig
    n_calls_planned: int
    n_calls_made: int
    n_cache_hits: int
    dropped_sentence_indices: tuple[int, ...]
    started_at: str
    duration_s: float
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "RunManifest":
        return cls(
            run_id=str(d["run_id"]),
            document_id=str(d["document_id"]),
            document_sha256=str(d["document_sha256"]),
            backend_name=str(d["backend_name"]),
            model=str(d["model"]),
            grid=GridConfig.from_dict(d["grid"]),
            stats=StatsConfig.from_dict(d["stats"]),
            n_calls_planned=int(d["n_calls_planned"]),
            n_calls_made=int(d["n_calls_made"]),
            n_cache_hits=int(d["n_cache_hits"]),
            dropped_sentence_indices=tuple(int(x) for x in d["dropped_sentence_indices"]),
            started_at=str(d["started_at"]),
            duration_s=float(d["duration_s"]),
            schema_version=str(d.get("schema_version", SCHEMA_VERSION)),
        )


@dataclass(frozen=True)
class PanelResult:
    """Everything a report needs. ``effects`` are in document order (sentence 0..n-1
    of the sentences actually measured); rankings are a rendering concern."""

    document: Document
    rubric: Rubric
    personas: tuple[Persona, ...]
    baselines: tuple[PersonaBaseline, ...]
    effects: tuple[SentenceEffect, ...]
    reliability: Reliability
    objection_clusters: tuple[ObjectionCluster, ...]
    manifest: RunManifest
    disclaimer: str = VALIDITY_DISCLAIMER

    def __post_init__(self) -> None:
        if not self.disclaimer.strip():
            raise ValueError("PanelResult.disclaimer must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": self.document.to_dict(),
            "rubric": self.rubric.to_dict(),
            "personas": [p.to_dict() for p in self.personas],
            "baselines": [b.to_dict() for b in self.baselines],
            "effects": [e.to_dict() for e in self.effects],
            "reliability": self.reliability.to_dict(),
            "objection_clusters": [c.to_dict() for c in self.objection_clusters],
            "manifest": self.manifest.to_dict(),
            "disclaimer": self.disclaimer,
        }

    def to_json(self, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "PanelResult":
        return cls(
            document=Document.from_dict(d["document"]),
            rubric=Rubric.from_dict(d["rubric"]),
            personas=tuple(Persona.from_dict(x) for x in d["personas"]),
            baselines=tuple(PersonaBaseline.from_dict(x) for x in d["baselines"]),
            effects=tuple(SentenceEffect.from_dict(x) for x in d["effects"]),
            reliability=Reliability.from_dict(d["reliability"]),
            objection_clusters=tuple(ObjectionCluster.from_dict(x) for x in d["objection_clusters"]),
            manifest=RunManifest.from_dict(d["manifest"]),
            disclaimer=str(d["disclaimer"]),
        )

    @classmethod
    def from_json_file(cls, path: str | Path) -> "PanelResult":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


# ---------------------------------------------------------------------------
# Ground truth (fixtures + simulator)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrueSentenceEffect:
    """Ground-truth effect for one sentence, in AUTHORING sign: ``effect`` is the
    sentence's contribution to the composite while PRESENT (positive = helps).
    ``tag`` names the objection template for strongly negative sentences."""

    index: int
    text: str
    effect: float
    tag: str | None
    note: str

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "TrueSentenceEffect":
        tag = d.get("tag")
        return cls(
            index=int(d["index"]),
            text=str(d["text"]),
            effect=float(d["effect"]),
            tag=None if tag is None else str(tag),
            note=str(d.get("note", "")),
        )


@dataclass(frozen=True)
class GroundTruth:
    """Known per-sentence effects for a document; the simulator's truth and the
    normative segmentation for fixture documents (M2 must reproduce ``text`` of
    every entry exactly, in order)."""

    document_id: str
    text_sha256: str
    scale_note: str
    sentences: tuple[TrueSentenceEffect, ...]

    def __post_init__(self) -> None:
        for i, s in enumerate(self.sentences):
            if s.index != i:
                raise ValueError(
                    f"ground truth {self.document_id!r}: sentence indices must be 0..n-1 in order"
                )

    @property
    def n_sentences(self) -> int:
        return len(self.sentences)

    def effect_for(self, index: int) -> float:
        return self.sentences[index].effect

    def tag_for(self, index: int) -> str | None:
        return self.sentences[index].tag

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "text_sha256": self.text_sha256,
            "scale_note": self.scale_note,
            "n_sentences": self.n_sentences,
            "sentences": [s.to_dict() for s in self.sentences],
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "GroundTruth":
        gt = cls(
            document_id=str(d["document_id"]),
            text_sha256=str(d["text_sha256"]),
            scale_note=str(d["scale_note"]),
            sentences=tuple(TrueSentenceEffect.from_dict(x) for x in d["sentences"]),
        )
        declared = d.get("n_sentences")
        if declared is not None and int(declared) != gt.n_sentences:
            raise ValueError(
                f"ground truth {gt.document_id!r}: declares {declared} sentences but lists {gt.n_sentences}"
            )
        return gt

    @classmethod
    def from_json_file(cls, path: str | Path) -> "GroundTruth":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


# ---------------------------------------------------------------------------
# Backend protocols
# ---------------------------------------------------------------------------


@runtime_checkable
class LlmBackend(Protocol):
    """A thing that can perform one persona-read of one variant, and label
    objection clusters. Implementations: ``backends.OllamaBackend`` (real) and
    ``backends.SimulatedBackend`` (seeded generative simulator with ground truth;
    the whole test suite runs on it).

    Contract:
    * ``read`` is deterministic in ``seed`` for the simulator, and passes ``seed``
      through to the model for Ollama. The persona's ``system_prompt`` must be the
      FIRST message, byte-identical across all reads of that persona (prefix cache).
    * Returned scores must be integers clamped to each rubric item's scale.
    * ``label_objection_clusters`` is ONE call for ALL clusters: it receives one
      list of exemplar texts per cluster and returns one short label per cluster,
      in order. Labels are model-proposed and are marked as such downstream.
    """

    @property
    def name(self) -> str: ...

    def read(
        self,
        persona: Persona,
        variant: DocumentVariant,
        rubric: Rubric,
        key: ReadKey,
        seed: int,
    ) -> Read: ...

    def label_objection_clusters(
        self, exemplar_groups: Sequence[Sequence[str]], seed: int
    ) -> list[str]: ...


@runtime_checkable
class EmbeddingBackend(Protocol):
    """Maps texts to vectors for objection clustering. Implementations: a
    deterministic offline char-n-gram hashing TF-IDF vectorizer (default; NOT
    random projection -- similar texts must land near each other so clustering
    tests mean something) and an optional real embedding model.

    ``embed`` returns an (n_texts, dim) float64 array with L2-normalized rows
    (zero rows allowed for empty texts). Vectors are only comparable within one
    call (the offline vectorizer fits IDF on the batch)."""

    @property
    def name(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float64]: ...
