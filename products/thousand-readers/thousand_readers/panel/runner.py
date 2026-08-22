"""M4: executes a read plan against a backend with bounded concurrency, an
on-disk resumable cache, and progress reporting; assembles the final
``PanelResult``.

WHAT THIS MODULE OWNS, AND WHAT IT DOES NOT
=============================================
``run_panel`` is the only place the eight modules of this product meet. Its
own job -- and the part every test in this file can exercise without any
other module existing yet -- is entirely mechanical: build the plan (M4
``grid``), find out what is already cached (M4 ``cache``), execute exactly the
missing reads with bounded concurrency, append each one to the cache the
moment it completes, and report progress. None of that requires knowing what
a z-score or a cluster is.

The analysis step -- turning a pile of ``Read``s into baselines, per-sentence
effects, a reliability statistic and objection clusters -- is M5's and M6's
job (SPEC.md M4 "Runner behavior" step 5), and this module calls their
NORMATIVE public functions to do it, by name, exactly as specified. Those
imports are deliberately placed inside ``run_panel`` rather than at module
top level: M1-M4 build and land before M5-M6 do (SPEC.md section 0.8), so a
top-level `import` here would make ``thousand_readers.panel`` -- and every M4
test that has nothing to do with statistics -- fail to import for a reason
that has nothing to do with M4. A local import inside the one function that
actually needs the analysis stage keeps that dependency exactly where it
belongs (at the point of use) without weakening what gets computed once M5/M6
exist: this is the identical call graph a top-level import would produce, not
a smaller one.

WHY A FAILED READ DOES NOT LOSE COMPLETED WORK
=================================================
Every read that succeeds is appended to the cache immediately, under a lock,
before the next one starts. If a later read then raises ``BackendError`` (a
real backend timing out, refusing, or returning malformed output), the
executor is allowed to drain -- every read already in flight either succeeds
(and is cached) or fails (and is recorded) -- and only then does this
function raise, wrapped with the counts so far. The cache on disk at that
point is exactly the reads that succeeded; nothing is rolled back. That is
what makes ``resume`` (M8) correct by construction: it does not need special
"partial run" handling, it just builds the same plan again and finds fewer
misses.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from thousand_readers.backends.base import BackendError
from thousand_readers.document.variants import removed_text
from thousand_readers.panel.cache import ReadCache, run_id_for
from thousand_readers.panel.grid import PlanEntry, build_read_plan
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    Document,
    EmbeddingBackend,
    GridConfig,
    LlmBackend,
    PanelResult,
    Persona,
    Read,
    Reliability,
    RunManifest,
    StatsConfig,
    stable_seed,
)

logger = logging.getLogger("thousand_readers.panel")

__all__ = ["run_panel"]


def _guard_variants(document: Document, entries: Sequence[PlanEntry]) -> None:
    """Run M2's ``removed_text`` guard once per distinct variant in the plan.

    ``removed_text`` re-derives what was removed from the two texts and checks
    it against the recorded sentence, independent of what ``variant.ablated_index``
    merely claims. Running it once per key (not once per read) keeps this
    O(sentences) instead of O(reads) without skipping any variant -- every
    distinct variant that will actually be sent to the backend is checked
    before any call is made.
    """
    checked: set[str] = set()
    for entry in entries:
        vid = entry.variant.variant_id
        if vid in checked:
            continue
        checked.add(vid)
        if not entry.variant.is_baseline:
            removed_text(document, entry.variant)


def run_panel(
    document: Document,
    personas: Sequence[Persona],
    backend: LlmBackend,
    embedder: EmbeddingBackend,
    grid: GridConfig,
    stats: StatsConfig,
    cache_root: Path,
    max_workers: int = 2,
    progress: Callable[[int, int, int], None] | None = None,
    allow_truncate: bool = False,
) -> PanelResult:
    """Run (or resume) a full panel and return the assembled ``PanelResult``.

    ``progress(done, total, cache_hits)`` is called once per cache hit at the
    start (so a resumed run's progress bar starts already partway there) and
    once after every newly-executed read completes. ``total`` and
    ``cache_hits`` are constant across all calls within one invocation;
    ``done`` increases monotonically to ``total``.
    """
    started_monotonic = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()

    # The run's cache identity (run_id_for) is derived from the GRID, but the
    # reads actually executed come from the PERSONAS sequence. If the two
    # disagree, a cache directory whose id says "32 personas" would hold a
    # 3-persona run, and a later resume with a matching panel would silently
    # mix grids. Loud failure here is what keeps resume trustworthy.
    if len(personas) != grid.n_personas:
        raise ValueError(
            f"run_panel got {len(personas)} personas but grid.n_personas="
            f"{grid.n_personas}; the grid describes the run (and names its cache), so "
            "the two must match exactly. Sample the panel with "
            "sample_personas(grid.n_personas, grid.panel_seed) or fix the grid."
        )

    entries, dropped = build_read_plan(document, personas, grid, allow_truncate=allow_truncate)
    _guard_variants(document, entries)

    run_id = run_id_for(document, backend.name, grid)
    cache = ReadCache(cache_root, run_id)
    cached = cache.load()

    total = len(entries)
    misses = [e for e in entries if e.key not in cached]
    n_cache_hits = total - len(misses)

    done = 0
    if progress is not None:
        for _ in range(n_cache_hits):
            done += 1
            progress(done, total, n_cache_hits)

    lock = threading.Lock()
    errors: list[BackendError] = []

    def _execute(entry: PlanEntry) -> None:
        nonlocal done
        try:
            read = backend.read(entry.persona, entry.variant, DEFAULT_RUBRIC, entry.key, entry.seed)
        except BackendError as exc:
            with lock:
                errors.append(exc)
            return
        if read.key != entry.key:
            protocol_error = BackendError(
                f"backend {backend.name!r} returned a Read keyed "
                f"{read.key.as_string()!r} for the requested key "
                f"{entry.key.as_string()!r} -- protocol violation"
            )
            with lock:
                errors.append(protocol_error)
            return
        cache.append(read)
        with lock:
            done += 1
            if progress is not None:
                progress(done, total, n_cache_hits)

    if misses:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_execute, entry) for entry in misses]
            for future in as_completed(futures):
                future.result()  # re-raise anything _execute itself let escape

    n_calls_made_reads = done - n_cache_hits

    if errors:
        raise BackendError(
            f"panel run for document {document.id!r} failed after {len(errors)} read "
            f"error(s) out of {len(misses)} attempted ({n_calls_made_reads} new reads "
            f"succeeded, {n_cache_hits} were already cached, {total} planned in total). "
            f"Completed reads are preserved in {cache.dir} -- run 'resume' to continue "
            f"from here without repeating them. First error: {errors[0]}"
        ) from errors[0]

    reads_by_key = cache.load()
    missing_keys = [e.key for e in entries if e.key not in reads_by_key]
    if missing_keys:
        raise BackendError(
            f"panel run for document {document.id!r}: {len(missing_keys)} planned reads "
            f"are missing from the cache after a run that reported no errors (first: "
            f"{missing_keys[0].as_string()!r}); this is an internal scheduling bug, not "
            "a backend failure."
        )
    reads: tuple[Read, ...] = tuple(reads_by_key[e.key] for e in entries)

    # See the module docstring for why these imports live here rather than at
    # module top level.
    from thousand_readers.objections.pipeline import cluster_objections
    from thousand_readers.stats.baselines import compute_baselines
    from thousand_readers.stats.effects import estimate_effects, persona_sentence_matrix
    from thousand_readers.stats.reliability import split_half_reliability

    rubric = DEFAULT_RUBRIC
    baselines_by_persona = compute_baselines(reads, rubric, stats)
    matrix, counts, _persona_ids, sentence_indices = persona_sentence_matrix(
        reads, baselines_by_persona, rubric
    )
    sentence_texts = tuple(document.sentences[i].text for i in sentence_indices)
    effects = estimate_effects(matrix, counts, sentence_indices, sentence_texts, stats)

    # M5's split_half_reliability requires >= 4 personas and >= 3 measured
    # sentences (two half-panels of >= 2 personas, correlated over a sentence
    # profile of >= 3 points) and raises below that -- correctly, for direct
    # callers. A grid this small is still a legal run (the SPEC's own tiny-grid
    # tests use 3 personas over 1-2 sentences), so the runner does not die: it
    # reports reliability 0.0 with a method string that says, in plain language,
    # that the statistic was NOT estimable at this panel size. 0.0 lands in the
    # report's "unstable: increase repeats or panel size" band, which is exactly
    # the honest message for a panel too small to check its own stability.
    n_matrix_personas, n_matrix_sentences = matrix.shape
    if n_matrix_personas >= 4 and n_matrix_sentences >= 3:
        reliability = split_half_reliability(matrix, stats)
    else:
        logger.warning(
            "panel too small for split-half reliability (%d personas, %d measured "
            "sentences; needs >= 4 and >= 3): reporting reliability 0.0 (unstable band), "
            "not an estimate",
            n_matrix_personas,
            n_matrix_sentences,
        )
        reliability = Reliability(
            split_half_r=0.0,
            spearman_brown=0.0,
            n_splits=1,
            method=(
                "Not estimated: split-half reliability needs at least 4 personas and 3 "
                "measured sentences to correlate two half-panel sentence profiles; this "
                f"run has {n_matrix_personas} persona(s) and {n_matrix_sentences} measured "
                "sentence(s). Reported as 0.0 -- the unstable band -- because a panel this "
                "small cannot demonstrate its own stability."
            ),
        )

    # The label call is this run's one piece of free-text model interpretation
    # (SPEC.md section 13); seeding it from both the panel and the stats seed
    # keeps it deterministic and stable across resumes of the identical run
    # without colliding with any per-read seed (a different stable_seed label).
    cluster_seed = stable_seed("objections", grid.panel_seed, stats.stats_seed)
    clusters = cluster_objections(reads, embedder, backend, cluster_seed, k_max=8)

    duration_s = time.monotonic() - started_monotonic
    manifest = RunManifest(
        run_id=run_id,
        document_id=document.id,
        document_sha256=document.text_sha256,
        backend_name=backend.name,
        model=backend.name,
        grid=grid,
        stats=stats,
        n_calls_planned=total + 1,  # + the one cluster-labeling call
        n_calls_made=n_calls_made_reads + 1,
        n_cache_hits=n_cache_hits,
        dropped_sentence_indices=dropped,
        started_at=started_at,
        duration_s=duration_s,
    )
    cache.write_manifest(manifest)

    baselines = tuple(baselines_by_persona[p.id] for p in personas)

    result = PanelResult(
        document=document,
        rubric=rubric,
        personas=tuple(personas),
        baselines=baselines,
        effects=effects,
        reliability=reliability,
        objection_clusters=clusters,
        manifest=manifest,
    )
    (cache.dir / "result.json").write_text(result.to_json(), encoding="utf-8")
    return result
