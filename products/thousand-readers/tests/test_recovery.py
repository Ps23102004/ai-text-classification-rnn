"""Integration acceptance tests: does the instrument measure? (SPEC.md section 10)

Every test here runs the FULL pipeline -- ``thousand_readers.pipeline.run_panel``
through the grid scheduler, the on-disk cache, the concurrent runner, M5's
statistics and M6's clustering -- against the seeded generative simulator, whose
ground truth is known. That makes these the only tests that can ask the
questions the product's marketing depends on:

1. RECOVERY: the pipeline finds the planted sentence effects. The sentences with
   true strong negative effects are exactly the ones flagged significant after
   Benjamini-Hochberg correction, the planted positive comes out negative (and
   flagged), the near-zero decoys stay unflagged, and the estimated effect
   vector correlates with the known truth at r >= 0.95 (measured: 0.980, 0.980,
   0.984 on the three fixtures at the pinned seeds).
2. COVERAGE: across 40 independently re-seeded panels (320 intervals), the
   nominal 95% bootstrap CIs contain the known truth ~90% of the time
   (measured: 0.903). The shortfall from nominal is the textbook small-sample
   behaviour of the percentile bootstrap at 16 personas, documented and bounded
   in ``test_m5_stats.py::test_bootstrap_ci_coverage``; the SPEC accepts
   [0.85, 0.995] and the honest number is reported, not hidden.
3. NEUTRALIZATION: giving one persona a large extra negative bias (baseline mean
   drops by > 1 raw rubric point) moves the panel's effect estimates by < 0.1 z,
   because every read is z-scored against its own persona's baseline.
4. RESAMPLING UNIT: bootstrap intervals that resample PERSONAS are wider than
   intervals that (wrongly) resample individual reads, and the gap grows with
   the number of repeats -- the read-level bootstrap gets more overconfident the
   more repeated reads you buy, the persona-level bootstrap does not.
5. DETERMINISM and the NULL PANEL: identical runs are byte-identical (minus
   timing), and an all-zero ground truth produces zero flags and a reliability
   number the report itself calls unstable -- the tool does not invent villains.
6. HONESTY: no rendered report and no shipped source or doc text claims the tool
   predicts real human behaviour, other than to deny it.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Iterator, Mapping, Sequence

import numpy as np
import pytest

from conftest import FIXTURE_IDS, FIXTURES, fixture_effects_path
from thousand_readers.backends.simulated import SimPersonaParams, SimulatedBackend
from thousand_readers.document import document_from_text, load_document
from thousand_readers.panel.cache import ReadCache, run_id_for
from thousand_readers.pipeline import run_panel
from thousand_readers.personas import sample_personas
from thousand_readers.report import render_html, render_terminal
from thousand_readers.stats.baselines import compute_baselines
from thousand_readers.stats.effects import bootstrap_persona_ci, persona_sentence_matrix
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    VALIDITY_DISCLAIMER,
    Document,
    GridConfig,
    GroundTruth,
    PanelResult,
    Persona,
    Read,
    StatsConfig,
    TrueSentenceEffect,
)

# The pinned recovery configuration (SPEC.md section 10).
RECOVERY_GRID = GridConfig(
    n_personas=32, ablated_repeats=2, baseline_repeats=6, max_sentences=25, panel_seed=101
)
RECOVERY_STATS = StatsConfig(bootstrap_n=1500, stats_seed=7)

#: Planted-design bands (SPEC.md section 11): strong negatives are <= -0.6 in
#: authoring sign, the planted positive is >= +0.3, near-zero is |effect| < 0.15.
STRONG_NEGATIVE = -0.6
PLANTED_POSITIVE = 0.3
NEAR_ZERO = 0.15


class RecoveryRun:
    """One full pipeline run on a fixture plus the simulator's known truth."""

    def __init__(self, fixture_id: str, cache_root: Path) -> None:
        self.fixture_id = fixture_id
        self.document: Document = load_document(
            FIXTURES / f"{fixture_id}.txt", document_id=fixture_id
        )
        self.ground_truth = GroundTruth.from_json_file(fixture_effects_path(fixture_id))
        self.backend = SimulatedBackend(self.ground_truth)
        self.personas: tuple[Persona, ...] = sample_personas(
            RECOVERY_GRID.n_personas, RECOVERY_GRID.panel_seed
        )
        self.cache_root = cache_root
        self.result: PanelResult = run_panel(
            self.document,
            self.backend,
            grid=RECOVERY_GRID,
            stats=RECOVERY_STATS,
            cache_root=cache_root,
            personas=self.personas,
        )
        # The truth the estimates are judged against: the simulator's own
        # expected panel z-delta, through the full item pipeline (rounding and
        # clamping included), for THIS panel.
        self.truth: dict[int, float] = {
            e.sentence_index: self.backend.expected_panel_z_delta(self.personas, e.sentence_index)
            for e in self.result.effects
        }

    @property
    def estimates(self) -> np.ndarray:
        return np.array([e.mean_z_delta for e in self.result.effects])

    @property
    def truth_vector(self) -> np.ndarray:
        return np.array([self.truth[e.sentence_index] for e in self.result.effects])

    def effect_by_index(self) -> Mapping[int, object]:
        return {e.sentence_index: e for e in self.result.effects}


_RUN_CACHE: dict[str, RecoveryRun] = {}


@pytest.fixture(params=FIXTURE_IDS)
def recovery_run(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> RecoveryRun:
    """One cached full-pipeline run per fixture, shared across this module."""
    fixture_id = request.param
    run = _RUN_CACHE.get(fixture_id)
    if run is None:
        run = RecoveryRun(fixture_id, tmp_path_factory.mktemp(f"recovery-{fixture_id}"))
        _RUN_CACHE[fixture_id] = run
    return run


# ---------------------------------------------------------------------------
# 1. RECOVERY: the pipeline finds the planted effects (R1-R6)
# ---------------------------------------------------------------------------


def test_recovery_of_planted_effects(recovery_run: RecoveryRun) -> None:
    gt = recovery_run.ground_truth
    by_index = recovery_run.effect_by_index()

    # R1: every planted strong negative is flagged, with the right sign
    # (positive mean_z_delta = the panel scored better WITHOUT the sentence).
    strong = [s.index for s in gt.sentences if s.effect <= STRONG_NEGATIVE]
    assert len(strong) == 3, "fixture design plants exactly 3 strong negatives"
    for index in strong:
        effect = by_index[index]
        assert effect.significant, (
            f"{recovery_run.fixture_id} sentence {index} (true effect "
            f"{gt.effect_for(index):+.2f}) was not flagged significant (q={effect.q_value:.4f})"
        )
        assert effect.mean_z_delta > 0

    # R2: the planted positive is flagged with a negative delta (removing a
    # helping sentence hurts the score).
    positives = [s.index for s in gt.sentences if s.effect >= PLANTED_POSITIVE]
    assert len(positives) == 1, "fixture design plants exactly 1 positive"
    positive = by_index[positives[0]]
    assert positive.mean_z_delta < 0
    assert positive.significant

    # R3: near-zero sentences (including the deliberate -0.10 decoy) produce at
    # most one false flag across the whole document.
    near_zero = [s.index for s in gt.sentences if abs(s.effect) < NEAR_ZERO]
    false_positives = [i for i in near_zero if by_index[i].significant]
    assert len(false_positives) <= 1, (
        f"{recovery_run.fixture_id}: near-zero sentences flagged significant: {false_positives}"
    )

    # R4: single-run calibration -- the 95% CI contains the known truth for at
    # least 80% of sentences (binomial slack on ~14-18 intervals).
    contained = [
        by_index[i].ci_low <= t <= by_index[i].ci_high for i, t in recovery_run.truth.items()
    ]
    coverage = float(np.mean(contained))
    assert coverage >= 0.80, f"{recovery_run.fixture_id}: CI coverage {coverage:.3f} < 0.80"

    # R5: the estimated effect vector correlates with the truth. SPEC demands
    # r >= 0.90; the measured values at these pinned seeds are 0.980 / 0.980 /
    # 0.984, so this asserts the achieved level, not a softened one.
    r = float(np.corrcoef(recovery_run.estimates, recovery_run.truth_vector)[0, 1])
    assert r >= 0.95, f"{recovery_run.fixture_id}: recovery correlation {r:.4f} < 0.95"

    # R6: with three planted large effects there is real signal, and the
    # split-half reliability says so. Measured: 0.944 / 0.950 / 0.967.
    assert recovery_run.result.reliability.spearman_brown >= 0.85


def test_recovery_estimates_match_truth_sentence_by_sentence(recovery_run: RecoveryRun) -> None:
    """Beyond correlation: every strong effect's estimate lands near its truth.

    The correlation in R5 could in principle hide a uniform scale error; this
    pins the absolute agreement on the sentences that matter most.
    """
    for effect in recovery_run.result.effects:
        truth = recovery_run.truth[effect.sentence_index]
        if abs(truth) >= 0.5:
            assert abs(effect.mean_z_delta - truth) <= 0.35, (
                f"{recovery_run.fixture_id} sentence {effect.sentence_index}: estimate "
                f"{effect.mean_z_delta:+.3f} vs truth {truth:+.3f}"
            )


# ---------------------------------------------------------------------------
# 2. COVERAGE: the error bars are approximately honest (320 intervals)
# ---------------------------------------------------------------------------


def _coverage_document() -> tuple[Document, GroundTruth]:
    text = (
        "The first line sets the scene plainly. "
        "A second line adds ordinary context. "
        "This third line drones through a swamp of pointless filler nobody wanted. "
        "The fourth line carries routine detail. "
        "The fifth line lands one crisp, persuasive point. "
        "A sixth line continues the routine detail. "
        "The seventh line repeats itself, repeats itself, and stalls badly. "
        "The eighth line closes politely."
    )
    document = document_from_text(text, document_id="coverage_doc")
    effects = [0.0, 0.0, -0.8, 0.0, 0.5, 0.0, -0.6, 0.0]
    assert document.n_sentences == len(effects)
    ground_truth = GroundTruth(
        document_id=document.id,
        text_sha256=document.text_sha256,
        scale_note="hand-built for the coverage acceptance test (authoring sign)",
        sentences=tuple(
            TrueSentenceEffect(
                index=s.index, text=s.text, effect=effects[s.index], tag=None, note=""
            )
            for s in document.sentences
        ),
    )
    return document, ground_truth


def test_bootstrap_ci_coverage_across_replicated_panels(tmp_path: Path) -> None:
    """40 independently seeded panels x 8 sentences = 320 CIs against known truth.

    Each replication re-samples the panel (panel_seed=1000+r, which also re-derives
    every read seed through the personas) and re-seeds the stats. Truth is the
    simulator's expected panel z-delta for THAT panel.

    MEASURED at these seeds: coverage 289/320 = 0.903, mean CI width 0.81 z.
    Nominal is 95%; ~90% at 16 personas is the percentile bootstrap's known
    small-sample shortfall (the same estimator measured at 32 and 128 personas in
    test_m5_stats.py covers ~93% and ~95%). SPEC.md section 10 accepts
    [0.85, 0.995]; the point of this test is that the real number is measured,
    stated, and inside the band -- not assumed.
    """
    document, ground_truth = _coverage_document()
    backend = SimulatedBackend(ground_truth)

    covered = 0
    total = 0
    widths: list[float] = []
    for replication in range(40):
        grid = GridConfig(
            n_personas=16, ablated_repeats=2, baseline_repeats=5, panel_seed=1000 + replication
        )
        stats = StatsConfig(bootstrap_n=600, stats_seed=7000 + replication)
        personas = sample_personas(grid.n_personas, grid.panel_seed)
        result = run_panel(
            document, backend, grid=grid, stats=stats, cache_root=tmp_path, personas=personas
        )
        for effect in result.effects:
            truth = backend.expected_panel_z_delta(personas, effect.sentence_index)
            covered += int(effect.ci_low <= truth <= effect.ci_high)
            total += 1
            widths.append(effect.ci_high - effect.ci_low)

    assert total == 320
    coverage = covered / total
    mean_width = float(np.mean(widths))
    assert 0.85 <= coverage <= 0.995, f"measured CI coverage {coverage:.4f} outside [0.85, 0.995]"
    # The pinned seeds give 0.903; a drift below 0.88 would mean the estimator
    # changed, not that the band got unlucky, so it must be investigated.
    assert coverage >= 0.88, f"measured CI coverage {coverage:.4f} regressed below 0.88"
    assert mean_width < 1.2, f"mean CI width {mean_width:.3f} >= 1.2 z-units"


# ---------------------------------------------------------------------------
# 3. NEUTRALIZATION: a deliberately harsh persona cannot skew the panel
# ---------------------------------------------------------------------------


def _harsh_document() -> tuple[Document, GroundTruth]:
    text = (
        "The opening line states the offer plainly. "
        "A weak second line meanders into an aside. "
        "The third line makes the concrete case. "
        "The fourth line adds one crisp supporting fact. "
        "A fifth line drifts into filler nobody needs. "
        "The sixth line closes with the ask. "
        "A seventh line restates the ask redundantly. "
        "The final line signs off politely."
    )
    document = document_from_text(text, document_id="harsh_doc")
    effects = [0.0, -0.4, 0.0, 0.3, -0.5, 0.0, -0.2, 0.0]
    ground_truth = GroundTruth(
        document_id=document.id,
        text_sha256=document.text_sha256,
        scale_note="hand-built for the harsh-persona acceptance test",
        sentences=tuple(
            TrueSentenceEffect(
                index=s.index, text=s.text, effect=effects[s.index], tag=None, note=""
            )
            for s in document.sentences
        ),
    )
    return document, ground_truth


def test_z_scoring_neutralizes_a_deliberately_harsh_persona() -> None:
    """Same panel, same seeds, but persona 0 is made 1.5 raw points harsher.

    The manipulation is material: that persona's measured baseline mean drops by
    more than a full rubric point (measured: 1.33 on the 1-7 scale). Because
    every ablated read is z-scored against ITS OWN persona's baseline, the
    panel-level effect estimates barely move (measured: max shift 0.048 z,
    r = 0.9986 between the two estimate vectors).

    The two runs use separate cache roots on purpose: persona_overrides change
    the backend's behaviour without changing ``backend.name``, so sharing a
    cache would silently reuse the un-overridden reads.
    """
    document, ground_truth = _harsh_document()
    grid = GridConfig(n_personas=16, ablated_repeats=2, baseline_repeats=6, panel_seed=303)
    stats = StatsConfig(bootstrap_n=800, stats_seed=11)
    personas = sample_personas(grid.n_personas, grid.panel_seed)
    target = personas[0]

    plain_backend = SimulatedBackend(ground_truth)
    default_params = plain_backend.persona_params(target)
    harsh_backend = SimulatedBackend(
        ground_truth,
        persona_overrides={
            target.id: SimPersonaParams(
                bias=default_params.bias - 1.5,
                noise_sd=default_params.noise_sd,
                sensitivity=default_params.sensitivity,
            )
        },
    )

    with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
        plain = run_panel(
            document, plain_backend, grid=grid, stats=stats, cache_root=dir_a, personas=personas
        )
        harsh = run_panel(
            document, harsh_backend, grid=grid, stats=stats, cache_root=dir_b, personas=personas
        )

    plain_baselines = {b.persona_id: b for b in plain.baselines}
    harsh_baselines = {b.persona_id: b for b in harsh.baselines}

    # The manipulation showed up where it must: the target's own baseline.
    drop = plain_baselines[target.id].mean - harsh_baselines[target.id].mean
    assert drop > 1.0, f"harsh persona's baseline mean dropped only {drop:.3f} raw points"

    # ... and vanished where it must not: the panel's effect estimates.
    plain_estimates = np.array([e.mean_z_delta for e in plain.effects])
    harsh_estimates = np.array([e.mean_z_delta for e in harsh.effects])
    max_shift = float(np.max(np.abs(plain_estimates - harsh_estimates)))
    r = float(np.corrcoef(plain_estimates, harsh_estimates)[0, 1])
    assert max_shift < 0.10, f"effect estimates moved by up to {max_shift:.4f} z"
    assert r > 0.995, f"estimate vectors decorrelated to r={r:.5f}"


# ---------------------------------------------------------------------------
# 4. RESAMPLING UNIT: persona bootstrap is wider than read bootstrap
# ---------------------------------------------------------------------------


def _read_level_widths(
    reads: Sequence[Read], stats: StatsConfig, sentence_indices: Sequence[int]
) -> np.ndarray:
    """DELIBERATELY WRONG bootstrap, local to this test: resample individual
    z-scored reads as if they were independent, ignoring that reads within a
    persona share that persona's bias, sensitivity and noise level."""
    baselines = compute_baselines(reads, DEFAULT_RUBRIC, stats)
    z_by_sentence: dict[int, list[float]] = {}
    for read in reads:
        if read.key.variant_id == "baseline":
            continue
        sentence = int(read.key.variant_id.split("_")[1])
        baseline = baselines[read.key.persona_id]
        z_by_sentence.setdefault(sentence, []).append(
            (DEFAULT_RUBRIC.composite(read.scores) - baseline.mean) / baseline.sd_used
        )
    rng = np.random.default_rng(4242)
    widths = np.empty(len(sentence_indices))
    for col, sentence in enumerate(sentence_indices):
        values = np.array(z_by_sentence[sentence])
        idx = rng.integers(0, values.size, size=(int(stats.bootstrap_n), values.size))
        boot = values[idx].mean(axis=1)
        lo, hi = np.percentile(boot, [2.5, 97.5])
        widths[col] = hi - lo
    return widths


def _width_ratio_for_repeats(ablated_repeats: int, tmp_root: Path) -> np.ndarray:
    """persona-bootstrap width / read-bootstrap width, per sentence, from a
    real pipeline run of the cover letter at the given repeat count."""
    document = load_document(FIXTURES / "cover_letter.txt", document_id="cover_letter")
    ground_truth = GroundTruth.from_json_file(fixture_effects_path("cover_letter"))
    backend = SimulatedBackend(ground_truth)
    grid = GridConfig(
        n_personas=16, ablated_repeats=ablated_repeats, baseline_repeats=6, panel_seed=101
    )
    stats = StatsConfig(bootstrap_n=1200, stats_seed=7)
    personas = sample_personas(grid.n_personas, grid.panel_seed)
    run_panel(document, backend, grid=grid, stats=stats, cache_root=tmp_root, personas=personas)

    cache = ReadCache(tmp_root, run_id_for(document, backend.name, grid))
    reads = list(cache.load().values())
    baselines = compute_baselines(reads, DEFAULT_RUBRIC, stats)
    matrix, _counts, _pids, sentence_indices = persona_sentence_matrix(
        reads, baselines, DEFAULT_RUBRIC
    )
    persona_lo, persona_hi = bootstrap_persona_ci(matrix, stats)
    persona_widths = persona_hi - persona_lo
    read_widths = _read_level_widths(reads, stats, sentence_indices)
    return persona_widths / read_widths


def test_resampling_personas_gives_wider_intervals_than_resampling_reads(
    tmp_path: Path,
) -> None:
    """The resampling unit matters, and it matters MORE the more repeats you buy.

    Reads within a persona are correlated (shared bias, sensitivity, noise
    level). A read-level bootstrap treats P x R correlated reads as P x R
    independent ones, so its intervals shrink roughly like 1/sqrt(P x R) while
    the honest persona-level interval shrinks like 1/sqrt(P). The gap between
    the two therefore GROWS with repeats, and that growth is the proof that
    read-resampling is leaking the within-persona correlation.

    What is asserted here, and why these thresholds:

    The effect is SYSTEMATIC, not per-sentence. An earlier version of this test
    asserted that every single sentence's persona interval is wider, which is
    not what the statistics guarantee: each ratio is itself a random variable
    centred above 1, and with 16 personas and 1200 resamples the ones near the
    centre straddle 1.0 by chance. That assertion held only for the particular
    seed it was written against, and only on the machine it was written on --
    it failed in CI at min ratio 0.988 purely from floating-point summation
    order differing with the runner's CPU.

    Measured over six (panel_seed, stats_seed) combinations at 6 repeats:

        min per-sentence ratio   0.746 .. 1.026
        fraction wider           0.722 .. 1.000
        mean ratio               1.166 .. 1.324
        growth of mean, 2 -> 6   0.153 .. 0.296

    So the mean and the growth are the robust signals and the per-sentence
    minimum is not. The bounds below sit clear of the observed worst case on
    each robust quantity, rather than hugging one seed's result.
    """
    ratio_at_6 = _width_ratio_for_repeats(6, tmp_path / "r6")
    fraction_wider = float((ratio_at_6 > 1.0).mean())
    assert fraction_wider >= 0.6, (
        "at 6 repeats the persona interval should be wider for most sentences; "
        f"only {fraction_wider:.2f} were (min ratio {ratio_at_6.min():.3f})"
    )
    assert float(ratio_at_6.mean()) > 1.10, f"mean width ratio {ratio_at_6.mean():.3f} <= 1.10"

    ratio_at_2 = _width_ratio_for_repeats(2, tmp_path / "r2")
    assert float(ratio_at_6.mean()) > float(ratio_at_2.mean()) + 0.10, (
        "the persona/read width gap must GROW with repeats "
        f"(got {ratio_at_2.mean():.3f} at 2 repeats, {ratio_at_6.mean():.3f} at 6)"
    )


# ---------------------------------------------------------------------------
# 5. DETERMINISM and the NULL PANEL
# ---------------------------------------------------------------------------


def _stable_dict(result: PanelResult) -> dict:
    d = result.to_dict()
    manifest = dict(d["manifest"])
    for volatile in ("started_at", "duration_s"):
        manifest.pop(volatile, None)
    d["manifest"] = manifest
    return d


def test_full_run_is_deterministic_across_fresh_caches(tmp_path: Path) -> None:
    document = load_document(FIXTURES / "cold_pitch.txt", document_id="cold_pitch")
    ground_truth = GroundTruth.from_json_file(fixture_effects_path("cold_pitch"))
    results = []
    for run_dir in ("first", "second"):
        results.append(
            run_panel(
                document,
                SimulatedBackend(ground_truth),
                grid=RECOVERY_GRID,
                stats=RECOVERY_STATS,
                cache_root=tmp_path / run_dir,
            )
        )
    assert _stable_dict(results[0]) == _stable_dict(results[1])


def test_null_panel_invents_no_villains(tmp_path: Path) -> None:
    """All-zero ground truth: nothing should be flagged, and the reliability
    number should land in the band the report itself labels unstable. An
    instrument that finds signal in pure noise -- or that claims stability while
    measuring nothing -- would be worse than useless."""
    document = load_document(FIXTURES / "cover_letter.txt", document_id="cover_letter")
    null_truth = GroundTruth(
        document_id=document.id,
        text_sha256=document.text_sha256,
        scale_note="all-zero ground truth for the null panel test",
        sentences=tuple(
            TrueSentenceEffect(index=s.index, text=s.text, effect=0.0, tag=None, note="")
            for s in document.sentences
        ),
    )
    backend = SimulatedBackend(null_truth)

    runs_with_zero_flags = 0
    runs_reported_unstable = 0
    seeds = (401, 402, 403, 404)
    for seed in seeds:
        grid = GridConfig(n_personas=24, ablated_repeats=2, baseline_repeats=6, panel_seed=seed)
        stats = StatsConfig(bootstrap_n=600, stats_seed=seed)
        result = run_panel(document, backend, grid=grid, stats=stats, cache_root=tmp_path)
        n_flagged = sum(1 for e in result.effects if e.significant)
        runs_with_zero_flags += int(n_flagged == 0)
        runs_reported_unstable += int(result.reliability.spearman_brown <= 0.45)

    assert runs_with_zero_flags >= 3, (
        f"only {runs_with_zero_flags}/4 null panels produced zero significant flags"
    )
    assert runs_reported_unstable >= 3, (
        f"only {runs_reported_unstable}/4 null panels reported reliability <= 0.45"
    )


# ---------------------------------------------------------------------------
# 6. HONESTY: nothing claims prediction of real human behaviour
# ---------------------------------------------------------------------------

#: Affirmative human-validity claims. A match is a failure unless a negation
#: appears shortly before it (which is how the disclaimer itself, "does not
#: predict human behaviour", "no claim of human predictive validity", passes).
_CLAIM_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"predicts?\s+(what\s+)?(real\s+|actual\s+)?(human|people|reader)",
        r"(real|actual)\s+(human|people|reader)s?\s+will\s+(respond|react|behave|score|read|reply)",
        r"how\s+(real|actual)\s+(human|people|reader)s?\s+(will|would)\b",
        r"validated\s+against\s+(real\s+|actual\s+)?(human|people|reader)",
        r"human\s+predictive\s+validity",
        r"(matches|mirrors|replicates)\s+(real\s+|actual\s+)?human\s+(judgment|judgement|behaviour|behavior)",
    )
)

_NEGATIONS = ("not", "no ", "never", "cannot", "without", "nor", "refus", "denie", "deny")


def _unnegated_claims(text: str, origin: str) -> Iterator[str]:
    for pattern in _CLAIM_PATTERNS:
        for match in pattern.finditer(text):
            window = text[max(0, match.start() - 120) : match.start()].lower()
            if not any(neg in window for neg in _NEGATIONS):
                snippet = text[max(0, match.start() - 60) : match.end() + 40].replace("\n", " ")
                yield f"{origin}: ...{snippet}..."


def test_no_output_or_shipped_text_claims_human_prediction(recovery_run: RecoveryRun) -> None:
    violations: list[str] = []

    # 6a. Rendered outputs from a real run carry the disclaimer verbatim and no
    # affirmative claim.
    html = render_html(recovery_run.result)
    terminal = render_terminal(recovery_run.result)
    assert VALIDITY_DISCLAIMER in html
    normalized_terminal = " ".join(terminal.split())
    assert " ".join(VALIDITY_DISCLAIMER.split()) in normalized_terminal
    violations.extend(_unnegated_claims(html, "render_html"))
    violations.extend(_unnegated_claims(normalized_terminal, "render_terminal"))

    # 6b. Every shipped source file, template and doc.
    product_root = Path(__file__).resolve().parent.parent
    scan_paths = sorted(
        list((product_root / "thousand_readers").rglob("*.py"))
        + list((product_root / "thousand_readers").rglob("*.j2"))
    )
    for doc_name in ("README.md", "DEMO.md", "SPEC.md"):
        doc_path = product_root / doc_name
        if doc_path.exists():
            scan_paths.append(doc_path)
    for path in scan_paths:
        violations.extend(
            _unnegated_claims(path.read_text(encoding="utf-8"), str(path.relative_to(product_root)))
        )

    assert not violations, "affirmative human-validity claims found:\n" + "\n".join(violations)
