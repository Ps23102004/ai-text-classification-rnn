"""Architecture-phase tests: the type contract, seeding, serde, and fixture ground truth.

These run BEFORE any module M1-M8 exists and must stay green forever after.
"""
from __future__ import annotations

import hashlib
import importlib
import json

import pytest

import thousand_readers.types as T
from conftest import FIXTURE_IDS, fixture_effects_path, fixture_text

MODULES = [
    "thousand_readers",
    "thousand_readers.types",
    "thousand_readers.cli",
    "thousand_readers.personas",
    "thousand_readers.document",
    "thousand_readers.backends",
    "thousand_readers.panel",
    "thousand_readers.stats",
    "thousand_readers.objections",
    "thousand_readers.report",
]


@pytest.mark.parametrize("module", MODULES)
def test_module_imports(module: str) -> None:
    importlib.import_module(module)


def test_stable_seed_is_deterministic_and_process_stable() -> None:
    # Pinned value: proves the seed does not depend on PYTHONHASHSEED or process state.
    assert T.stable_seed("read", 42, "baseline", 0) == 8695264048522898269
    assert T.stable_seed("a", 1) == T.stable_seed("a", 1)
    assert T.stable_seed("a", 1) != T.stable_seed("a", 2)
    assert 0 <= T.stable_seed("x") < 2**63


def test_read_seed_formula_matches_components() -> None:
    persona_seed = T.stable_seed("persona", 1234, "role", "gatekeeper")
    s = T.read_seed(persona_seed, T.ablation_variant_id(7), 1)
    assert s == T.stable_seed("read", persona_seed, "ablate_007", 1)


def test_variant_id_scheme() -> None:
    assert T.BASELINE_VARIANT_ID == "baseline"
    assert T.ablation_variant_id(3) == "ablate_003"
    v = T.DocumentVariant(document_id="d", ablated_index=None, text="x")
    assert v.is_baseline and v.variant_id == "baseline"
    v7 = T.DocumentVariant(document_id="d", ablated_index=7, text="x")
    assert not v7.is_baseline and v7.variant_id == "ablate_007"
    with pytest.raises(ValueError):
        T.ablation_variant_id(-1)


def test_default_rubric_wellformed() -> None:
    r = T.DEFAULT_RUBRIC
    assert r.item_keys == ("clarity", "credibility", "interest", "intent_to_act")
    for it in r.items:
        assert it.scale_min == 1 and it.scale_max == 7
        anchor_points = [p for p, _ in it.anchors]
        assert all(1 <= p <= 7 for p in anchor_points)
        assert it.clamp(9.4) == 7 and it.clamp(-2) == 1 and it.clamp(3.6) == 4
    assert r.composite({"clarity": 4, "credibility": 4, "interest": 4, "intent_to_act": 4}) == 4.0
    assert r.composite({"clarity": 1, "credibility": 7, "interest": 1, "intent_to_act": 7}) == 4.0
    with pytest.raises(KeyError):
        r.composite({"clarity": 4})
    with pytest.raises(ValueError):
        r.composite({"clarity": 9, "credibility": 4, "interest": 4, "intent_to_act": 4})


def test_document_validation_rejects_bad_spans() -> None:
    text = "One two. Three four."
    good = T.Document(
        id="d", title="", text=text,
        sentences=(T.Sentence(0, "One two.", 0, 8), T.Sentence(1, "Three four.", 9, 20)),
    )
    assert good.n_sentences == 2
    assert good.text_sha256 == hashlib.sha256(text.encode()).hexdigest()
    with pytest.raises(ValueError):  # span text mismatch
        T.Document(id="d", title="", text=text,
                   sentences=(T.Sentence(0, "One two!", 0, 8), T.Sentence(1, "Three four.", 9, 20)))
    with pytest.raises(ValueError):  # overlap
        T.Document(id="d", title="", text=text,
                   sentences=(T.Sentence(0, "One two.", 0, 8), T.Sentence(1, "e. Three fou", 7, 19)))
    with pytest.raises(ValueError):  # indices must be 0..n-1
        T.Document(id="d", title="", text=text,
                   sentences=(T.Sentence(1, "One two.", 0, 8), T.Sentence(0, "Three four.", 9, 20)))


def test_readkey_hashable_and_dedup() -> None:
    a = T.ReadKey("p00", "ablate_001", 0)
    b = T.ReadKey("p00", "ablate_001", 0)
    c = T.ReadKey("p00", "ablate_001", 1)
    assert len({a, b, c}) == 2
    assert a.as_string() == "p00__ablate_001__r0"


def test_persona_assignment_normalized_and_hashable() -> None:
    p = T.Persona(
        id="p00", system_prompt="You are a reader.",
        assignment=(("skepticism", "skeptical"), ("role", "gatekeeper")),
        seed=T.stable_seed("persona", 1),
    )
    assert p.assignment[0][0] == "role"  # sorted by axis name
    assert p.level("skepticism") == "skeptical"
    assert p.axes == {"role": "gatekeeper", "skepticism": "skeptical"}
    hash(p)  # personas must be hashable
    with pytest.raises(ValueError):
        T.Persona(id="p01", system_prompt="x",
                  assignment=(("role", "a"), ("role", "b")), seed=1)


def test_significance_and_cluster_honesty_constraints() -> None:
    with pytest.raises(ValueError):  # p-value outside [0, 1]
        T.SentenceEffect(0, "t", 0.1, -0.1, 0.3, 10, 5, 1.2, 0.5, False)
    with pytest.raises(ValueError):  # ci_low > ci_high
        T.SentenceEffect(0, "t", 0.1, 0.4, 0.3, 10, 5, 0.5, 0.5, False)
    with pytest.raises(ValueError):  # label_source must admit the label is model-proposed
        T.ObjectionCluster(0, "salary demands", "human-verified",
                           (T.ReadKey("p", "v", 0),), 3, 0.5, ("x",))
    ok = T.ObjectionCluster(0, "salary demands", "model-proposed",
                            (T.ReadKey("p", "v", 0),), 3, 0.5, ("x",))
    assert ok.label_source == "model-proposed"


def test_grid_math_matches_shipped_honest_grid() -> None:
    g = T.GridConfig()
    assert (g.n_personas, g.ablated_repeats, g.baseline_repeats, g.max_sentences) == (32, 2, 6, 25)
    assert g.reads_per_persona(25) == 6 + 25 * 2
    assert g.total_reads(25) == 32 * 56 == 1792
    assert g.total_reads(40) == g.total_reads(25)  # capped at max_sentences
    assert g.total_reads(14) == 32 * (6 + 28)
    with pytest.raises(ValueError):
        T.GridConfig(baseline_repeats=1)  # sd needs >= 2 baseline reads


def test_validity_disclaimer_language() -> None:
    d = T.VALIDITY_DISCLAIMER.lower()
    assert "not real people" in d
    assert "does not predict human behaviour" in d
    assert "model" in d
    # the disclaimer must never be quietly dropped from results
    with pytest.raises(ValueError):
        _make_minimal_result(disclaimer="   ")


def _make_minimal_result(disclaimer: str = T.VALIDITY_DISCLAIMER) -> T.PanelResult:
    text = "Alpha beta. Gamma delta."
    doc = T.Document(
        id="mini", title="Mini", text=text,
        sentences=(T.Sentence(0, "Alpha beta.", 0, 11), T.Sentence(1, "Gamma delta.", 12, 24)),
    )
    persona = T.Persona(
        id="p00", system_prompt="You are one specific reader.",
        assignment=(("role", "gatekeeper"), ("seniority", "mid"), ("skepticism", "neutral"),
                    ("time_pressure", "rushed"), ("domain_familiarity", "novice")),
        seed=T.stable_seed("persona", 1234, "p00"),
    )
    grid = T.GridConfig(n_personas=2, ablated_repeats=1, baseline_repeats=2, max_sentences=25, panel_seed=1)
    stats = T.StatsConfig(bootstrap_n=200)
    manifest = T.RunManifest(
        run_id="abc123", document_id="mini", document_sha256=doc.text_sha256,
        backend_name="simulated", model="simulated", grid=grid, stats=stats,
        n_calls_planned=8, n_calls_made=8, n_cache_hits=0,
        dropped_sentence_indices=(), started_at="2026-08-22T00:00:00Z", duration_s=0.5,
    )
    return T.PanelResult(
        document=doc,
        rubric=T.DEFAULT_RUBRIC,
        personas=(persona,),
        baselines=(T.PersonaBaseline("p00", 4.1, 0.4, 0.42, 2),),
        effects=(
            T.SentenceEffect(0, "Alpha beta.", 0.8, 0.5, 1.1, 2, 2, 0.001, 0.002, True),
            T.SentenceEffect(1, "Gamma delta.", -0.05, -0.4, 0.3, 2, 2, 0.8, 0.8, False),
        ),
        reliability=T.Reliability(0.72, 0.84, 20, "personas split into random halves 20 times; Pearson r between half-panel effect vectors, Spearman-Brown corrected"),
        objection_clusters=(
            T.ObjectionCluster(0, "demands too early", "model-proposed",
                               (T.ReadKey("p00", "baseline", 0),), 1, 1.0, ("Salary demands this early put me off.",)),
        ),
        manifest=manifest,
        disclaimer=disclaimer,
    )


def test_panel_result_full_serde_roundtrip() -> None:
    result = _make_minimal_result()
    encoded = result.to_json()
    decoded = T.PanelResult.from_dict(json.loads(encoded))
    assert decoded == result  # dataclass equality across the whole nested tree
    assert json.loads(encoded)["disclaimer"] == T.VALIDITY_DISCLAIMER
    # cost estimate serde
    est = T.CostEstimate(1793, 900000, 160000, 2240.0, T.GridConfig(),
                         "chars/4 tokens; 2.5 s/call at concurrency 2")
    est2 = T.CostEstimate.from_dict(json.loads(json.dumps(est.to_dict())))
    assert est2 == est and est.est_total_tokens == 1060000
    # read serde (cache line format)
    read = T.Read(key=T.ReadKey("p00", "baseline", 0),
                  scores={"clarity": 4, "credibility": 5, "interest": 3, "intent_to_act": 4},
                  objection="Felt slightly long.", seed=12, model="simulated", latency_s=0.01)
    assert T.Read.from_dict(json.loads(json.dumps(read.to_dict()))) == read


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_fixture_ground_truth_is_valid_and_matches_text(doc_id: str) -> None:
    gt = T.GroundTruth.from_json_file(fixture_effects_path(doc_id))
    text = fixture_text(doc_id)
    assert gt.document_id == doc_id
    # drift guard: JSON was generated from exactly this text
    assert gt.text_sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert 12 <= gt.n_sentences <= 25
    # every ground-truth sentence appears verbatim and uniquely, in order
    pos = 0
    for s in gt.sentences:
        found = text.find(s.text, pos)
        assert found >= 0, f"{doc_id}[{s.index}] not found in order: {s.text[:50]!r}"
        assert text.find(s.text) == found, f"{doc_id}[{s.index}] appears more than once"
        pos = found + len(s.text)
    # effect distribution: mostly near zero, 2-3 strong negatives, exactly 1 positive
    effects = [s.effect for s in gt.sentences]
    assert 2 <= sum(1 for e in effects if e <= -0.5) <= 3
    assert sum(1 for e in effects if e >= 0.3) == 1
    assert sum(1 for e in effects if abs(e) < 0.15) >= 0.6 * gt.n_sentences
    # tags: only on strong negatives, all canonical
    for s in gt.sentences:
        if s.tag is not None:
            assert s.tag in T.OBJECTION_TAGS
            assert s.effect <= -0.5


def test_cli_scaffolding_contract() -> None:
    from thousand_readers.cli import build_parser, main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    # all six commands exist with --json (demo has no positional document -- it
    # runs a bundled fixture)
    for cmd, extra in [("estimate", ["doc.txt"]), ("run", ["doc.txt"]), ("resume", ["doc.txt"]),
                       ("report", ["r.json"]), ("personas", []), ("demo", [])]:
        args = build_parser().parse_args([cmd, *extra, "--json"])
        assert args.command == cmd and args.json is True
    # M8 has landed: a real command now runs for real and exits 0, not the
    # scaffold's placeholder exit 3. See tests/test_m8_cli.py for full coverage.
    assert main(["personas"]) == 0
