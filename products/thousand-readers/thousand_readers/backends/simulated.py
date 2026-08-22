"""The seeded generative simulator: a persona reading a variant, with ground truth.

WHY THIS OBJECT EXISTS
======================
Thousand Readers claims to *measure* which sentence costs a document, by
deletion and re-measurement, and to report that measurement with honest error
bars. A claim like that is worth nothing unless it can be falsified. This
module is the falsifier: a generative model of the read process in which every
quantity the pipeline tries to estimate is KNOWN in advance. Run the whole
pipeline on it and you can ask the only question that matters about a
measurement instrument -- does it recover the truth, and do its intervals cover
the truth as often as they promise?

Every statistical claim downstream (per-persona z-scoring neutralizes a harsh
reader, bootstrap CIs have ~95% coverage, BH-FDR keeps false positives near
alpha, split-half reliability tracks real signal) is tested against this
simulator. It is not a mock. A mock returns canned data; this returns draws
from a specified probability model whose parameters the tests hold.

THE MODEL (normative; SPEC.md M3)
=================================
Ground truth is a per-sentence effect ``beta_i`` in AUTHORING sign: the
sentence's contribution to the composite rubric score (1-7) while PRESENT.
Positive = the sentence helps. Deleting sentence i therefore removes ``beta_i``
from the latent score, which is why a hurting sentence (negative beta) produces
a POSITIVE measured "score change when removed".

Persona parameters, derived from the M1 axis level names plus a
persona-seeded idiosyncrasy (rng = ``default_rng(stable_seed("sim-persona",
persona.seed))``, two draws in this order)::

    b_p (bias)        = skepticism{trusting +0.50, neutral 0.00, skeptical -0.60}
                      + seniority{junior +0.10, mid 0.00, senior -0.20}
                      + Normal(0, 0.15)                       [rng draw 1]

    sd_p (noise)      = time_pressure{rushed 0.85, steady 0.55, unhurried 0.35}

    s_p (sensitivity) = domain_familiarity{novice 0.7, familiar 1.0, expert 1.3}
                      * exp(Normal(0, 0.05))                  [rng draw 2]

    t_{p,k} (tilts)   = role-dependent per-item offsets in [-0.15, +0.15],
                        forced ZERO-SUM across the rubric's items so the
                        composite is untouched and the latent model stays exact.
                        gatekeeper favors clarity and intent_to_act;
                        domain_expert favors credibility; generalist favors
                        interest; decision_maker is flat.

One read of variant v, whose present-sentence set is P(v) (all sentences except
the ablated one), with the read seed supplied by the scheduler::

    rng   = default_rng(seed)
    L     = base_score + b_p + s_p * sum_{i in P(v)} beta_i + Normal(0, sd_p)
    x_k   = clamp(round(L + t_{p,k} + Normal(0, item_noise_sd)), 1, 7)   per item k
    composite = mean_k x_k  ~=  L, up to item noise, rounding and rare clamping.

Consequences the test suite leans on:

* E[composite | ablate i] - E[composite | baseline] = -s_p * beta_i. Deleting a
  sentence with true effect beta shifts the score by -beta in expectation,
  scaled by the persona's sensitivity.
* Dividing by that persona's own baseline sd removes b_p entirely: a
  constitutionally harsh persona (b_p = -0.8) and a generous one (b_p = +0.6)
  produce the SAME z-delta in expectation. That is the property the
  z-scoring test asserts, and it is only assertable because b_p is known.
* sd_p varies by a factor of 2.4 across the time_pressure axis, so the panel
  really does contain noisy and quiet readers, and pooling them naively (which
  the pipeline must not do) would be visibly wrong.

KNOWN LIMITATION: THE SCALE FLOOR
=================================
``base_score`` is 4.2 and the shipped fixtures have total effects of -1.17 to
-1.65, so a sensitive reader (s_p = 1.3) sits near 2.0 on the 1-7 scale before
noise, and a sensitive AND harsh one near 1.3. Measured on the cover letter with
a 32-persona panel, 17% of simulated item scores land on a scale end (almost all
of them the floor of 1); on the other two fixtures it is 7-9%. Clamping is a
non-linearity, so for those few personas the latent identity
``E[composite | ablate i] - E[composite | baseline] = -s_p * beta_i`` is
attenuated -- by ~25% for the most extreme reader in the panel, and negligibly
for the rest.

This does NOT invalidate the instrument, and the tests check that it does not:
``expected_panel_z_delta`` runs the FULL item pipeline (rounding and clamping
included), so truth and estimate are attenuated identically, and
``test_expected_panel_z_delta_is_recovered_from_actual_reads`` measures the
agreement directly (r > 0.98 over a whole fixture). It does mean the simulated
panel rates these documents harshly in absolute terms -- a mean composite near
2.5, not near 4 -- which is worth knowing before reading a simulated report's
raw scores as if they were calibrated. Tests that need the exact closed form
should assert their headroom, as ``test_simulated_mean_tracks_ground_truth``
does, or lower the total effect magnitude of their ground truth.

RNG DISCIPLINE (breaking changes live here)
===========================================
``read`` consumes its rng in a FIXED order, always the same number of draws,
whatever branch the objection takes:

    1. latent noise      -- one scalar   ``rng.normal(0, sd_p)``
    2. item noise        -- one vector   ``rng.normal(0, item_noise_sd, K)`` in
                            rubric item order
    3. objection target  -- one uniform  ``rng.random()``  (selects which
                            present flaw this reader latches onto)
    4. objection phrasing-- one integer  ``rng.integers(3)``

Changing that order, or the number of draws, changes every pinned test in the
suite. It is a breaking change; treat it as one.

OBJECTIONS (and one documented deviation from SPEC.md)
======================================================
``expected_objection_tag(variant)`` is exactly as specified: the tag of the
WORST present sentence with effect <= -0.3 and a non-None tag, else None.

The rendered free text, however, is drawn from a severity-weighted softmax over
ALL present tagged sentences (temperature ``objection_temperature``, default
0.25), not deterministically from the worst one. SPEC.md M3 reads as though the
worst tag is always rendered; that version was tried and rejected, because it
makes the simulator emit at most two distinct objection families per run (the
worst present flaw, plus the runner-up only in the single variant where the
worst one is deleted). M6's clustering module would then be tested against a
degenerate one-cluster corpus, and the build brief requires the opposite:
"plausible free-text objections drawn from a seeded pool correlated with the
sentences present, so the objection clustering module has real signal to find."

With effects -0.9 / -0.8 / -0.7 present, the softmax weights are 0.47 / 0.32 /
0.21: the worst flaw is still the modal complaint and severity still orders the
frequencies, but every planted flaw gets voiced by some reader, which is both a
better model of a real panel and a corpus with structure to recover. Set
``objection_temperature=0.0`` for the strict deterministic-worst behaviour.
Both the per-read tag (``objection_tag_for_read``) and the reverse map from
rendered text to tag (``tag_of_objection``) are public, so downstream tests can
label reads either way.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
import numpy.typing as npt

from thousand_readers.backends.base import BackendError
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    OBJECTION_TAGS,
    Document,
    DocumentVariant,
    GroundTruth,
    Persona,
    Read,
    ReadKey,
    Rubric,
    TrueSentenceEffect,
    stable_seed,
)

__all__ = [
    "SimPersonaParams",
    "SimulatedBackend",
    "synthetic_ground_truth",
    "OBJECTION_TEMPLATES",
    "GENERIC_OBJECTIONS",
]

# --------------------------------------------------------------------------
# Axis level -> parameter tables (NORMATIVE, SPEC.md M3)
# --------------------------------------------------------------------------

_SKEPTICISM_BIAS: dict[str, float] = {"trusting": 0.50, "neutral": 0.00, "skeptical": -0.60}
_SENIORITY_BIAS: dict[str, float] = {"junior": 0.10, "mid": 0.00, "senior": -0.20}
_TIME_PRESSURE_NOISE: dict[str, float] = {"rushed": 0.85, "steady": 0.55, "unhurried": 0.35}
_FAMILIARITY_SENSITIVITY: dict[str, float] = {"novice": 0.7, "familiar": 1.0, "expert": 1.3}

#: Per-item tilt by role, keyed by the DEFAULT_RUBRIC item keys. Each row sums
#: to zero over those four items; ``_role_tilts`` re-centers for any other
#: rubric so the composite is provably untouched by role.
_ROLE_TILTS: dict[str, dict[str, float]] = {
    "gatekeeper": {"clarity": 0.15, "credibility": -0.15, "interest": -0.15, "intent_to_act": 0.15},
    "decision_maker": {"clarity": 0.0, "credibility": 0.0, "interest": 0.0, "intent_to_act": 0.0},
    "domain_expert": {"clarity": -0.05, "credibility": 0.15, "interest": -0.05, "intent_to_act": -0.05},
    "generalist": {"clarity": -0.05, "credibility": -0.05, "interest": 0.15, "intent_to_act": -0.05},
}

#: Level used when a persona simply does not carry that axis (hand-built
#: personas in other modules' tests). A missing axis is neutral, never an
#: exception; an axis that IS present with an unrecognized level is an error.
_AXIS_DEFAULTS: dict[str, str] = {
    "skepticism": "neutral",
    "seniority": "mid",
    "time_pressure": "steady",
    "domain_familiarity": "familiar",
    "role": "decision_maker",
}

#: A sentence must be at least this bad (in authoring sign) to draw an
#: objection at all. Mild negatives are noise, not complaints.
OBJECTION_EFFECT_THRESHOLD: float = -0.3

# --------------------------------------------------------------------------
# Objection template table
# --------------------------------------------------------------------------
# Three phrasings per canonical tag. Within a tag, all three share distinctive
# content words ("salary"/"demands"/"upfront"), which is what gives the
# character-n-gram embedder a real signal to cluster on; across tags the
# vocabularies are disjoint, so a clustering that finds the tag structure has
# found something real rather than an artifact of uniform phrasing.

OBJECTION_TEMPLATES: dict[str, tuple[str, str, str]] = {
    "salary_demand": (
        "The salary and vacation demands stated upfront put me off completely.",
        "Leading with salary demands and vacation terms upfront reads as entitled.",
        "I stopped at the salary demands; naming vacation terms upfront is premature.",
    ),
    "desperation": (
        "The desperate tone about escaping a dead end role undercut everything else.",
        "Sounding desperate to escape a dead end job made me doubt the motivation.",
        "I read desperation there: a dead end role and an urge to escape, not to join us.",
    ),
    "arrogance": (
        "Claiming to be operating above the current engineers is arrogant.",
        "The arrogant comparison, ranking themselves above the current engineers, landed badly.",
        "That arrogant line about operating above the current engineers was condescending.",
    ),
    "overclaim": (
        "Promising to definitively cure the condition is a wildly overstated claim.",
        "The definitive cure claim is overstated and the evidence cannot carry it.",
        "Nobody can definitively cure that condition; the claim is overstated.",
    ),
    "jargon": (
        "The jargon made my eyes glaze over before I reached the point.",
        "Impenetrable jargon in the middle of it made my eyes glaze and lost me.",
        "That sentence is pure jargon; my eyes glazed over and I skipped ahead.",
    ),
    "vague_filler": (
        "The vague filler sentence says nothing a reader could act on.",
        "Pure vague filler: it says nothing specific about the work.",
        "A vague filler line that says nothing anyone could act on.",
    ),
    "generic_flattery": (
        "The opening flattery is generic and reads as a copy-pasted compliment.",
        "Generic flattery about my post is a copy-pasted compliment, not a reason to reply.",
        "That flattery opener is generic; the same compliment could go to anyone.",
    ),
    "buzzword": (
        "The buzzword pile-up about AI-powered synergy told me nothing concrete.",
        "AI-powered, best-in-class, synergy: buzzwords stacked with no substance.",
        "I switched off at the buzzwords; synergy and best-in-class mean nothing.",
    ),
    "pushy_cta": (
        "Asking me to book a call tomorrow is pushy for a first contact.",
        "The pushy ask to book a call tomorrow is presumptuous.",
        "Being pushed onto a call tomorrow, before any interest, is presumptuous.",
    ),
}

#: Rendered when no present sentence clears OBJECTION_EFFECT_THRESHOLD. Mild
#: and deliberately low-content: a panel with nothing to complain about should
#: not manufacture a villain, and these three must not cluster with real
#: complaints.
GENERIC_OBJECTIONS: tuple[str, str, str] = (
    "Nothing in particular stood out as something to object to.",
    "Nothing much bothered me here; I had no particular objection to any line.",
    "I had nothing to object to in particular; it read as ordinary throughout.",
)


def _unknown_tag_templates(tag: str) -> tuple[str, str, str]:
    """Fallback family for a ground truth that invents a tag we have no copy for."""
    return (
        f"My main objection is the {tag} problem running through this.",
        f"What put me off was the {tag} issue in that passage.",
        f"The {tag} problem in that sentence is what I would push back on.",
    )


@dataclass(frozen=True)
class SimPersonaParams:
    """The latent parameters of one simulated reader.

    ``bias`` is added to the latent score in raw rubric points, ``noise_sd`` is
    the per-read latent noise sd, and ``sensitivity`` multiplies every sentence
    effect. Tests read these to compute what the pipeline SHOULD find.
    """

    bias: float
    noise_sd: float
    sensitivity: float

    def __post_init__(self) -> None:
        if self.noise_sd < 0.0:
            raise ValueError(f"noise_sd must be >= 0, got {self.noise_sd}")
        if self.sensitivity < 0.0:
            raise ValueError(f"sensitivity must be >= 0, got {self.sensitivity}")


def _level(persona: Persona, axis: str, table: Mapping[str, float]) -> str:
    """Level name for ``axis``, defaulting when the persona lacks that axis."""
    try:
        name = persona.level(axis)
    except KeyError:
        return _AXIS_DEFAULTS[axis]
    if name not in table:
        raise ValueError(
            f"persona {persona.id!r}: axis {axis!r} has level {name!r}, which the simulator "
            f"has no parameter for (known: {sorted(table)})"
        )
    return name


class SimulatedBackend:
    """Seeded generative simulator of a persona reading a variant.

    Implements ``types.LlmBackend``. Deterministic: ``read`` with equal
    arguments returns a byte-identical ``Read`` across processes, because every
    draw comes from ``numpy.random.default_rng`` seeded with the supplied read
    seed (never ``random.*``, never the process-salted builtin ``hash``).

    Args:
        ground_truth: the known per-sentence effects (authoring sign).
        base_score: the latent mid-scale anchor, 4.2 by default so that a
            document with a moderately negative total effect still sits well
            inside the 1-7 range and clamping stays rare.
        item_noise_sd: sd of the per-item noise added on top of the latent
            score before rounding.
        objection_temperature: softmax temperature over flaw severity when
            choosing which present flaw a read complains about. 0.0 restores
            the strict "always the worst present flaw" behaviour. See the
            module docstring for why the default is not 0.
        persona_overrides: additive test hook -- map persona id to explicit
            ``SimPersonaParams``, bypassing the axis tables. Lets a test build
            a deliberately harsh or deliberately quiet reader without having
            to reverse-engineer an axis assignment that produces one.
    """

    def __init__(
        self,
        ground_truth: GroundTruth,
        base_score: float = 4.2,
        item_noise_sd: float = 0.25,
        *,
        objection_temperature: float = 0.25,
        persona_overrides: Mapping[str, SimPersonaParams] | None = None,
    ) -> None:
        if item_noise_sd < 0.0:
            raise ValueError(f"item_noise_sd must be >= 0, got {item_noise_sd}")
        if objection_temperature < 0.0:
            raise ValueError(f"objection_temperature must be >= 0, got {objection_temperature}")
        self.ground_truth = ground_truth
        self.base_score = float(base_score)
        self.item_noise_sd = float(item_noise_sd)
        self.objection_temperature = float(objection_temperature)
        self.persona_overrides: dict[str, SimPersonaParams] = dict(persona_overrides or {})

        self._effects: npt.NDArray[np.float64] = np.array(
            [s.effect for s in ground_truth.sentences], dtype=np.float64
        )
        self._total_effect: float = float(self._effects.sum())

        # Present-flaw candidates: (index, effect, tag), most severe first,
        # ties broken by document order so the choice is deterministic.
        candidates = [
            (s.index, float(s.effect), str(s.tag))
            for s in ground_truth.sentences
            if s.tag is not None and s.effect <= OBJECTION_EFFECT_THRESHOLD
        ]
        self._flaws: tuple[tuple[int, float, str], ...] = tuple(
            sorted(candidates, key=lambda t: (t[1], t[0]))
        )

        # Reverse map rendered text -> canonical tag, covering the canonical
        # families plus any tag this ground truth invents.
        self._text_to_tag: dict[str, str] = {}
        for tag in sorted(OBJECTION_TAGS):
            for phrasing in OBJECTION_TEMPLATES[tag]:
                self._text_to_tag[phrasing] = tag
        for _, _, tag in self._flaws:
            for phrasing in self._templates_for(tag):
                self._text_to_tag[phrasing] = tag

        self._params_cache: dict[tuple[str, int, tuple[tuple[str, str], ...]], SimPersonaParams] = {}
        self._tilt_cache: dict[tuple[str, tuple[str, ...]], npt.NDArray[np.float64]] = {}
        self._panel_z_cache: dict[tuple[Any, ...], float] = {}
        self._mc_draw_cache: dict[tuple[int, int, int, int], tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]] = {}
        self._mc_baseline_cache: dict[tuple[Any, ...], tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]] = {}

    # -- identity ---------------------------------------------------------

    @property
    def name(self) -> str:
        return "simulated"

    # -- persona parameters ----------------------------------------------

    def persona_params(self, persona: Persona) -> SimPersonaParams:
        """The latent parameters this simulator uses for ``persona``."""
        override = self.persona_overrides.get(persona.id)
        if override is not None:
            return override

        cache_key = (persona.id, persona.seed, persona.assignment)
        cached = self._params_cache.get(cache_key)
        if cached is not None:
            return cached

        skepticism = _level(persona, "skepticism", _SKEPTICISM_BIAS)
        seniority = _level(persona, "seniority", _SENIORITY_BIAS)
        time_pressure = _level(persona, "time_pressure", _TIME_PRESSURE_NOISE)
        familiarity = _level(persona, "domain_familiarity", _FAMILIARITY_SENSITIVITY)

        rng = np.random.default_rng(stable_seed("sim-persona", persona.seed))
        idiosyncratic_bias = float(rng.normal(0.0, 0.15))  # draw 1
        log_sensitivity = float(rng.normal(0.0, 0.05))  # draw 2

        params = SimPersonaParams(
            bias=_SKEPTICISM_BIAS[skepticism] + _SENIORITY_BIAS[seniority] + idiosyncratic_bias,
            noise_sd=_TIME_PRESSURE_NOISE[time_pressure],
            sensitivity=_FAMILIARITY_SENSITIVITY[familiarity] * math.exp(log_sensitivity),
        )
        self._params_cache[cache_key] = params
        return params

    def _role_tilts(self, persona: Persona, rubric: Rubric) -> npt.NDArray[np.float64]:
        """Zero-sum per-item offsets for this persona's role, in rubric order.

        Re-centering (subtracting the mean) is what makes the tilts provably
        composite-neutral for ANY rubric, including one whose item keys the
        role table has never heard of. Without that, role would leak into the
        composite and the closed-form ``expected_read_mean`` would be a lie.
        """
        role = _level(persona, "role", {k: 0.0 for k in _ROLE_TILTS})
        key = (role, rubric.item_keys)
        cached = self._tilt_cache.get(key)
        if cached is not None:
            return cached
        table = _ROLE_TILTS[role]
        raw = np.array([table.get(item.key, 0.0) for item in rubric.items], dtype=np.float64)
        tilts = raw - raw.mean()
        tilts.setflags(write=False)
        self._tilt_cache[key] = tilts
        return tilts

    # -- ground truth accessors ------------------------------------------

    def _present_effect_sum(self, ablated_index: int | None) -> float:
        if ablated_index is None:
            return self._total_effect
        if ablated_index >= self._effects.size:
            raise BackendError(
                f"variant ablates sentence {ablated_index} but the ground truth for "
                f"{self.ground_truth.document_id!r} has only {self._effects.size} sentences; "
                "the ground-truth file and the document are out of sync"
            )
        return self._total_effect - float(self._effects[ablated_index])

    def _templates_for(self, tag: str) -> tuple[str, str, str]:
        templates = OBJECTION_TEMPLATES.get(tag)
        if templates is None:
            return _unknown_tag_templates(tag)
        return templates

    def expected_read_mean(self, persona: Persona, variant: DocumentVariant) -> float:
        """Closed-form E[composite] for this persona and variant (no noise).

        Exact up to item rounding and clamping: the role tilts are zero-sum and
        both noise terms are zero-mean, so the expected composite is the latent
        score itself.
        """
        params = self.persona_params(persona)
        return self.base_score + params.bias + params.sensitivity * self._present_effect_sum(
            variant.ablated_index
        )

    def expected_objection_tag(self, variant: DocumentVariant) -> str | None:
        """The tag of the worst present flaw, or None if the variant has none.

        "Worst" = most negative ground-truth effect among present sentences
        with effect <= -0.3 and a tag; ties break to the earlier sentence.
        This is the modal complaint about the variant, and (see the module
        docstring) not necessarily the complaint any individual read voices.
        """
        ablated = variant.ablated_index
        if ablated is not None and ablated >= self._effects.size:
            raise BackendError(
                f"variant ablates sentence {ablated} but the ground truth for "
                f"{self.ground_truth.document_id!r} has only {self._effects.size} sentences"
            )
        for index, _effect, tag in self._flaws:
            if index != ablated:
                return tag
        return None

    def _present_flaws(self, ablated_index: int | None) -> tuple[tuple[int, float, str], ...]:
        return tuple(f for f in self._flaws if f[0] != ablated_index)

    def _choose_flaw(
        self, flaws: Sequence[tuple[int, float, str]], u: float
    ) -> tuple[int, float, str] | None:
        """Severity-weighted softmax pick, given one uniform draw ``u``.

        Weights are ``exp(severity / temperature)`` with severity = -effect, so
        the worst present flaw is the modal complaint and the ordering of
        complaint frequencies matches the ordering of true harm. Temperature 0
        degenerates to "always the worst", which is the strict SPEC reading.
        """
        if not flaws:
            return None
        if self.objection_temperature <= 0.0:
            return flaws[0]
        severities = np.array([-effect for _i, effect, _t in flaws], dtype=np.float64)
        scaled = (severities - severities.max()) / self.objection_temperature
        weights = np.exp(scaled)
        cumulative = np.cumsum(weights / weights.sum())
        pick = int(np.searchsorted(cumulative, u, side="right"))
        return flaws[min(pick, len(flaws) - 1)]

    def objection_tag_for_read(self, variant: DocumentVariant, seed: int) -> str | None:
        """The tag actually voiced by the read ``(variant, seed)``.

        Additive to SPEC.md: downstream tests (M6) need the per-read label, not
        just the variant's modal label, to measure cluster purity honestly.
        """
        rng = np.random.default_rng(seed)
        self._advance_past_score_draws(rng)
        flaw = self._choose_flaw(self._present_flaws(variant.ablated_index), float(rng.random()))
        return None if flaw is None else flaw[2]

    def tag_of_objection(self, text: str) -> str | None:
        """Reverse map a rendered objection back to its canonical tag.

        Returns None for the generic "nothing stood out" phrasings and for any
        text this simulator did not write.
        """
        return self._text_to_tag.get(text)

    def _advance_past_score_draws(self, rng: np.random.Generator) -> None:
        """Consume the latent+item noise draws so the objection draws line up.

        Only used by ``objection_tag_for_read``, which must reproduce ``read``'s
        rng position without being handed a rubric or a persona. ``normal``
        applies loc/scale AFTER drawing a standard normal, so the stream
        advances identically whatever the noise sds are; only the item COUNT
        matters, and this helper assumes ``DEFAULT_RUBRIC``'s count -- the
        rubric the product ships and the only one any run uses.
        """
        rng.normal(0.0, 1.0)
        rng.normal(0.0, 1.0, size=len(DEFAULT_RUBRIC.items))

    # -- the read ---------------------------------------------------------

    def read(
        self,
        persona: Persona,
        variant: DocumentVariant,
        rubric: Rubric,
        key: ReadKey,
        seed: int,
    ) -> Read:
        """One simulated read. Deterministic in ``seed``; see the RNG discipline
        section of the module docstring for the draw order."""
        params = self.persona_params(persona)
        tilts = self._role_tilts(persona, rubric)
        present_sum = self._present_effect_sum(variant.ablated_index)

        rng = np.random.default_rng(seed)
        latent = (
            self.base_score
            + params.bias
            + params.sensitivity * present_sum
            + float(rng.normal(0.0, params.noise_sd))  # draw 1
        )
        item_noise = rng.normal(0.0, self.item_noise_sd, size=len(rubric.items))  # draw 2
        scores = {
            item.key: item.clamp(latent + float(tilts[i]) + float(item_noise[i]))
            for i, item in enumerate(rubric.items)
        }

        u = float(rng.random())  # draw 3 -- always consumed, whatever the branch
        phrasing_index = int(rng.integers(3))  # draw 4
        flaw = self._choose_flaw(self._present_flaws(variant.ablated_index), u)
        if flaw is None:
            objection = GENERIC_OBJECTIONS[phrasing_index]
        else:
            objection = self._templates_for(flaw[2])[phrasing_index]

        return Read(
            key=key,
            scores=scores,
            objection=objection,
            seed=seed,
            model=self.name,
            latency_s=0.0,
        )

    # -- cluster labeling --------------------------------------------------

    def label_objection_clusters(
        self, exemplar_groups: Sequence[Sequence[str]], seed: int
    ) -> list[str]:
        """One call for all clusters, as the protocol requires.

        The simulator "labels" by reverse-matching each exemplar against its own
        template table and returning the most common canonical tag in the group
        (ties break alphabetically), or "misc objections" when nothing matches.
        Deterministic; ``seed`` is accepted for protocol conformance and is not
        needed, because a deterministic labeler is strictly more useful as a
        test instrument than a seeded-random one.
        """
        labels: list[str] = []
        for group in exemplar_groups:
            counts: dict[str, int] = {}
            for text in group:
                tag = self._text_to_tag.get(text)
                if tag is not None:
                    counts[tag] = counts.get(tag, 0) + 1
            if not counts:
                labels.append("misc objections")
                continue
            best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            labels.append(best)
        return labels

    # -- truth for the recovery and coverage tests -------------------------

    def _mc_draws(
        self, n_personas: int, n_items: int, n_mc: int, mc_seed: int
    ) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
        """Standard-normal draws for the MC, cached in a single slot.

        Keyed by shape and seed only: the draws are a pure function of
        ``default_rng(stable_seed("sim-truth", mc_seed))`` consumed in a fixed
        order, so they do not depend on which sentence is being evaluated. That
        is what makes caching safe AND gives common random numbers across the
        baseline and ablated conditions, which cuts the MC error on their
        difference by an order of magnitude.
        """
        key = (n_personas, n_items, n_mc, mc_seed)
        cached = self._mc_draw_cache.get(key)
        if cached is not None:
            return cached
        rng = np.random.default_rng(stable_seed("sim-truth", mc_seed))
        z_latent = rng.standard_normal((n_personas, n_mc))
        z_item = rng.standard_normal((n_personas, n_mc, n_items))
        self._mc_draw_cache = {key: (z_latent, z_item)}  # single slot: bounded memory
        return z_latent, z_item

    def _mc_composites(
        self,
        mu: npt.NDArray[np.float64],
        noise_sd: npt.NDArray[np.float64],
        tilts: npt.NDArray[np.float64],
        z_latent: npt.NDArray[np.float64],
        z_item: npt.NDArray[np.float64],
        lo: npt.NDArray[np.float64],
        hi: npt.NDArray[np.float64],
    ) -> npt.NDArray[np.float64]:
        """(P, n_mc) composites through the full item pipeline, in persona chunks."""
        n_personas, n_mc = z_latent.shape
        n_items = z_item.shape[2]
        out = np.empty((n_personas, n_mc), dtype=np.float64)
        # Bound peak memory: one chunk of (rows, n_mc, n_items) doubles at a time.
        rows = max(1, int(4_000_000 // max(1, n_mc * n_items)))
        for start in range(0, n_personas, rows):
            stop = min(start + rows, n_personas)
            latent = mu[start:stop, None] + noise_sd[start:stop, None] * z_latent[start:stop]
            items = latent[:, :, None] + tilts[start:stop, None, :] + self.item_noise_sd * z_item[start:stop]
            np.round(items, out=items)
            np.clip(items, lo, hi, out=items)
            out[start:stop] = items.mean(axis=2)
        return out

    def expected_panel_z_delta(
        self,
        personas: Sequence[Persona],
        sentence_index: int,
        n_mc: int = 4000,
        mc_seed: int = 99,
    ) -> float:
        """TRUTH for the recovery and coverage tests.

        The mean over personas of

            (E[composite | ablate i] - E[composite | baseline]) / SD[composite | baseline]

        estimated by vectorized Monte Carlo through the FULL item pipeline --
        per-item noise, rounding to integers, clamping to the scale. It is a
        Monte Carlo rather than a closed form precisely because of those three
        steps: rounding and clamping are not linear, so the latent-space answer
        (-s_p * beta_i / sd_p) is only an approximation, and the pipeline is
        being asked to recover the real thing, not the approximation.

        Uses ``types.DEFAULT_RUBRIC`` for the item structure (scales and count),
        which is the rubric the product ships and the one every run uses.
        Cached per (panel, sentence, n_mc, mc_seed).
        """
        if sentence_index < 0 or sentence_index >= self._effects.size:
            raise ValueError(
                f"sentence_index {sentence_index} outside ground truth of size {self._effects.size}"
            )
        if n_mc < 100:
            raise ValueError(f"n_mc must be >= 100 for a usable estimate, got {n_mc}")
        if not personas:
            raise ValueError("expected_panel_z_delta needs at least one persona")

        panel_key = tuple((p.id, p.seed) for p in personas)
        cache_key = (panel_key, sentence_index, n_mc, mc_seed)
        cached = self._panel_z_cache.get(cache_key)
        if cached is not None:
            return cached

        rubric = DEFAULT_RUBRIC
        n_items = len(rubric.items)
        n_personas = len(personas)
        lo = np.array([item.scale_min for item in rubric.items], dtype=np.float64)
        hi = np.array([item.scale_max for item in rubric.items], dtype=np.float64)

        params = [self.persona_params(p) for p in personas]
        bias = np.array([q.bias for q in params], dtype=np.float64)
        noise_sd = np.array([q.noise_sd for q in params], dtype=np.float64)
        sensitivity = np.array([q.sensitivity for q in params], dtype=np.float64)
        tilts = np.stack([self._role_tilts(p, rubric) for p in personas])

        z_latent, z_item = self._mc_draws(n_personas, n_items, n_mc, mc_seed)

        baseline_key = (panel_key, n_mc, mc_seed)
        baseline_stats = self._mc_baseline_cache.get(baseline_key)
        if baseline_stats is None:
            mu_base = self.base_score + bias + sensitivity * self._total_effect
            comp_base = self._mc_composites(mu_base, noise_sd, tilts, z_latent, z_item, lo, hi)
            baseline_stats = (comp_base.mean(axis=1), comp_base.std(axis=1, ddof=1))
            self._mc_baseline_cache = {baseline_key: baseline_stats}  # single slot
        base_mean, base_sd = baseline_stats

        if np.any(base_sd <= 0.0):
            raise ValueError(
                "simulated baseline sd is zero for at least one persona; a zero-variance "
                "reader has no z-scale and the truth is undefined"
            )

        present_sum = self._total_effect - float(self._effects[sentence_index])
        mu_abl = self.base_score + bias + sensitivity * present_sum
        comp_abl = self._mc_composites(mu_abl, noise_sd, tilts, z_latent, z_item, lo, hi)

        per_persona = (comp_abl.mean(axis=1) - base_mean) / base_sd
        value = float(per_persona.mean())
        self._panel_z_cache[cache_key] = value
        return value


def synthetic_ground_truth(document: Document, seed: int) -> GroundTruth:
    """Ground truth for a user document that has no effects file.

    Every sentence gets a small effect drawn from Normal(0, 0.06) clipped to
    [-0.15, 0.15], and no tag. The point is NOT to guess what is wrong with the
    user's document -- the simulator cannot know that, and pretending otherwise
    would be exactly the overclaim this product refuses to make. The point is
    that ``--backend simulated`` on an arbitrary document still produces a
    complete, well-formed, honest run whose planted effects are all inside the
    near-zero band, so a correctly working pipeline flags almost nothing.
    """
    sentences = tuple(
        TrueSentenceEffect(
            index=s.index,
            text=s.text,
            effect=float(
                np.clip(
                    np.random.default_rng(
                        stable_seed("synthetic-gt", seed, document.text_sha256, s.index)
                    ).normal(0.0, 0.06),
                    -0.15,
                    0.15,
                )
            ),
            tag=None,
            note="synthetic near-zero effect: no ground truth exists for this document",
        )
        for s in document.sentences
    )
    return GroundTruth(
        document_id=document.id,
        text_sha256=document.text_sha256,
        scale_note=(
            "SYNTHETIC ground truth: effects are drawn from Normal(0, 0.06) clipped to "
            "[-0.15, 0.15], not measured or inferred from the document. Authoring sign "
            "(positive = the sentence helps while present). Use it to exercise the "
            "pipeline, never as a claim about this document."
        ),
        sentences=sentences,
    )
