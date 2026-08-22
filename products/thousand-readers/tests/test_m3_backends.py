"""M3 backends: the simulator (the test instrument), Ollama, and the offline embedder.

The load-bearing tests here are the ones that treat ``SimulatedBackend`` as a
measurement instrument rather than a fixture generator: that its reads really do
shift by ``-effect`` when a sentence is deleted, that its own truth estimator
agrees with its own draws, and that z-scoring against a persona's own baseline
removes even a violently biased reader. Every statistical claim the product
makes downstream is tested against this object, so a bug in it is a silent bug
in everything.
"""
from __future__ import annotations

import json
from typing import Any, Sequence

import numpy as np
import pytest

from conftest import FIXTURE_IDS, fixture_effects_path
from thousand_readers.backends import (
    GENERIC_OBJECTIONS,
    OBJECTION_TEMPLATES,
    BackendError,
    HashingEmbedder,
    OllamaBackend,
    OllamaEmbedder,
    SimPersonaParams,
    SimulatedBackend,
    build_rubric_instructions,
    rubric_json_schema,
    synthetic_ground_truth,
)
from thousand_readers.backends.ollama import OBJECTION_KEY
from thousand_readers.personas import persona_id, persona_seed, render_system_prompt, sample_personas
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    OBJECTION_TAGS,
    Document,
    DocumentVariant,
    EmbeddingBackend,
    GroundTruth,
    LlmBackend,
    Persona,
    ReadKey,
    Rubric,
    RubricItem,
    Sentence,
    TrueSentenceEffect,
    read_seed,
)

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def make_persona(
    *,
    role: str = "decision_maker",
    seniority: str = "mid",
    skepticism: str = "neutral",
    time_pressure: str = "unhurried",
    domain_familiarity: str = "familiar",
    panel_seed: int = 4242,
    position: int = 0,
) -> Persona:
    """One persona built directly from axis levels.

    Built rather than sampled so a test can pin the persona's latent parameters
    (a quiet, unbiased, averagely sensitive reader) without depending on what
    M1's stratified sampler happens to draw.
    """
    assignment = {
        "role": role,
        "seniority": seniority,
        "skepticism": skepticism,
        "time_pressure": time_pressure,
        "domain_familiarity": domain_familiarity,
    }
    return Persona(
        id=persona_id(position, assignment),
        assignment=tuple(sorted(assignment.items())),
        system_prompt=render_system_prompt(assignment),
        seed=persona_seed(panel_seed, assignment),
    )


def load_gt(doc_id: str) -> GroundTruth:
    return GroundTruth.from_json_file(fixture_effects_path(doc_id))


def variant(doc_id: str, index: int | None) -> DocumentVariant:
    """A variant carrying placeholder text.

    The simulator scores from the ground truth and the ablated INDEX, never from
    the characters, so the text only has to be non-empty here. M2 builds the
    real thing; conflating the two would make this file a test of M2.
    """
    label = "baseline" if index is None else f"ablate {index}"
    return DocumentVariant(document_id=doc_id, ablated_index=index, text=f"[{doc_id} {label}]")


def composites(
    backend: SimulatedBackend,
    persona: Persona,
    var: DocumentVariant,
    n: int,
    rubric: Rubric = DEFAULT_RUBRIC,
) -> np.ndarray:
    """n reads of one (persona, variant) cell, using the normative read seeds."""
    vid = var.variant_id
    out = np.empty(n, dtype=np.float64)
    for r in range(n):
        key = ReadKey(persona.id, vid, r)
        read = backend.read(persona, var, rubric, key, read_seed(persona.seed, vid, r))
        out[r] = rubric.composite(read.scores)
    return out


def flat_ground_truth(document_id: str, effects: Sequence[float], tag: str | None = None) -> GroundTruth:
    """Hand-built ground truth: effects in authoring sign, one optional tag on
    the worst sentence."""
    worst = int(np.argmin(effects)) if effects else -1
    return GroundTruth(
        document_id=document_id,
        text_sha256="0" * 64,
        scale_note="hand-built for a test; authoring sign (positive = helps while present)",
        sentences=tuple(
            TrueSentenceEffect(
                index=i,
                text=f"sentence {i}",
                effect=float(e),
                tag=tag if (tag is not None and i == worst) else None,
                note="",
            )
            for i, e in enumerate(effects)
        ),
    )


class FakeTransport:
    """Captures payloads and replays scripted replies. No network, ever."""

    def __init__(self, replies: Sequence[Any]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((url, json.loads(json.dumps(payload))))
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return reply


def chat_reply(content: str) -> dict[str, Any]:
    return {"model": "test", "message": {"role": "assistant", "content": content}, "done": True}


def rubric_reply(objection: str = "One objection.", **scores: Any) -> dict[str, Any]:
    body = {k: scores.get(k, 4) for k in DEFAULT_RUBRIC.item_keys}
    body[OBJECTION_KEY] = objection
    return chat_reply(json.dumps(body))


# ---------------------------------------------------------------------------
# SPEC M3 test 1
# ---------------------------------------------------------------------------


def test_simulated_read_deterministic() -> None:
    backend = SimulatedBackend(load_gt("cover_letter"))
    persona = make_persona()
    var = variant("cover_letter", None)
    key = ReadKey(persona.id, "baseline", 0)

    first = backend.read(persona, var, DEFAULT_RUBRIC, key, 20260822)
    second = backend.read(persona, var, DEFAULT_RUBRIC, key, 20260822)
    assert first.to_dict() == second.to_dict()

    # A fresh backend instance must agree too: no state may leak into a read.
    third = SimulatedBackend(load_gt("cover_letter")).read(persona, var, DEFAULT_RUBRIC, key, 20260822)
    assert third.to_dict() == first.to_dict()

    # Pinned values. These fail loudly if the rng draw ORDER in read() changes,
    # which is the documented breaking change for every seeded test downstream.
    assert first.scores == {"clarity": 3, "credibility": 3, "interest": 3, "intent_to_act": 3}
    assert first.objection == "The salary and vacation demands stated upfront put me off completely."
    assert first.model == "simulated"
    assert first.seed == 20260822

    # Different seeds must actually move the draw.
    draws = {
        (
            tuple(backend.read(persona, var, DEFAULT_RUBRIC, key, 1000 + i).scores.items()),
            backend.read(persona, var, DEFAULT_RUBRIC, key, 1000 + i).objection,
        )
        for i in range(10)
    }
    assert len(draws) > 1


# ---------------------------------------------------------------------------
# SPEC M3 test 2
# ---------------------------------------------------------------------------


def test_simulated_mean_tracks_ground_truth() -> None:
    """Deleting a sentence with true effect beta shifts the score by -beta.

    This is the property the whole product rests on: if the simulator did not
    have it, "the pipeline recovers the planted effects" would be measuring the
    pipeline against a lie.
    """
    gt = load_gt("cover_letter")
    backend = SimulatedBackend(gt)
    persona = make_persona(time_pressure="unhurried", domain_familiarity="familiar")
    params = backend.persona_params(persona)

    base = variant("cover_letter", None)
    ablated = variant("cover_letter", 4)  # the salary demand, beta = -0.9

    # Precondition, asserted rather than assumed: the closed-form expectation is
    # only exact while the latent score stays clear of the 1-7 scale ends, since
    # clamping is a non-linearity. Four sds of headroom makes it negligible.
    assert backend.expected_read_mean(persona, base) - 4 * params.noise_sd > 1.0

    observed = composites(backend, persona, ablated, 400).mean() - composites(
        backend, persona, base, 400
    ).mean()
    expected = backend.expected_read_mean(persona, ablated) - backend.expected_read_mean(persona, base)

    assert expected == pytest.approx(-params.sensitivity * gt.effect_for(4), abs=1e-12)
    assert expected > 0.8  # removing a -0.9 sentence helps, in raw rubric points
    assert observed == pytest.approx(expected, abs=0.1)


def test_sentence_effects_are_additive_and_signed() -> None:
    """Every sentence, not just the planted ones, moves the mean by -beta."""
    gt = load_gt("cold_pitch")
    backend = SimulatedBackend(gt)
    persona = make_persona()
    params = backend.persona_params(persona)
    base_mean = backend.expected_read_mean(persona, variant("cold_pitch", None))
    for i in range(gt.n_sentences):
        delta = backend.expected_read_mean(persona, variant("cold_pitch", i)) - base_mean
        assert delta == pytest.approx(-params.sensitivity * gt.effect_for(i), abs=1e-12)
    # Signs: the planted flaw helps when removed, the planted strength hurts.
    assert backend.expected_read_mean(persona, variant("cold_pitch", 1)) > base_mean
    assert backend.expected_read_mean(persona, variant("cold_pitch", 4)) < base_mean


# ---------------------------------------------------------------------------
# SPEC M3 test 3
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_z_scale_expected_delta_sign_and_size(doc_id: str) -> None:
    gt = load_gt(doc_id)
    backend = SimulatedBackend(gt)
    personas = sample_personas(16, panel_seed=101)
    truth = {i: backend.expected_panel_z_delta(personas, i) for i in range(gt.n_sentences)}

    planted_negative = [i for i in truth if gt.effect_for(i) <= -0.6]
    planted_positive = [i for i in truth if gt.effect_for(i) >= 0.4]
    near_zero = [i for i in truth if abs(gt.effect_for(i)) < 0.15]

    assert len(planted_negative) == 3, "each fixture plants exactly three strong negatives"
    assert len(planted_positive) == 1, "each fixture plants exactly one positive"

    for i in planted_negative:
        assert truth[i] > 0.5, f"sentence {i} hurts, so removing it must raise the score"
    for i in planted_positive:
        assert truth[i] < -0.5, f"sentence {i} helps, so removing it must lower the score"
    for i in near_zero:
        assert abs(truth[i]) < 0.25, f"near-zero sentence {i} must not look like a signal"

    # Severity ordering survives the z-transform.
    ordered = sorted(planted_negative, key=lambda i: gt.effect_for(i))
    assert truth[ordered[0]] > truth[ordered[-1]]


def test_expected_panel_z_delta_is_cached_and_order_independent() -> None:
    """Truth must not depend on the order the tests ask for it in.

    The MC caches are single-slot, so an interleaved access pattern is the case
    that would break if the cached draws ever depended on the sentence index.
    """
    gt = load_gt("grant_abstract")
    small, large = sample_personas(8, panel_seed=5), sample_personas(16, panel_seed=5)
    a, b = SimulatedBackend(gt), SimulatedBackend(gt)

    interleaved = {}
    for i in (7, 0, 11, 4):
        interleaved[i] = a.expected_panel_z_delta(small, i)
        a.expected_panel_z_delta(large, i)  # evict the single-slot caches
    ascending = {i: b.expected_panel_z_delta(small, i) for i in (0, 4, 7, 11)}
    assert interleaved == ascending

    # Different panels are different measurements, not cache collisions.
    assert a.expected_panel_z_delta(small, 4) != a.expected_panel_z_delta(large, 4)
    with pytest.raises(ValueError):
        a.expected_panel_z_delta(small, gt.n_sentences)
    with pytest.raises(ValueError):
        a.expected_panel_z_delta((), 0)


def test_expected_panel_z_delta_is_recovered_from_actual_reads() -> None:
    """The instrument agrees with itself.

    ``expected_panel_z_delta`` is what the recovery and coverage tests call
    "truth". If it disagreed with what ``read`` actually emits, every downstream
    calibration claim would be calibrated against nothing. Here the z-scoring is
    done exactly as M5 will do it (each persona against its OWN baseline), with
    enough repeats that the residual is sampling noise rather than bias.
    """
    gt = load_gt("cold_pitch")
    backend = SimulatedBackend(gt)
    personas = sample_personas(12, panel_seed=101)
    sentences = list(range(gt.n_sentences))

    rows = []
    for persona in personas:
        base = composites(backend, persona, variant("cold_pitch", None), 60)
        mean, sd = float(base.mean()), float(base.std(ddof=1))
        rows.append(
            [
                (composites(backend, persona, variant("cold_pitch", i), 20).mean() - mean) / sd
                for i in sentences
            ]
        )
    measured = np.asarray(rows).mean(axis=0)
    truth = np.array([backend.expected_panel_z_delta(personas, i) for i in sentences])

    assert np.corrcoef(measured, truth)[0, 1] > 0.98
    assert float(np.abs(measured - truth).max()) < 0.2
    assert float(np.abs(measured - truth).mean()) < 0.08


# ---------------------------------------------------------------------------
# The z-scoring claim, made falsifiable by configurable persona parameters
# ---------------------------------------------------------------------------


def test_z_scoring_neutralizes_a_harsh_persona() -> None:
    """A constitutionally harsh reader must not skew the panel.

    Two readers with identical sensitivity and noise but bias -1.2 and +0.6 rate
    the same document 1.8 raw points apart. After each is z-scored against its
    OWN baseline -- the centering the product's whole design turns on -- their
    per-sentence effects must agree. ``persona_overrides`` is what makes the
    counterfactual constructible: the bias is set, not inferred.
    """
    gt = flat_ground_truth("bias-probe", [0.0, -0.8, 0.05, 0.5, 0.0, -0.3], tag="jargon")
    harsh_id, kind_id = "harsh", "kind"
    backend = SimulatedBackend(
        gt,
        persona_overrides={
            harsh_id: SimPersonaParams(bias=-1.2, noise_sd=0.5, sensitivity=1.0),
            kind_id: SimPersonaParams(bias=0.6, noise_sd=0.5, sensitivity=1.0),
        },
    )
    harsh = Persona(id=harsh_id, assignment=(("role", "gatekeeper"),), system_prompt="h", seed=11)
    kind = Persona(id=kind_id, assignment=(("role", "gatekeeper"),), system_prompt="k", seed=22)

    z_rows = {}
    raw_means = {}
    for persona in (harsh, kind):
        base = composites(backend, persona, variant("bias-probe", None), 400)
        raw_means[persona.id] = float(base.mean())
        mean, sd = float(base.mean()), float(base.std(ddof=1))
        z_rows[persona.id] = np.array(
            [
                (composites(backend, persona, variant("bias-probe", i), 200).mean() - mean) / sd
                for i in range(gt.n_sentences)
            ]
        )

    assert raw_means[harsh_id] < raw_means[kind_id] - 1.5, "the harsh reader really is harsher"
    assert np.abs(z_rows[harsh_id] - z_rows[kind_id]).max() < 0.2, "z-scoring must erase that gap"
    # And the shared signal survives: both find the planted flaw and strength.
    for row in z_rows.values():
        assert row[1] > 0.8 and row[3] < -0.5


def test_persona_noise_and_sensitivity_come_from_the_axes() -> None:
    """The axis tables are the model's knobs, so tests can assert on them."""
    backend = SimulatedBackend(flat_ground_truth("axes", [0.0, -0.5]))
    rushed = backend.persona_params(make_persona(time_pressure="rushed"))
    unhurried = backend.persona_params(make_persona(time_pressure="unhurried"))
    assert rushed.noise_sd == pytest.approx(0.85)
    assert unhurried.noise_sd == pytest.approx(0.35)

    novice = backend.persona_params(make_persona(domain_familiarity="novice"))
    expert = backend.persona_params(make_persona(domain_familiarity="expert"))
    assert novice.sensitivity < expert.sensitivity
    assert novice.sensitivity == pytest.approx(0.7, rel=0.25)
    assert expert.sensitivity == pytest.approx(1.3, rel=0.25)

    trusting = backend.persona_params(make_persona(skepticism="trusting", seniority="junior"))
    skeptical = backend.persona_params(make_persona(skepticism="skeptical", seniority="senior"))
    assert trusting.bias > skeptical.bias + 1.0

    # A persona missing an axis is neutral on it; an unknown level is an error.
    bare = Persona(id="bare", assignment=(("role", "generalist"),), system_prompt="x", seed=3)
    assert backend.persona_params(bare).noise_sd == pytest.approx(0.55)
    bogus = Persona(id="b", assignment=(("skepticism", "furious"),), system_prompt="x", seed=3)
    with pytest.raises(ValueError, match="furious"):
        backend.persona_params(bogus)


def test_role_tilts_are_zero_sum_for_any_rubric() -> None:
    """Role shapes which item a reader is generous on, never the composite.

    If role leaked into the composite, ``expected_read_mean`` would be wrong and
    the recovery tests would be chasing a bias that is not in the ground truth.
    """
    backend = SimulatedBackend(flat_ground_truth("tilt", [0.0, 0.0, 0.0]))
    odd_rubric = Rubric(
        items=(
            RubricItem(key="clarity", question="q", scale_min=1, scale_max=7, anchors=((1, "lo"), (7, "hi"))),
            RubricItem(key="novelty", question="q", scale_min=1, scale_max=7, anchors=((1, "lo"), (7, "hi"))),
            RubricItem(key="interest", question="q", scale_min=1, scale_max=7, anchors=((1, "lo"), (7, "hi"))),
        )
    )
    for role in ("gatekeeper", "decision_maker", "domain_expert", "generalist"):
        persona = make_persona(role=role)
        for rubric in (DEFAULT_RUBRIC, odd_rubric):
            tilts = backend._role_tilts(persona, rubric)
            assert float(tilts.sum()) == pytest.approx(0.0, abs=1e-12)
            assert float(np.abs(tilts).max()) <= 0.15 + 1e-12

    gatekeeper = backend._role_tilts(make_persona(role="gatekeeper"), DEFAULT_RUBRIC)
    keys = DEFAULT_RUBRIC.item_keys
    assert gatekeeper[keys.index("clarity")] > 0 and gatekeeper[keys.index("intent_to_act")] > 0
    expert = backend._role_tilts(make_persona(role="domain_expert"), DEFAULT_RUBRIC)
    assert expert[keys.index("credibility")] == max(expert)


# ---------------------------------------------------------------------------
# SPEC M3 test 4
# ---------------------------------------------------------------------------


def test_objection_tag_and_templates() -> None:
    backend = SimulatedBackend(load_gt("cover_letter"))

    assert backend.expected_objection_tag(variant("cover_letter", None)) == "salary_demand"
    assert backend.expected_objection_tag(variant("cover_letter", 4)) == "desperation"
    assert backend.expected_objection_tag(variant("cover_letter", 8)) == "salary_demand"
    # A document with nothing bad enough draws no objection at all.
    mild = SimulatedBackend(flat_ground_truth("mild", [0.05, -0.1, 0.02]))
    assert mild.expected_objection_tag(variant("mild", None)) is None

    persona = make_persona()
    base = variant("cover_letter", None)
    rendered = [
        backend.read(persona, base, DEFAULT_RUBRIC, ReadKey(persona.id, "baseline", r), 7000 + r).objection
        for r in range(300)
    ]

    # Every rendered objection is a real phrasing of a flaw that is PRESENT in
    # this variant -- the free text is generated from the same ground truth the
    # scores are, so M6 has signal to find rather than noise.
    present_tags = {"salary_demand", "desperation", "arrogance"}
    tags = [backend.tag_of_objection(text) for text in rendered]
    assert set(tags) == present_tags
    for text, tag in zip(rendered, tags):
        assert text in OBJECTION_TEMPLATES[tag]

    # The modal complaint is the worst present flaw, and complaint frequency
    # follows severity (SPEC.md M3's "worst present" is the mode here, not the
    # only outcome; see the deviation note in simulated.py).
    counts = {tag: tags.count(tag) for tag in present_tags}
    assert max(counts, key=lambda t: counts[t]) == backend.expected_objection_tag(base)
    assert counts["salary_demand"] > counts["desperation"] > counts["arrogance"] > 0

    # Deleting the worst flaw removes it from the panel's vocabulary entirely.
    after = {
        backend.tag_of_objection(
            backend.read(persona, variant("cover_letter", 4), DEFAULT_RUBRIC, ReadKey(persona.id, "ablate_004", r), 8000 + r).objection
        )
        for r in range(200)
    }
    assert "desperation" in after and "salary_demand" not in after

    # Protocol conformance.
    assert isinstance(backend, LlmBackend)
    assert isinstance(HashingEmbedder(), EmbeddingBackend)
    assert isinstance(OllamaBackend(model="x"), LlmBackend)
    assert isinstance(OllamaEmbedder(), EmbeddingBackend)


def test_objection_temperature_zero_restores_strict_worst_flaw() -> None:
    backend = SimulatedBackend(load_gt("cover_letter"), objection_temperature=0.0)
    persona = make_persona()
    base = variant("cover_letter", None)
    tags = {
        backend.tag_of_objection(
            backend.read(persona, base, DEFAULT_RUBRIC, ReadKey(persona.id, "baseline", r), 900 + r).objection
        )
        for r in range(50)
    }
    assert tags == {"salary_demand"}


def test_objection_covers_every_canonical_tag_and_falls_back() -> None:
    """Every tag the fixtures can produce has copy, and unknown tags degrade."""
    for tag in OBJECTION_TAGS:
        assert tag in OBJECTION_TEMPLATES
        assert len(set(OBJECTION_TEMPLATES[tag])) == 3
    assert len(set(GENERIC_OBJECTIONS)) == 3

    # No phrasing may be shared between two families, or the reverse map lies.
    all_texts = [t for family in OBJECTION_TEMPLATES.values() for t in family]
    assert len(set(all_texts)) == len(all_texts)

    quiet = SimulatedBackend(flat_ground_truth("quiet", [0.0, 0.05, -0.05]))
    persona = make_persona()
    texts = {
        quiet.read(persona, variant("quiet", None), DEFAULT_RUBRIC, ReadKey(persona.id, "baseline", r), r).objection
        for r in range(60)
    }
    assert texts == set(GENERIC_OBJECTIONS)
    assert all(quiet.tag_of_objection(t) is None for t in texts)

    exotic = SimulatedBackend(flat_ground_truth("exotic", [0.0, -0.9], tag="passive_voice"))
    read = exotic.read(persona, variant("exotic", None), DEFAULT_RUBRIC, ReadKey(persona.id, "baseline", 0), 5)
    assert "passive_voice" in read.objection
    assert exotic.tag_of_objection(read.objection) == "passive_voice"


def test_simulated_label_objection_clusters() -> None:
    backend = SimulatedBackend(load_gt("cover_letter"))
    groups = [
        list(OBJECTION_TEMPLATES["salary_demand"]),
        [OBJECTION_TEMPLATES["jargon"][0], OBJECTION_TEMPLATES["jargon"][2], OBJECTION_TEMPLATES["arrogance"][0]],
        ["something no simulator wrote", "nor this"],
    ]
    labels = backend.label_objection_clusters(groups, seed=3)
    assert labels == ["salary_demand", "jargon", "misc objections"]
    assert backend.label_objection_clusters(groups, seed=99) == labels  # deterministic
    assert backend.label_objection_clusters([], seed=3) == []


def test_simulator_rejects_a_ground_truth_that_does_not_match_the_document() -> None:
    """Silence here would mean scoring a document against the wrong truth."""
    backend = SimulatedBackend(flat_ground_truth("short", [0.0, -0.5, 0.1]))
    persona = make_persona()
    bad = DocumentVariant(document_id="short", ablated_index=9, text="text")
    with pytest.raises(BackendError, match="only 3 sentences"):
        backend.read(persona, bad, DEFAULT_RUBRIC, ReadKey(persona.id, "ablate_009", 0), 1)
    with pytest.raises(BackendError):
        backend.expected_objection_tag(bad)


# ---------------------------------------------------------------------------
# synthetic ground truth
# ---------------------------------------------------------------------------


def test_synthetic_ground_truth_is_near_zero_and_deterministic() -> None:
    text = "One sentence here. A second sentence follows. And a third one closes it."
    sentences = (
        Sentence(index=0, text="One sentence here.", start=0, end=18),
        Sentence(index=1, text="A second sentence follows.", start=19, end=45),
        Sentence(index=2, text="And a third one closes it.", start=46, end=72),
    )
    doc = Document(id="userdoc", title="", text=text, sentences=sentences)

    gt = synthetic_ground_truth(doc, seed=17)
    assert gt.document_id == "userdoc"
    assert gt.text_sha256 == doc.text_sha256
    assert gt.n_sentences == 3
    assert [s.text for s in gt.sentences] == [s.text for s in sentences]
    assert all(s.tag is None for s in gt.sentences)
    assert all(abs(s.effect) <= 0.15 for s in gt.sentences)
    assert "SYNTHETIC" in gt.scale_note

    again = synthetic_ground_truth(doc, seed=17)
    assert gt.to_dict() == again.to_dict()
    assert synthetic_ground_truth(doc, seed=18).to_dict() != gt.to_dict()

    # The spread is the specified Normal(0, 0.06), not a constant or a uniform.
    big = Document(
        id="wide",
        title="",
        text="xx " * 200,
        sentences=tuple(Sentence(index=i, text="xx", start=3 * i, end=3 * i + 2) for i in range(200)),
    )
    effects = np.array([s.effect for s in synthetic_ground_truth(big, seed=3).sentences])
    assert 0.03 < effects.std() < 0.07
    assert abs(effects.mean()) < 0.02
    # A document with no ground truth must not manufacture villains: every
    # planted effect sits inside the near-zero band the pipeline ignores.
    assert np.abs(effects).max() <= 0.15


# ---------------------------------------------------------------------------
# SPEC M3 test 5 -- Ollama
# ---------------------------------------------------------------------------


def test_ollama_payload_shape_and_prefix_order() -> None:
    transport = FakeTransport([rubric_reply(clarity=99, credibility=-3, interest=5, intent_to_act=4.0)])
    backend = OllamaBackend(model="llama3.2", temperature=0.3, transport=transport)
    assert backend.name == "ollama:llama3.2"

    persona = make_persona()
    base, ablated = variant("cover_letter", None), variant("cover_letter", 4)
    key = ReadKey(persona.id, "baseline", 0)
    read = backend.read(persona, base, DEFAULT_RUBRIC, key, 4321)
    backend.read(persona, ablated, DEFAULT_RUBRIC, ReadKey(persona.id, "ablate_004", 0), 8765)

    url, first = transport.calls[0]
    _, second = transport.calls[1]
    assert url == "http://localhost:11434/api/chat"
    assert first["model"] == "llama3.2"
    assert first["stream"] is False
    assert first["options"] == {"temperature": 0.3, "seed": 4321, "num_predict": 220}
    assert second["options"]["seed"] == 8765

    # The persona preamble is messages[0], verbatim and identical across
    # variants: that is the cacheable prefix the whole cost model depends on.
    assert first["messages"][0] == {"role": "system", "content": persona.system_prompt}
    assert first["messages"][0] == second["messages"][0]

    # Rubric block first, document LAST, so the shared prefix is maximal.
    user_first = first["messages"][1]["content"]
    user_second = second["messages"][1]["content"]
    rubric_block = build_rubric_instructions(DEFAULT_RUBRIC)
    assert user_first.startswith(rubric_block)
    assert user_first.endswith("DOCUMENT:\n" + base.text)
    assert user_first.index("DOCUMENT:") > user_first.index("clarity")
    shared = len(rubric_block)
    assert user_first[:shared] == user_second[:shared]
    for item in DEFAULT_RUBRIC.items:
        assert item.question in user_first
        assert f"{item.scale_min}-{item.scale_max}" in user_first
    assert "strict JSON" in user_first

    # Structured-output schema.
    schema = first["format"]
    assert schema == rubric_json_schema(DEFAULT_RUBRIC)
    assert schema["properties"]["clarity"] == {"type": "integer", "minimum": 1, "maximum": 7}
    assert set(schema["required"]) == set(DEFAULT_RUBRIC.item_keys) | {OBJECTION_KEY}

    # Out-of-range scores are clamped to the item scale, never dropped.
    assert read.scores == {"clarity": 7, "credibility": 1, "interest": 5, "intent_to_act": 4}
    assert read.key == key and read.seed == 4321 and read.model == "ollama:llama3.2"
    assert read.latency_s >= 0.0


def test_ollama_retries_then_raises() -> None:
    persona = make_persona()
    key = ReadKey(persona.id, "baseline", 0)
    var = variant("cover_letter", None)

    flaky = FakeTransport([ConnectionRefusedError("no server"), TimeoutError("slow"), rubric_reply()])
    backend = OllamaBackend(model="m", max_retries=2, transport=flaky)
    read = backend.read(persona, var, DEFAULT_RUBRIC, key, 1)
    assert len(flaky.calls) == 3
    assert read.scores == {k: 4 for k in DEFAULT_RUBRIC.item_keys}
    # The retry must be the SAME measurement: identical payload, identical seed.
    assert flaky.calls[0][1] == flaky.calls[1][1] == flaky.calls[2][1]

    dead = FakeTransport([ConnectionRefusedError("connection refused")])
    with pytest.raises(BackendError) as excinfo:
        OllamaBackend(model="m", max_retries=2, transport=dead).read(persona, var, DEFAULT_RUBRIC, key, 1)
    message = str(excinfo.value)
    assert "http://localhost:11434/api/chat" in message
    assert "3 attempt(s)" in message
    assert "ollama pull m" in message  # tells the user how to fix it
    assert len(dead.calls) == 3

    # Junk and schema-violating replies are protocol failures, retried the same way.
    for bad in (chat_reply("I would rate this a 5 out of 7."), chat_reply('{"clarity": 5}'),
                chat_reply('{"clarity": "five", "credibility": 4, "interest": 4, "intent_to_act": 4, "objection": "x"}'),
                {"done": True}):
        junk = FakeTransport([bad])
        with pytest.raises(BackendError):
            OllamaBackend(model="m", max_retries=1, transport=junk).read(persona, var, DEFAULT_RUBRIC, key, 1)
        assert len(junk.calls) == 2


def test_ollama_labels_all_clusters_in_one_call() -> None:
    groups = [["salary talk", "money talk"], ["jargon", "buzzwords"], ["too pushy"]]
    transport = FakeTransport([chat_reply(json.dumps(["salary demands", "impenetrable jargon", "pushy close"]))])
    backend = OllamaBackend(model="m", transport=transport)
    labels = backend.label_objection_clusters(groups, seed=5)
    assert labels == ["salary demands", "impenetrable jargon", "pushy close"]
    assert len(transport.calls) == 1, "cluster labeling is ONE call for ALL clusters"

    _, payload = transport.calls[0]
    prompt = payload["messages"][0]["content"]
    assert payload["options"]["seed"] == 5
    for i in (1, 2, 3):
        assert f"GROUP {i}:" in prompt
    assert "salary talk" in prompt and "too pushy" in prompt
    assert payload["format"] == {"type": "array", "items": {"type": "string"}}

    # Chatty labels are trimmed to the six words the prompt asked for.
    wordy = FakeTransport([chat_reply(json.dumps([" ".join(f"w{i}" for i in range(12))]))])
    assert len(OllamaBackend(model="m", transport=wordy).label_objection_clusters([["x"]], seed=1)[0].split()) == 6

    # A dict wrapper is tolerated; a wrong-length array is not.
    wrapped = FakeTransport([chat_reply(json.dumps({"labels": ["a", "b"]}))])
    assert OllamaBackend(model="m", transport=wrapped).label_objection_clusters([["x"], ["y"]], seed=1) == ["a", "b"]
    short = FakeTransport([chat_reply(json.dumps(["only one"]))])
    with pytest.raises(BackendError, match="1 labels for 2 groups"):
        OllamaBackend(model="m", max_retries=0, transport=short).label_objection_clusters([["x"], ["y"]], seed=1)
    assert OllamaBackend(model="m", transport=FakeTransport([])).label_objection_clusters([], seed=1) == []


def test_ollama_constructor_validation() -> None:
    with pytest.raises(ValueError):
        OllamaBackend(model="")
    with pytest.raises(ValueError):
        OllamaBackend(model="m", max_retries=-1)
    with pytest.raises(ValueError):
        OllamaBackend(model="m", timeout_s=0)
    assert OllamaBackend(model="m", host="http://box:1234/").chat_url == "http://box:1234/api/chat"


# ---------------------------------------------------------------------------
# SPEC M3 test 6 -- the offline embedder
# ---------------------------------------------------------------------------


def test_hashing_embedder_properties() -> None:
    embedder = HashingEmbedder()
    assert embedder.name == "hashing-tfidf-char35-d512"

    texts = [
        "asking about salary and vacation upfront",
        "the salary demands put me off",
        "the jargon made my eyes glaze",
        "   ",
        "",
    ]
    X = embedder.embed(texts)
    assert X.shape == (5, 512)
    assert X.dtype == np.float64

    norms = np.linalg.norm(X, axis=1)
    assert np.allclose(norms[:3], 1.0)
    assert np.allclose(norms[3:], 0.0), "blank texts get exact zero rows, not noise"

    # Similar complaints land near each other; unrelated ones do not. This is
    # the property that makes M6's clustering tests mean anything.
    assert float(X[0] @ X[1]) > float(X[0] @ X[2])
    assert float(X[0] @ X[2]) >= 0.0

    # Pinned components: blake2b bucketing is stable across processes and
    # platforms, so these values are a cross-process determinism check.
    pinned_idx = [23, 34, 35, 40, 47]
    pinned_val = [-0.096216883881, 0.192433767762, -0.096216883881, 0.096216883881, 0.096216883881]
    assert np.nonzero(X[0])[0][:5].tolist() == pinned_idx
    assert X[0][pinned_idx] == pytest.approx(pinned_val, abs=1e-9)
    assert np.array_equal(HashingEmbedder().embed(texts), X), "no state may leak between instances"

    # Documented limitation, asserted so nobody relies on the opposite: IDF is
    # fitted per call, so vectors from different batches are NOT comparable.
    alone = embedder.embed([texts[0]])
    assert not np.allclose(alone[0], X[0])

    assert embedder.embed([]).shape == (0, 512)
    assert HashingEmbedder(dim=64, ngram_min=2, ngram_max=3).name == "hashing-tfidf-char23-d64"
    assert HashingEmbedder(dim=64).embed(texts).shape == (5, 64)
    with pytest.raises(ValueError):
        HashingEmbedder(dim=2)
    with pytest.raises(ValueError):
        HashingEmbedder(ngram_min=5, ngram_max=3)


def test_objection_families_are_separable_by_the_offline_embedder() -> None:
    """The simulator's objections must be clusterable, or M6 tests nothing.

    Every phrasing's nearest neighbour must be from its own tag family, and the
    within-family similarity floor must clear the cross-family ceiling. If a
    future edit to the template copy breaks that, M6's clustering tests would
    start failing for a reason that has nothing to do with M6.
    """
    families = sorted(OBJECTION_TEMPLATES)
    texts = [t for tag in families for t in OBJECTION_TEMPLATES[tag]] + list(GENERIC_OBJECTIONS)
    labels = [tag for tag in families for _ in range(3)] + ["_generic"] * 3

    X = HashingEmbedder().embed(texts)
    similarity = X @ X.T
    np.fill_diagonal(similarity, -np.inf)

    for i, text in enumerate(texts):
        nearest = int(np.argmax(similarity[i]))
        assert labels[nearest] == labels[i], f"{text!r} is closer to another family"

    within = [similarity[i, j] for i in range(len(texts)) for j in range(len(texts)) if i != j and labels[i] == labels[j]]
    across = [similarity[i, j] for i in range(len(texts)) for j in range(len(texts)) if labels[i] != labels[j]]
    assert min(within) > max(across)
    assert float(np.mean(within)) > 4 * float(np.mean(across))


def test_ollama_embedder_shape_and_errors() -> None:
    def transport(url: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert url == "http://localhost:11434/api/embed"
        return {"embeddings": [[3.0, 4.0] for _ in payload["input"]]}

    embedder = OllamaEmbedder(transport=transport)
    assert embedder.name == "ollama-embed:nomic-embed-text"
    X = embedder.embed(["a complaint", "", "another complaint"])
    assert X.shape == (3, 2)
    assert np.allclose(np.linalg.norm(X, axis=1), [1.0, 0.0, 1.0])
    assert np.allclose(X[0], [0.6, 0.8])
    assert embedder.embed([]).shape == (0, 1)

    with pytest.raises(BackendError, match="vectors for"):
        OllamaEmbedder(transport=lambda url, payload: {"embeddings": [[1.0]]}).embed(["a", "b"])


# ---------------------------------------------------------------------------
# performance budget (SPEC.md section 12)
# ---------------------------------------------------------------------------


def test_simulated_read_is_fast_enough_for_the_shipped_grid() -> None:
    """< 1 ms per read: the default grid is ~1,800 reads and the recovery tests
    run three of them, so a slow simulator quietly busts the suite's budget."""
    import time

    backend = SimulatedBackend(load_gt("cover_letter"))
    persona = make_persona()
    var = variant("cover_letter", None)
    key = ReadKey(persona.id, "baseline", 0)
    backend.read(persona, var, DEFAULT_RUBRIC, key, 0)  # warm the param caches

    started = time.perf_counter()
    for seed in range(2000):
        backend.read(persona, var, DEFAULT_RUBRIC, key, seed)
    per_read_ms = (time.perf_counter() - started) / 2000 * 1000
    assert per_read_ms < 1.0, f"{per_read_ms:.3f} ms per read"
