"""Tests for M3 -- retrieval (exhibit_a/retrieve).

Like the M2 tests, these build the store from the *normative* reference
parsers in ``tests/fixtures/make_corpus.py`` -- the same parsers the event ids
in ``ground_truth.json`` were computed from -- rather than from M1, so that
retrieval quality is measured against the golden ids regardless of where the
connectors package is in its own build.

The retrieval-quality tests are the point of this file. The offline embedding
backend is a deterministic lexical vectorizer rather than a trained model, so
these tests assert that it actually ranks related text above unrelated text on
the shared corpus: a backend that returned noise would fail them.
"""
from __future__ import annotations

import json
import subprocess
import sys
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from exhibit_a.retrieve import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_RRF_K,
    HashingNgramEmbedder,
    SentenceTransformerEmbedder,
    VectorIndex,
    build_index,
    expand_windows,
    get_embedding_backend,
    issue_query_text,
    retrieve_candidates,
    rrf_fuse,
)
from exhibit_a.retrieve.index import INDEX_FORMAT_VERSION, _meta_path
from exhibit_a.store import EventStore
from exhibit_a.types import Candidate, EmbeddingBackend, Event, Issue

from tests.corpus_fixture import CorpusFixture
from tests.fixtures.make_corpus import (
    ParsedMsg,
    parse_csv,
    parse_mbox,
    parse_photos,
    parse_whatsapp,
)

PRODUCT_ROOT = Path(__file__).resolve().parents[1]

# The four short, context-dependent relevant messages. Retrieval scores a
# message on its own words, so these are not expected to surface on their own;
# the thread window is what makes them reachable.
SHORT_MESSAGE_AGAIN = "ev_1e22e77ba16f9267"


def _parsed_to_event(pm: ParsedMsg) -> Event:
    return Event.create(
        source_kind=pm.source_kind,
        source_file=pm.source_file,
        source_row_ref=pm.source_row_ref,
        thread_id=pm.thread_id,
        sender=pm.sender,
        sender_is_user=pm.is_me,
        timestamp=pm.ts,
        body=pm.body,
    )


@pytest.fixture(scope="module")
def store(corpus: CorpusFixture) -> EventStore:
    """The whole corpus in one in-memory store, built once for this module."""
    parsed: list[ParsedMsg] = []
    parsed += parse_whatsapp(
        corpus.wa_landlord_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    parsed += parse_whatsapp(
        corpus.wa_family_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
    )
    parsed += parse_mbox(corpus.mbox_path, self_addrs=frozenset({corpus.self_email}))
    parsed += parse_csv(corpus.csv_path)
    parsed += parse_photos(corpus.photos_dir, self_name=corpus.self_name)
    st = EventStore(":memory:")
    st.migrate()
    st.insert_events(_parsed_to_event(pm) for pm in parsed)
    assert st.count() == corpus.total_events
    yield st
    st.close()


@pytest.fixture(scope="module")
def index(store: EventStore) -> VectorIndex:
    return build_index(HashingNgramEmbedder(), store.all_events())


@pytest.fixture()
def issue(corpus: CorpusFixture) -> Issue:
    return Issue(description=corpus.issue_description, name="mold")


def _nonshort_relevant(corpus: CorpusFixture) -> frozenset[str]:
    """The 39 relevant events retrieval is expected to find by itself."""
    return corpus.relevant_ids - corpus.short_relevant_ids


# ---------------------------------------------------------------------------
# SPEC test 1 -- the offline embedder is a real vectorizer
# ---------------------------------------------------------------------------


def test_offline_embedder_properties() -> None:
    a = HashingNgramEmbedder()
    b = HashingNgramEmbedder()
    assert a.name == "hashing-ngram-v1-d512"
    assert a.dim == 512
    assert a.deterministic is True
    assert isinstance(a, EmbeddingBackend)

    texts = [
        "black mold on the ceiling",
        "mold on the bathroom ceiling",
        "dinner at Lucia's on Friday",
        "",
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        m1 = a.embed(texts)
        m2 = b.embed(texts)

    # Same config, different instance -> bit-identical matrices.
    assert np.array_equal(m1, m2)
    assert m1.dtype == np.float32
    assert m1.shape == (4, 512)

    # Rows are L2-normalized, except the empty text which is an honest zero.
    norms = np.linalg.norm(m1, axis=1)
    assert np.allclose(norms[:3], 1.0, atol=1e-6)
    assert norms[3] == 0.0
    assert not m1[3].any()

    similar = float(m1[0] @ m1[1])
    unrelated = float(m1[0] @ m1[2])
    assert similar > 0.35, f"related pair scored only {similar:.3f}"
    assert unrelated < similar, (
        f"unrelated text scored {unrelated:.3f}, related pair {similar:.3f}"
    )

    # A different configuration is a different vector space, and says so.
    assert HashingNgramEmbedder(dim=256).name == "hashing-ngram-v1-d256"


def test_offline_embedder_is_deterministic_across_processes() -> None:
    """No Python hash() anywhere: results must not move with PYTHONHASHSEED.

    An exhibit built today and re-derived next year has to select the same
    messages, so the vectorizer cannot depend on per-process hash salt.
    """
    code = (
        "import hashlib, sys;"
        "sys.path.insert(0, %r);"
        "from exhibit_a.retrieve import HashingNgramEmbedder;"
        "m = HashingNgramEmbedder().embed(['black mold in unit 4B', 'again?']);"
        "print(hashlib.sha256(m.tobytes()).hexdigest())" % str(PRODUCT_ROOT)
    )
    digests = set()
    for seed in ("0", "12345"):
        out = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin:/bin"},
        )
        digests.add(out.stdout.strip())
    assert len(digests) == 1, f"embedding changed with PYTHONHASHSEED: {digests}"


def test_offline_embedder_ranks_related_text_above_unrelated(
    store: EventStore, corpus: CorpusFixture
) -> None:
    """The vectorizer carries real signal on the corpus, not noise.

    Vector search alone, with no BM25 help, must pull far more ground-truth
    relevant events into its top 300 than the 5.8 a uniform random draw of 300
    from 2,026 events would be expected to return.
    """
    idx = build_index(HashingNgramEmbedder(), store.all_events())
    hits = {eid for eid, _ in idx.search(corpus.issue_description, limit=300)}
    found = len(hits & _nonshort_relevant(corpus))
    # Drawing 300 of 2,026 events at random would return about 5.8 of the 39
    # (hypergeometric mean, standard deviation about 2.0). Three times that is
    # roughly five standard deviations above chance: a backend emitting random
    # or near-random vectors cannot clear this bar, and the assertion is
    # therefore a real statement about the vectorizer rather than a formality.
    chance = 300 / store.count() * len(_nonshort_relevant(corpus))
    assert found >= 3 * chance, (
        f"vector-only retrieval found {found} of "
        f"{len(_nonshort_relevant(corpus))} relevant events; a random draw "
        f"would return about {chance:.1f}. The offline backend is not "
        "carrying signal."
    )
    scores = [s for _, s in idx.search(corpus.issue_description, limit=300)]
    assert scores == sorted(scores, reverse=True)
    assert all(s > 0.0 for s in scores)


def test_get_embedding_backend() -> None:
    assert isinstance(get_embedding_backend(), HashingNgramEmbedder)
    assert isinstance(get_embedding_backend("offline"), HashingNgramEmbedder)
    with pytest.raises(ValueError, match="unknown embedding backend"):
        get_embedding_backend("word2vec")


def test_real_backend_is_absent_and_says_so() -> None:
    """No weights in this container: the real backend must fail loudly and
    name the offline stand-in, never silently degrade."""
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        pass
    else:  # pragma: no cover - not this container
        pytest.skip("sentence-transformers is installed here")
    with pytest.raises(RuntimeError) as excinfo:
        SentenceTransformerEmbedder()
    message = str(excinfo.value)
    assert "no model weights" in message
    assert "offline" in message.lower()


def test_embedder_rejects_bad_configuration() -> None:
    with pytest.raises(ValueError):
        HashingNgramEmbedder(dim=0)
    with pytest.raises(ValueError):
        HashingNgramEmbedder(ngram_range=(5, 3))
    with pytest.raises(ValueError):
        HashingNgramEmbedder(ngram_range=(0, 3))


# ---------------------------------------------------------------------------
# SPEC test 2 -- index persistence
# ---------------------------------------------------------------------------


def test_vector_index_roundtrip(
    index: VectorIndex, corpus: CorpusFixture, tmp_path: Path
) -> None:
    before = index.search(corpus.issue_description, limit=50)
    path = tmp_path / "idx.npz"
    index.save(path)
    assert path.exists() and _meta_path(path).exists()

    reloaded = VectorIndex.load(path, HashingNgramEmbedder())
    assert reloaded.event_ids == index.event_ids
    assert np.array_equal(reloaded.matrix, index.matrix)
    assert reloaded.search(corpus.issue_description, limit=50) == before

    meta = json.loads(_meta_path(path).read_text())
    assert meta["backend_name"] == "hashing-ngram-v1-d512"
    assert meta["event_count"] == len(index)
    assert meta["format_version"] == INDEX_FORMAT_VERSION


def test_vector_index_load_refuses_mismatched_backend(
    index: VectorIndex, tmp_path: Path
) -> None:
    path = tmp_path / "idx.npz"
    index.save(path)

    with pytest.raises(ValueError, match="not comparable|different backend"):
        VectorIndex.load(path, HashingNgramEmbedder(dim=256))

    meta_file = _meta_path(path)
    meta = json.loads(meta_file.read_text())
    meta["backend_name"] = "sentence-transformers:all-MiniLM-L6-v2"
    meta_file.write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="was built by embedding backend"):
        VectorIndex.load(path, HashingNgramEmbedder())


def test_vector_index_load_refuses_wrong_format_version(
    index: VectorIndex, tmp_path: Path
) -> None:
    path = tmp_path / "idx.npz"
    index.save(path)
    meta_file = _meta_path(path)
    meta = json.loads(meta_file.read_text())
    meta["format_version"] = INDEX_FORMAT_VERSION + 1
    meta_file.write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="format version"):
        VectorIndex.load(path, HashingNgramEmbedder())


def test_vector_index_path_without_npz_suffix(
    index: VectorIndex, tmp_path: Path
) -> None:
    """numpy appends .npz to a suffix-less path; save and load must agree so
    an index that saved cleanly can always be loaded back."""
    stem = tmp_path / "vectors"
    index.save(stem)
    assert (tmp_path / "vectors.npz").exists()
    assert (tmp_path / "vectors.meta.json").exists()
    reloaded = VectorIndex.load(stem, HashingNgramEmbedder())
    assert reloaded.event_ids == index.event_ids
    assert VectorIndex.load(
        tmp_path / "vectors.npz", HashingNgramEmbedder()
    ).event_ids == index.event_ids


def test_vector_index_file_needs_no_pickle(
    index: VectorIndex, tmp_path: Path
) -> None:
    """Loading an index must never require allow_pickle=True: that would make
    reading a file equivalent to executing it."""
    path = tmp_path / "idx.npz"
    index.save(path)
    with np.load(path, allow_pickle=False) as data:
        assert data["ids"].dtype.kind == "U"
        assert data["matrix"].dtype == np.float32
        assert int(data["format_version"]) == INDEX_FORMAT_VERSION


def test_vector_index_rejects_mismatched_npz_and_meta(
    index: VectorIndex, tmp_path: Path
) -> None:
    """A sidecar from one index paired with the vectors of another is a
    corruption the loader has to catch, not paper over."""
    path = tmp_path / "idx.npz"
    index.save(path)
    with np.load(path, allow_pickle=False) as data:
        payload = {key: data[key] for key in data.files}
    payload["format_version"] = np.array(INDEX_FORMAT_VERSION + 1, dtype=np.int64)
    np.savez(path, **payload)
    with pytest.raises(ValueError, match="does not belong together"):
        VectorIndex.load(path, HashingNgramEmbedder())


def test_vector_index_load_reports_missing_files(
    index: VectorIndex, tmp_path: Path
) -> None:
    path = tmp_path / "idx.npz"
    with pytest.raises(FileNotFoundError, match="vector index not found"):
        VectorIndex.load(path, HashingNgramEmbedder())
    index.save(path)
    _meta_path(path).unlink()
    with pytest.raises(FileNotFoundError, match="metadata not found"):
        VectorIndex.load(path, HashingNgramEmbedder())


def test_vector_index_edge_cases(store: EventStore) -> None:
    empty = VectorIndex(HashingNgramEmbedder())
    assert len(empty) == 0
    assert empty.search("black mold") == []

    idx = build_index(HashingNgramEmbedder(), store.all_events())
    assert idx.search("black mold", limit=0) == []
    # A query with no extractable features is not an error.
    assert idx.search("") == []
    assert idx.search("    ") == []
    with pytest.raises(ValueError, match="limit must be >= 0"):
        idx.search("mold", limit=-1)

    # Rows are held in ascending event-id order so ties are deterministic.
    assert list(idx.event_ids) == sorted(idx.event_ids)

    events = list(store.all_events())[:5]
    with pytest.raises(ValueError, match="duplicate event id"):
        VectorIndex(HashingNgramEmbedder()).build(events + events[:1])


# ---------------------------------------------------------------------------
# SPEC test 3 -- fusion arithmetic
# ---------------------------------------------------------------------------


def test_rrf_fusion_math() -> None:
    bm25 = [("top_both", 12.0), ("mid_bm25", 8.0), ("low_both", 3.0)]
    vector = [("top_both", 0.91), ("only_vector", 0.44), ("low_both", 0.10)]

    fused = rrf_fuse([bm25, vector], k=DEFAULT_RRF_K)
    by_id = {c.event_id: c for c in fused}

    # Ranked 1st + 1st beats ranked 1st + 3rd.
    assert by_id["top_both"].fused_score > by_id["low_both"].fused_score
    assert by_id["top_both"].rank == 1
    assert by_id["top_both"].fused_score == pytest.approx(2.0 / 61.0)
    assert by_id["low_both"].fused_score == pytest.approx(1 / 63 + 1 / 63)

    # A ranker that did not surface an event contributes None, not 0.0.
    assert by_id["mid_bm25"].bm25_score == 8.0
    assert by_id["mid_bm25"].vector_score is None
    assert by_id["only_vector"].bm25_score is None
    assert by_id["only_vector"].vector_score == 0.44
    assert by_id["top_both"].bm25_score == 12.0
    assert by_id["top_both"].vector_score == 0.91

    # Ranks are 1..n contiguous and monotone in fused score.
    assert [c.rank for c in fused] == list(range(1, len(fused) + 1))
    scores = [c.fused_score for c in fused]
    assert scores == sorted(scores, reverse=True)

    # Equal fused scores order by event id.
    tied = rrf_fuse([[("zebra", 1.0)], [("alpha", 1.0)]])
    assert tied[0].fused_score == pytest.approx(tied[1].fused_score)
    assert [c.event_id for c in tied] == ["alpha", "zebra"]

    # limit truncates; duplicates inside one ranking do not double-count.
    assert len(rrf_fuse([bm25, vector], limit=2)) == 2
    doubled = rrf_fuse([[("a", 1.0), ("a", 0.5), ("b", 0.4)]])
    assert len(doubled) == 2
    assert doubled[0].event_id == "a"
    assert doubled[0].fused_score == pytest.approx(1 / 61)
    assert doubled[0].bm25_score == 1.0

    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []
    with pytest.raises(ValueError):
        rrf_fuse([bm25], k=-1)


def test_rrf_k_damps_single_ranker_confidence() -> None:
    """The justification for k=60, asserted rather than only claimed.

    "solo" is ranked first by one ranker and never returned by the other.
    "agreed" is ranked third by both. With k=60 corroboration wins, which is
    what a pairing of one exact-token ranker and one weak lexical vectorizer
    needs. With k=0 the single-ranker hit wins outright -- that is the
    single-ranker overconfidence the damping constant exists to suppress.
    """
    rankings = [
        [("solo", 1.0), ("filler_a", 0.9), ("agreed", 0.8)],
        [("filler_b", 1.0), ("filler_c", 0.9), ("agreed", 0.8)],
    ]
    at_60 = {c.event_id: c.fused_score for c in rrf_fuse(rankings, k=60)}
    assert at_60["agreed"] > at_60["solo"]
    assert at_60["agreed"] == pytest.approx(2 / 63)
    assert at_60["solo"] == pytest.approx(1 / 61)

    at_0 = {c.event_id: c.fused_score for c in rrf_fuse(rankings, k=0)}
    assert at_0["solo"] > at_0["agreed"]
    assert at_0["solo"] == pytest.approx(1.0)
    assert at_0["agreed"] == pytest.approx(2 / 3)

    # And a very large k flattens the ranking toward a membership vote: the
    # gap between being ranked first and being ranked third all but vanishes.
    at_huge = {c.event_id: c.fused_score for c in rrf_fuse(rankings, k=100_000)}
    assert at_huge["solo"] / at_huge["agreed"] == pytest.approx(0.5, abs=1e-4)


# ---------------------------------------------------------------------------
# SPEC tests 4 and 5 -- retrieval quality on the corpus
# ---------------------------------------------------------------------------


def _incident_coverage(
    candidates: list[Candidate], corpus: CorpusFixture
) -> set[str]:
    found = {c.event_id for c in candidates} & corpus.relevant_ids
    return {corpus.incident_by_event[eid] for eid in found}


def test_retrieval_covers_every_incident(
    store: EventStore, index: VectorIndex, issue: Issue, corpus: CorpusFixture
) -> None:
    candidates = retrieve_candidates(store, index, issue)
    assert len(candidates) == DEFAULT_CANDIDATE_LIMIT
    assert [c.rank for c in candidates] == list(range(1, len(candidates) + 1))
    scores = [c.fused_score for c in candidates]
    assert scores == sorted(scores, reverse=True)

    covered = _incident_coverage(candidates, corpus)
    assert covered == {inc["key"] for inc in corpus.incidents}, (
        f"missed incidents {sorted({i['key'] for i in corpus.incidents} - covered)}"
    )

    # Recall on the 39 relevant events that are long enough for retrieval to
    # score on their own words. The other four are short context-dependent
    # messages ("again?"); the thread window reaches those, not retrieval.
    #
    # The measured figure at the offline backend's 512 buckets is about 0.77.
    # It moves by a few events with any change that re-rolls bucket
    # assignment, because a 512-bucket sketch of a ~16,500-feature vocabulary
    # collides heavily -- that variance is a property of the offline
    # stand-in, not of the retrieval design. If you change the embedder and
    # this fails, measure before assuming the bar is wrong.
    nonshort = _nonshort_relevant(corpus)
    found = {c.event_id for c in candidates} & nonshort
    recall = len(found) / len(nonshort)
    assert recall >= 0.75, (
        f"recall on non-short relevant events was {recall:.3f} "
        f"({len(found)} of {len(nonshort)})"
    )


def test_retrieval_is_deterministic(
    store: EventStore, index: VectorIndex, issue: Issue
) -> None:
    first = retrieve_candidates(store, index, issue)
    second = retrieve_candidates(store, index, issue)
    assert first == second


def test_seed_events_help(
    store: EventStore, index: VectorIndex, corpus: CorpusFixture
) -> None:
    plain = Issue(description=corpus.issue_description, name="mold")
    seeded = Issue(
        description=corpus.issue_description,
        name="mold",
        seed_event_ids=corpus.seed_ids,
    )
    baseline = _incident_coverage(retrieve_candidates(store, index, plain), corpus)
    with_seeds = _incident_coverage(
        retrieve_candidates(store, index, seeded), corpus
    )
    assert len(with_seeds) >= len(baseline)
    assert len(with_seeds) == len(corpus.incidents)

    # The seeds themselves are of course retrieved.
    seeded_ids = {c.event_id for c in retrieve_candidates(store, index, seeded)}
    assert set(corpus.seed_ids) <= seeded_ids


def test_issue_query_text_uses_verbatim_seed_bodies(
    store: EventStore, corpus: CorpusFixture
) -> None:
    seeded = Issue(
        description=corpus.issue_description,
        name="mold",
        seed_event_ids=corpus.seed_ids,
    )
    text = issue_query_text(seeded, store)
    assert text.startswith(corpus.issue_description.strip())
    for eid in corpus.seed_ids:
        body = store.get_event(eid).body.strip()
        assert body in text, f"seed {eid} body was not copied verbatim"

    plain = Issue(description=corpus.issue_description, name="mold")
    assert issue_query_text(plain, store) == corpus.issue_description.strip()

    missing = Issue(
        description=corpus.issue_description,
        name="mold",
        seed_event_ids=("ev_doesnotexist00",),
    )
    with pytest.raises(ValueError, match="seed event ids not present"):
        issue_query_text(missing, store)


def test_plain_words_never_produce_an_fts5_syntax_error(
    store: EventStore, index: VectorIndex
) -> None:
    """People describe their dispute in sentences, and sentences contain the
    characters FTS5 treats as operators. Every one of these must search, not
    raise."""
    descriptions = [
        'He said "the mold is fine" and left',
        "mold OR mildew NOT the dishwasher AND the ceiling",
        "NEAR(mold ceiling, 5) body:mold ^mold mold*",
        "(mold) - {ceiling} [Unit 4B] 100% of the wall",
        'she replied " and never closed the quote',
        "moho negro en el bano -- ceiling, 4B",
        "'; DROP TABLE events; --",
        "* ? ! ...",
        "mold " * 400,
    ]
    for description in descriptions:
        got = retrieve_candidates(
            store, index, Issue(description=description, name="q"), limit=25
        )
        assert isinstance(got, list)
        assert len(got) <= 25
        assert [c.rank for c in got] == list(range(1, len(got) + 1))


def test_retrieval_respects_issue_date_bounds(
    store: EventStore, index: VectorIndex, corpus: CorpusFixture
) -> None:
    eastern = timezone(timedelta(hours=-4))
    start = datetime(2024, 9, 1, tzinfo=eastern)
    end = datetime(2024, 12, 31, 23, 59, tzinfo=eastern)
    bounded = Issue(
        description=corpus.issue_description,
        name="mold",
        date_start=start,
        date_end=end,
    )
    candidates = retrieve_candidates(store, index, bounded)
    assert candidates, "date-bounded retrieval returned nothing"
    assert [c.rank for c in candidates] == list(range(1, len(candidates) + 1))
    events = {
        ev.id: ev for ev in store.get_events([c.event_id for c in candidates])
    }
    assert len(events) == len(candidates)
    for candidate in candidates:
        assert start <= events[candidate.event_id].timestamp <= end

    unbounded_ids = {
        c.event_id
        for c in retrieve_candidates(
            store, index, Issue(description=corpus.issue_description, name="mold")
        )
    }
    in_window = {
        c.event_id
        for c in candidates
        if start <= events[c.event_id].timestamp <= end
    }
    assert in_window - unbounded_ids, (
        "date bounds should surface in-window candidates that the unbounded "
        "top-300 did not reach"
    )


def test_date_bounded_retrieval_matches_a_full_scan(
    store: EventStore, index: VectorIndex, corpus: CorpusFixture
) -> None:
    """The bounded path stops fetching once it has filled `limit`, instead of
    hydrating every fused id to read one timestamp each. Because the fused
    list is already ranked, stopping early must be exactly equivalent to
    filtering the whole thing -- assert that rather than assume it."""
    eastern = timezone(timedelta(hours=-4))
    windows = [
        (datetime(2024, 9, 1, tzinfo=eastern), datetime(2024, 12, 31, tzinfo=eastern)),
        (datetime(2024, 4, 1, tzinfo=eastern), datetime(2024, 4, 30, tzinfo=eastern)),
        (None, datetime(2023, 1, 1, tzinfo=eastern)),
        (datetime(2025, 1, 1, tzinfo=eastern), None),
    ]
    for start, end in windows:
        bounded = Issue(
            description=corpus.issue_description,
            name="mold",
            date_start=start,
            date_end=end,
        )
        got = retrieve_candidates(store, index, bounded)

        query = issue_query_text(bounded, store)
        depth = max(DEFAULT_CANDIDATE_LIMIT, store.count())
        fused = rrf_fuse(
            [store.search_bm25(query, limit=depth), index.search(query, limit=depth)],
            k=DEFAULT_RRF_K,
        )
        events = {
            ev.id: ev for ev in store.get_events([c.event_id for c in fused])
        }
        expected_ids = [
            c.event_id
            for c in fused
            if (start is None or events[c.event_id].timestamp >= start)
            and (end is None or events[c.event_id].timestamp <= end)
        ][:DEFAULT_CANDIDATE_LIMIT]
        assert [c.event_id for c in got] == expected_ids, (
            f"early-stopping filter diverged for window {start}..{end}"
        )


def test_retrieve_candidates_limit_zero(
    store: EventStore, index: VectorIndex, issue: Issue
) -> None:
    assert retrieve_candidates(store, index, issue, limit=0) == []
    with pytest.raises(ValueError, match="limit must be >= 0"):
        retrieve_candidates(store, index, issue, limit=-1)


# ---------------------------------------------------------------------------
# SPEC test 6 -- thread windows
# ---------------------------------------------------------------------------


def test_windows_carry_context(
    store: EventStore, index: VectorIndex, issue: Issue
) -> None:
    candidates = retrieve_candidates(store, index, issue, limit=60)
    windows = expand_windows(store, candidates)
    assert len(windows) == len(candidates)
    assert [w.focus.id for w in windows] == [c.event_id for c in candidates]

    checked = 0
    for window in windows:
        ordered = window.events_in_order()
        assert all(
            ev.thread_id == window.focus.thread_id for ev in ordered
        ), "a window mixed threads"
        times = [ev.timestamp for ev in ordered]
        assert times == sorted(times), "window events are not chronological"
        assert window.focus.id in {ev.id for ev in ordered}
        assert len(window.before) <= 3 and len(window.after) <= 3
        if window.focus.thread_id == "whatsapp:landlord-dale":
            checked += 1
    assert checked > 0, "no landlord-thread candidate was retrieved"


def test_windows_recover_short_context_dependent_messages(
    store: EventStore, index: VectorIndex, issue: Issue, corpus: CorpusFixture
) -> None:
    """The load-bearing result for the whole design.

    An eight-word message shares no wording with an issue description, so
    retrieval alone mostly misses "again?", "it's back.", "any update?" and
    "still nothing". Their windows are what make them reachable -- and what
    make them judgeable at all.
    """
    candidates = retrieve_candidates(store, index, issue)
    retrieved = {c.event_id for c in candidates}
    directly = corpus.short_relevant_ids & retrieved

    visible: set[str] = set()
    for window in expand_windows(store, candidates):
        visible.update(ev.id for ev in window.events_in_order())

    assert corpus.short_relevant_ids <= visible, (
        "thread windows failed to reach "
        f"{sorted(corpus.short_relevant_ids - visible)}"
    )
    assert len(directly) < len(corpus.short_relevant_ids), (
        "retrieval alone reached every short message; this test is no longer "
        "measuring what it claims to measure"
    )


def test_window_around_again_shows_why_it_matters(store: EventStore) -> None:
    """The corpus message "again?" read with its neighbours."""
    window = expand_windows(
        store, [Candidate(SHORT_MESSAGE_AGAIN, None, None, 1.0, 1)]
    )[0]
    assert window.focus.body == "again?"
    bodies = [ev.body for ev in window.events_in_order()]
    assert any("PHOTO-2024-10-03" in b for b in bodies), (
        "the photo sent seconds earlier is missing from the window"
    )
    assert any("I thought this was resolved." == b for b in bodies)
    # Verbatim, from the store: the window copies, it does not describe.
    for ev in window.events_in_order():
        assert ev.verify_content_hash()


def test_window_size_is_configurable(store: EventStore) -> None:
    candidate = Candidate(SHORT_MESSAGE_AGAIN, None, None, 1.0, 1)
    narrow = expand_windows(store, [candidate], before=1, after=1)[0]
    assert (len(narrow.before), len(narrow.after)) == (1, 1)

    wide = expand_windows(store, [candidate], before=8, after=8)[0]
    assert (len(wide.before), len(wide.after)) == (8, 8)
    assert len(wide.events_in_order()) == 17

    none_either_side = expand_windows(store, [candidate], before=0, after=0)[0]
    assert none_either_side.events_in_order() == (none_either_side.focus,)

    # The narrow window is a contiguous slice of the wide one.
    wide_ids = [ev.id for ev in wide.events_in_order()]
    narrow_ids = [ev.id for ev in narrow.events_in_order()]
    start = wide_ids.index(narrow_ids[0])
    assert wide_ids[start:start + len(narrow_ids)] == narrow_ids

    with pytest.raises(ValueError, match="window sizes must be >= 0"):
        expand_windows(store, [candidate], before=-1)


def test_window_time_bound_trims_outward(store: EventStore) -> None:
    """The optional time bound cuts the window at a silence, from the outside
    in, so what remains is still a contiguous slice of the conversation."""
    candidate = Candidate("ev_a882569a39a4e305", None, None, 1.0, 1)  # "still nothing"
    unbounded = expand_windows(store, [candidate])[0]
    assert len(unbounded.before) == 3
    # Its nearest neighbour is 16.6 hours back; the next is two weeks back.
    bounded = expand_windows(store, [candidate], max_gap_hours=72)[0]
    assert len(bounded.before) == 1
    assert bounded.before[0].body.startswith("Hi Dale, it has been two weeks")
    assert bounded.after and all(
        abs((ev.timestamp - bounded.focus.timestamp).total_seconds()) <= 72 * 3600
        for ev in bounded.events_in_order()
        if ev.id != bounded.focus.id
    )

    # Contiguity: the trimmed window is a slice of the untrimmed one.
    unbounded_ids = [ev.id for ev in unbounded.events_in_order()]
    bounded_ids = [ev.id for ev in bounded.events_in_order()]
    start = unbounded_ids.index(bounded_ids[0])
    assert unbounded_ids[start:start + len(bounded_ids)] == bounded_ids

    # A bound wide enough to include everything changes nothing.
    assert expand_windows(store, [candidate], max_gap_hours=10_000)[0] == unbounded
    with pytest.raises(ValueError, match="max_gap_hours must be >= 0"):
        expand_windows(store, [candidate], max_gap_hours=-1)


def test_expand_windows_matches_store_thread_window(
    store: EventStore, index: VectorIndex, issue: Issue
) -> None:
    """expand_windows batches one thread load per thread instead of one per
    candidate. That is only safe if it produces exactly what the store's own
    thread_window produces, so assert it over the whole candidate set -- if M2
    ever changes its window semantics, this fails instead of silently
    diverging."""
    candidates = retrieve_candidates(store, index, issue)
    batched = expand_windows(store, candidates)
    one_by_one = [
        store.thread_window(c.event_id, before=3, after=3) for c in candidates
    ]
    assert batched == one_by_one

    for size in (0, 1, 5):
        assert expand_windows(store, candidates[:20], before=size, after=size) == [
            store.thread_window(c.event_id, before=size, after=size)
            for c in candidates[:20]
        ]


def test_expand_windows_handles_repeated_candidates(store: EventStore) -> None:
    candidate = Candidate(SHORT_MESSAGE_AGAIN, None, None, 1.0, 1)
    twin = Candidate(SHORT_MESSAGE_AGAIN, None, None, 0.5, 2)
    windows = expand_windows(store, [candidate, twin])
    assert len(windows) == 2
    assert windows[0] == windows[1]


def test_expand_windows_reports_a_stale_index(store: EventStore) -> None:
    ghost = Candidate("ev_0000000000000000", None, None, 1.0, 1)
    with pytest.raises(ValueError, match="out of sync"):
        expand_windows(store, [ghost])
    assert expand_windows(store, []) == []


def test_windows_do_not_alter_evidence_text(
    store: EventStore, index: VectorIndex, issue: Issue
) -> None:
    """Rule 1 at this layer: retrieval and windowing copy, never rewrite."""
    candidates = retrieve_candidates(store, index, issue, limit=40)
    for window in expand_windows(store, candidates):
        for ev in window.events_in_order():
            stored = store.get_event(ev.id)
            assert ev.body == stored.body
            assert ev.content_hash == stored.content_hash
            assert ev.verify_content_hash()
