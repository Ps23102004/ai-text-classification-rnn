"""Tests for M4: the read-grid scheduler, cost estimator, resumable cache, and
concurrent runner. See SPEC.md section M4.

M5 (stats) and M6 (objections) are built in parallel with M4 and may not exist
yet in this checkout (SPEC.md section 0.8 build order: M4 lands before M5/M6).
``run_panel`` imports their NORMATIVE public functions by name, exactly as
specified, but only at the point inside it where they are actually needed --
so every test here that only exercises M4's own responsibility (plan
construction, cost arithmetic, the on-disk cache, run-id sensitivity) runs
today regardless of whether M5/M6 exist. The two tests that need a full
``run_panel`` call through to an assembled ``PanelResult`` skip cleanly (not
fail, not falsely pass) via ``pytest.importorskip`` when those modules are
absent, and start running for real the moment they land -- no change needed
here.
"""
from __future__ import annotations

import logging
import math

import pytest

from conftest import FIXTURES, fixture_effects_path, fixture_text
from thousand_readers.backends.embeddings import HashingEmbedder
from thousand_readers.backends.simulated import SimulatedBackend
from thousand_readers.document import document_from_text, load_document
from thousand_readers.panel.cache import ReadCache, run_id_for
from thousand_readers.panel.cost import estimate_cost
from thousand_readers.panel.grid import GridTooLargeError, build_read_plan
from thousand_readers.personas import sample_personas
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    Document,
    GridConfig,
    GroundTruth,
    Read,
    ReadKey,
    StatsConfig,
    TrueSentenceEffect,
    read_seed,
)

_STATS_MODULE = "thousand_readers.stats.effects"
_OBJECTIONS_MODULE = "thousand_readers.objections.pipeline"


def _cover_letter_document() -> Document:
    return load_document(FIXTURES / "cover_letter.txt", document_id="cover_letter")


def _two_sentence_document() -> Document:
    return document_from_text("Alpha beta gamma. Delta epsilon zeta.", document_id="tiny")


def _tiny_ground_truth(document: Document) -> GroundTruth:
    return GroundTruth(
        document_id=document.id,
        text_sha256=document.text_sha256,
        scale_note="hand-built for M4 scheduler tests; effect values are irrelevant here",
        sentences=tuple(
            TrueSentenceEffect(index=s.index, text=s.text, effect=0.0, tag=None, note="")
            for s in document.sentences
        ),
    )


def _make_read(persona_id: str, variant_id: str, repeat: int, seed_base: int = 0) -> Read:
    key = ReadKey(persona_id, variant_id, repeat)
    return Read(
        key=key,
        scores={"clarity": 4, "credibility": 5, "interest": 3, "intent_to_act": 4},
        objection="Felt slightly long.",
        seed=read_seed(seed_base, variant_id, repeat),
        model="simulated",
        latency_s=0.0,
    )


class _CountingBackend:
    """Wraps a real backend and counts ``.read()`` calls, for asserting the
    scheduler makes exactly the calls it should and no more."""

    def __init__(self, inner: SimulatedBackend) -> None:
        self._inner = inner
        self.read_calls = 0

    @property
    def name(self) -> str:
        return self._inner.name

    def read(self, persona, variant, rubric, key, seed):  # type: ignore[no-untyped-def]
        self.read_calls += 1
        return self._inner.read(persona, variant, rubric, key, seed)

    def label_objection_clusters(self, exemplar_groups, seed):  # type: ignore[no-untyped-def]
        return self._inner.label_objection_clusters(exemplar_groups, seed)


# ---------------------------------------------------------------------------
# 1. plan size, order, and seeds
# ---------------------------------------------------------------------------


def test_plan_size_order_and_seeds() -> None:
    document = _cover_letter_document()  # 18 sentences
    personas = sample_personas(4, panel_seed=5001)
    grid = GridConfig()  # defaults: baseline_repeats=6, ablated_repeats=2, max_sentences=25

    entries, dropped = build_read_plan(document, personas, grid)

    assert dropped == ()
    assert len(entries) == 4 * (6 + 18 * 2)

    per_persona = 6 + 18 * 2
    for p_idx, persona in enumerate(personas):
        chunk = entries[p_idx * per_persona : (p_idx + 1) * per_persona]
        assert len(chunk) == per_persona
        assert all(e.persona.id == persona.id for e in chunk)

        baselines = chunk[:6]
        assert all(e.key.variant_id == "baseline" for e in baselines)
        assert [e.key.repeat_index for e in baselines] == list(range(6))

        ablations = chunk[6:]
        expected_variant_order = [
            f"ablate_{i:03d}" for i in range(18) for _ in range(2)
        ]
        assert [e.key.variant_id for e in ablations] == expected_variant_order
        for sentence_i in range(18):
            pair = ablations[sentence_i * 2 : sentence_i * 2 + 2]
            assert [e.key.repeat_index for e in pair] == [0, 1]

    for entry in entries:
        expected_seed = read_seed(entry.persona.seed, entry.key.variant_id, entry.key.repeat_index)
        assert entry.seed == expected_seed

    assert len({e.key for e in entries}) == len(entries)


# ---------------------------------------------------------------------------
# 2. truncation is loud, never silent
# ---------------------------------------------------------------------------


def test_truncation_is_loud(caplog: pytest.LogCaptureFixture, tmp_path) -> None:
    document = _cover_letter_document()  # 18 sentences
    personas = sample_personas(3, panel_seed=42)
    grid = GridConfig(max_sentences=10)

    with pytest.raises(GridTooLargeError) as exc_info:
        build_read_plan(document, personas, grid, allow_truncate=False)
    message = str(exc_info.value)
    assert "18" in message and "10" in message and "allow_truncate" in message

    with caplog.at_level(logging.WARNING, logger="thousand_readers.panel"):
        entries, dropped = build_read_plan(document, personas, grid, allow_truncate=True)
    assert dropped == tuple(range(10, 18))
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, "truncation must log a WARNING"
    assert "10" in warnings[-1].getMessage()
    for i in dropped:
        assert str(i) in warnings[-1].getMessage()
    # nothing beyond sentence 10 was scheduled
    assert all(
        e.key.variant_id == "baseline" or int(e.key.variant_id.split("_")[1]) < 10
        for e in entries
    )

    pytest.importorskip(_STATS_MODULE, reason="M5 stats not yet implemented")
    pytest.importorskip(_OBJECTIONS_MODULE, reason="M6 objections not yet implemented")
    from thousand_readers.panel.runner import run_panel

    document2 = _two_sentence_document()  # 2 sentences
    ground_truth = _tiny_ground_truth(document2)
    tiny_personas = sample_personas(3, panel_seed=7)
    tiny_grid = GridConfig(
        n_personas=3, max_sentences=1, ablated_repeats=1, baseline_repeats=2, panel_seed=7
    )
    stats = StatsConfig(bootstrap_n=100, stats_seed=1)
    backend = SimulatedBackend(ground_truth)
    embedder = HashingEmbedder()

    result = run_panel(
        document2, tiny_personas, backend, embedder, tiny_grid, stats,
        cache_root=tmp_path, allow_truncate=True,
    )
    assert result.manifest.dropped_sentence_indices == (1,)


# ---------------------------------------------------------------------------
# 3. cost estimator arithmetic
# ---------------------------------------------------------------------------


def test_cost_estimate_arithmetic() -> None:
    document = _cover_letter_document()
    grid = GridConfig()

    est = estimate_cost(document, grid, latency_s_per_call=2.5, concurrency=2)
    assert est.n_calls == grid.total_reads(document.n_sentences) + 1
    assert est.est_wall_clock_s == math.ceil(est.n_calls / 2) * 2.5

    a = "latency" in est.assumptions.lower()
    b = "concurrency" in est.assumptions.lower()
    c = "prefix" in est.assumptions.lower() or "cache" in est.assumptions.lower()
    assert a and b and c

    # doubling ablated_repeats doubles only the ablated share
    grid_a = GridConfig(n_personas=8, baseline_repeats=6, ablated_repeats=2, max_sentences=25)
    grid_b = GridConfig(n_personas=8, baseline_repeats=6, ablated_repeats=4, max_sentences=25)
    est_a = estimate_cost(document, grid_a)
    est_b = estimate_cost(document, grid_b)
    reads_a = est_a.n_calls - 1
    reads_b = est_b.n_calls - 1
    baseline_component = grid_a.n_personas * grid_a.baseline_repeats
    ablated_a = reads_a - baseline_component
    ablated_b = reads_b - baseline_component
    assert ablated_b == 2 * ablated_a
    assert reads_b - reads_a == ablated_a  # baseline share untouched

    # the pinned shipped-grid number from SPEC.md section 13
    synth_text = " ".join(f"Sentence number {i} here." for i in range(25))
    synth_doc = document_from_text(synth_text, document_id="synth25")
    assert synth_doc.n_sentences == 25
    est_shipped = estimate_cost(synth_doc, GridConfig(n_personas=32, max_sentences=25))
    assert est_shipped.n_calls == 1793


# ---------------------------------------------------------------------------
# 4. cache roundtrip and torn-line tolerance
# ---------------------------------------------------------------------------


def test_cache_roundtrip_and_torn_line(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    cache = ReadCache(tmp_path, "run-abc")
    reads = [_make_read("p00", "baseline", r, seed_base=1) for r in range(5)]
    for r in reads:
        cache.append(r)

    loaded = cache.load()
    assert loaded == {r.key: r for r in reads}

    # simulate a process dying mid-append: a half-written JSON line, no trailing newline
    reads_path = cache.dir / "reads.jsonl"
    with open(reads_path, "a", encoding="utf-8") as f:
        f.write('{"key": {"persona_id": "p00", "variant_id": "baseline"')  # torn, no closing

    with caplog.at_level(logging.WARNING, logger="thousand_readers.panel"):
        reloaded = cache.load()
    assert reloaded == {r.key: r for r in reads}
    assert len(reloaded) == 5
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# ---------------------------------------------------------------------------
# 5. resume makes only the missing calls
# ---------------------------------------------------------------------------


def test_resume_makes_only_missing_calls(tmp_path) -> None:
    pytest.importorskip(_STATS_MODULE, reason="M5 stats not yet implemented")
    pytest.importorskip(_OBJECTIONS_MODULE, reason="M6 objections not yet implemented")
    from thousand_readers.panel.runner import run_panel

    document = _two_sentence_document()
    ground_truth = _tiny_ground_truth(document)
    personas = sample_personas(3, panel_seed=99)
    grid = GridConfig(
        n_personas=3, baseline_repeats=2, ablated_repeats=1, max_sentences=25, panel_seed=99
    )
    stats = StatsConfig(bootstrap_n=100, stats_seed=3)
    embedder = HashingEmbedder()

    def _stable(result) -> dict:  # type: ignore[no-untyped-def]
        d = result.to_dict()
        manifest = dict(d["manifest"])
        for field_name in ("started_at", "duration_s", "n_calls_made", "n_cache_hits"):
            manifest.pop(field_name, None)
        d["manifest"] = manifest
        return d

    backend1 = _CountingBackend(SimulatedBackend(ground_truth))
    result1 = run_panel(document, personas, backend1, embedder, grid, stats, cache_root=tmp_path)
    total_reads = grid.total_reads(document.n_sentences)
    assert total_reads == 3 * (2 + 2 * 1)
    assert backend1.read_calls == total_reads

    run_id = run_id_for(document, backend1.name, grid)
    cache = ReadCache(tmp_path, run_id)
    reads_path = cache.dir / "reads.jsonl"
    lines = reads_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == total_reads
    remaining, removed = lines[:-4], lines[-4:]
    assert len(removed) == 4
    reads_path.write_text("\n".join(remaining) + "\n", encoding="utf-8")

    backend2 = _CountingBackend(SimulatedBackend(ground_truth))
    result2 = run_panel(document, personas, backend2, embedder, grid, stats, cache_root=tmp_path)
    assert backend2.read_calls == 4
    assert _stable(result1) == _stable(result2)

    backend3 = _CountingBackend(SimulatedBackend(ground_truth))
    result3 = run_panel(document, personas, backend3, embedder, grid, stats, cache_root=tmp_path)
    assert backend3.read_calls == 0
    assert _stable(result1) == _stable(result3)


# ---------------------------------------------------------------------------
# 6. run_id sensitivity
# ---------------------------------------------------------------------------


def test_run_id_sensitivity() -> None:
    document = _cover_letter_document()
    grid = GridConfig()

    base_id = run_id_for(document, "simulated", grid)
    assert run_id_for(document, "simulated", grid) == base_id  # stable

    other_text_doc = document_from_text(
        fixture_text("cover_letter") + " ", document_id="cover_letter"
    )
    assert run_id_for(other_text_doc, "simulated", grid) != base_id

    assert run_id_for(document, "ollama:llama3", grid) != base_id

    for changed_grid in (
        GridConfig(n_personas=grid.n_personas + 1),
        GridConfig(ablated_repeats=grid.ablated_repeats + 1),
        GridConfig(baseline_repeats=grid.baseline_repeats + 1),
        GridConfig(max_sentences=grid.max_sentences + 1),
        GridConfig(panel_seed=grid.panel_seed + 1),
    ):
        assert run_id_for(document, "simulated", changed_grid) != base_id
