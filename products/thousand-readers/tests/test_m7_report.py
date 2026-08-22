"""M7 report tests (SPEC.md section M7).

The renderers are exercised against results built from the SHARED FIXTURES and
their ground truth, so the sentence text under test is the same text every other
module is tested on. The hand-built results let this file pin exactly the cases
a report must not get wrong -- a sentence that is significant, one that is not,
one flagged at the stricter threshold, a dropped sentence, an unstable panel,
and a document containing markup -- without depending on the estimation modules
to happen to produce them. One test at the end renders a result from the real
pipeline end to end.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from tests.conftest import FIXTURE_IDS, fixture_effects_path, fixture_text
from thousand_readers.report import render_html, render_terminal, write_html
from thousand_readers.report import common
from thousand_readers.types import (
    DEFAULT_RUBRIC,
    VALIDITY_DISCLAIMER,
    Document,
    GridConfig,
    GroundTruth,
    ObjectionCluster,
    PanelResult,
    Persona,
    PersonaBaseline,
    ReadKey,
    Reliability,
    RunManifest,
    Sentence,
    SentenceEffect,
    StatsConfig,
    ablation_variant_id,
)

# ---------------------------------------------------------------------------
# Builders: a PanelResult assembled from the shared fixtures
# ---------------------------------------------------------------------------


def _document_from_fixture(doc_id: str) -> tuple[Document, GroundTruth]:
    """The fixture document, with spans located from the ground-truth sentences.

    Spans are found by scanning forward for each ground-truth sentence in order,
    which reproduces M2's segmentation without importing it: this file is testing
    the report, and a segmenter bug should not be able to fail it."""
    text = fixture_text(doc_id)
    gt = GroundTruth.from_json_file(fixture_effects_path(doc_id))
    sentences: list[Sentence] = []
    cursor = 0
    for s in gt.sentences:
        start = text.index(s.text, cursor)
        sentences.append(Sentence(index=s.index, text=s.text, start=start, end=start + len(s.text)))
        cursor = start + len(s.text)
    doc = Document(id=doc_id, title=doc_id.replace("_", " ").title(), text=text, sentences=tuple(sentences))
    return doc, gt


def _personas(n: int) -> tuple[Persona, ...]:
    levels = (
        ("role", ("gatekeeper", "decision_maker", "domain_expert", "generalist")),
        ("seniority", ("junior", "mid", "senior")),
        ("skepticism", ("trusting", "neutral", "skeptical")),
        ("time_pressure", ("rushed", "steady", "unhurried")),
        ("domain_familiarity", ("novice", "familiar", "expert")),
    )
    out: list[Persona] = []
    for i in range(n):
        assignment = tuple((axis, names[i % len(names)]) for axis, names in levels)
        out.append(
            Persona(
                id=f"p{i:02d}-testtest",
                assignment=assignment,
                system_prompt=f"You are one specific reader. Reader {i}.",
                seed=1000 + i,
            )
        )
    return tuple(out)


def _effect_for(index: int, text: str, true_effect: float, n_personas: int) -> SentenceEffect:
    """Turn an authoring-sign ground-truth effect into a plausible measured effect.

    Sign flip is the product's contract: a sentence that helps while present
    (positive ground truth) shows a NEGATIVE score change when removed."""
    delta = -true_effect * 1.4
    half = 0.42
    if abs(true_effect) >= 0.6:
        p, q, sig = 0.0001, 0.0018, True
    elif abs(true_effect) >= 0.45:
        p, q, sig = 0.006, 0.0300, True  # flagged, but only at the '*' threshold
    else:
        p, q, sig = 0.41 + 0.01 * index, 0.78, False
    return SentenceEffect(
        sentence_index=index,
        sentence_text=text,
        mean_z_delta=delta,
        ci_low=delta - half,
        ci_high=delta + half,
        n_reads=n_personas * 2,
        n_personas=n_personas,
        p_value=min(1.0, p),
        q_value=q,
        significant=sig,
    )


def _clusters(personas: tuple[Persona, ...]) -> tuple[ObjectionCluster, ...]:
    ids = [p.id for p in personas]
    big = ids[: max(1, len(ids) - 1)]
    small = ids[-1:]
    out: list[ObjectionCluster] = []
    for cid, (label, members, exemplars) in enumerate(
        (
            (
                "salary demand up front",
                big,
                ("Asking about salary in paragraph one put me off.", "The pay demand reads as entitled."),
            ),
            ("jargon wall", small, ("The jargon made my eyes glaze over.",)),
        )
    ):
        keys = tuple(
            ReadKey(persona_id=pid, variant_id=ablation_variant_id(j), repeat_index=0)
            for j, pid in enumerate(members)
        )
        out.append(
            ObjectionCluster(
                cluster_id=cid,
                label=label,
                label_source="model-proposed",
                member_keys=keys,
                n_personas=len(members),
                persona_share=len(members) / len(ids),
                exemplars=exemplars,
            )
        )
    return tuple(out)


def make_result(
    doc_id: str = "cover_letter",
    *,
    n_personas: int = 8,
    spearman_brown: float = 0.8637,
    split_half_r: float = 0.7601,
    dropped: tuple[int, ...] = (),
    document: Document | None = None,
    true_effects: tuple[float, ...] | None = None,
    clusters: tuple[ObjectionCluster, ...] | None = None,
    cache_hits: int = 5,
) -> PanelResult:
    if document is None:
        document, gt = _document_from_fixture(doc_id)
        effects_source = tuple(s.effect for s in gt.sentences)
    else:
        effects_source = true_effects or tuple(0.0 for _ in document.sentences)

    personas = _personas(n_personas)
    measured = [s for s in document.sentences if s.index not in dropped]
    effects = tuple(
        _effect_for(s.index, s.text, effects_source[s.index], n_personas) for s in measured
    )
    baselines = tuple(
        PersonaBaseline(persona_id=p.id, mean=4.0 + 0.1 * i, sd_raw=0.3, sd_used=0.35, n_reads=6)
        for i, p in enumerate(personas)
    )
    grid = GridConfig(n_personas=n_personas, ablated_repeats=2, baseline_repeats=6, max_sentences=25, panel_seed=101)
    stats = StatsConfig(bootstrap_n=600, stats_seed=7)
    manifest = RunManifest(
        run_id="abc123def456",
        document_id=document.id,
        document_sha256=document.text_sha256,
        backend_name="simulated",
        model="simulated",
        grid=grid,
        stats=stats,
        n_calls_planned=n_personas * (6 + len(measured) * 2) + 1,
        n_calls_made=n_personas * (6 + len(measured) * 2) + 1 - cache_hits,
        n_cache_hits=cache_hits,
        dropped_sentence_indices=tuple(dropped),
        started_at="2026-01-02T03:04:05+00:00",
        duration_s=97.5,
    )
    return PanelResult(
        document=document,
        rubric=DEFAULT_RUBRIC,
        personas=personas,
        baselines=baselines,
        effects=effects,
        reliability=Reliability(
            split_half_r=split_half_r,
            spearman_brown=spearman_brown,
            n_splits=20,
            method=(
                "Split-half reliability over 20 random splits of the personas into halves; "
                "Pearson r between half means, averaged as Fisher z, Spearman-Brown corrected once."
            ),
        ),
        objection_clusters=clusters if clusters is not None else _clusters(personas),
        manifest=manifest,
    )


@pytest.fixture(scope="module")
def result() -> PanelResult:
    return make_result("cover_letter")


def _norm(text: str) -> str:
    return " ".join(text.split())


def _attr_values(html: str, attr: str) -> list[str]:
    return re.findall(rf"\b{attr}\s*=\s*[\"']([^\"']*)[\"']", html)


# ---------------------------------------------------------------------------
# 1. The disclaimer leads, and the reliability statistic precedes every effect
# ---------------------------------------------------------------------------


def test_disclaimer_first_and_verbatim(result: PanelResult) -> None:
    html = render_html(result)
    term = render_terminal(result, 100)
    rel_number = common.fmt_plain(result.reliability.spearman_brown)
    first_sentence = result.document.sentences[0].text

    assert VALIDITY_DISCLAIMER in html
    i_disc = html.index(VALIDITY_DISCLAIMER)
    i_rel = html.index(rel_number)
    i_sent = html.index(first_sentence)
    assert i_disc < i_rel < i_sent

    # The terminal renderer wraps to the requested width, so "verbatim" is asserted
    # on whitespace-normalized text: every word, in order, unaltered.
    nterm = _norm(term)
    assert _norm(VALIDITY_DISCLAIMER) in nterm
    j_disc = nterm.index(_norm(VALIDITY_DISCLAIMER))
    j_rel = nterm.index(rel_number)
    j_sent = nterm.index(_norm(first_sentence))
    assert j_disc < j_rel < j_sent
    # No word of the disclaimer was dropped or paraphrased on the way.
    assert nterm.count(_norm(VALIDITY_DISCLAIMER)) >= 1


def test_reliability_section_precedes_first_effect_number(result: PanelResult) -> None:
    for text in (render_html(result), render_terminal(result, 100)):
        assert "Spearman-Brown" in text or "spearman-brown" in text
        i_rel = min(
            i for i in (text.find("Spearman-Brown"), text.find("spearman-brown")) if i >= 0
        )
        i_first_effect = text.index(common.DELTA_COLUMN_HEADER)
        assert i_rel < i_first_effect


# ---------------------------------------------------------------------------
# 2. Self-contained
# ---------------------------------------------------------------------------


def test_no_external_assets(result: PanelResult) -> None:
    html = render_html(result)
    assert "http://" not in html
    assert "https://" not in html
    assert "@import" not in html
    assert "<script" not in html
    assert "url(" not in html  # no remote or data-uri assets at all
    for attr in ("src", "href"):
        for value in _attr_values(html, attr):
            assert not value.startswith("//"), value
            assert "//" not in value, value
    assert "prefers-color-scheme" in html
    assert "@media (prefers-color-scheme: dark)" in html
    # Both themes must set the page background from a token, not inherit it.
    assert "--bg:" in html
    assert "background: var(--bg)" in html


def test_tabular_numerals_declared(result: PanelResult) -> None:
    html = render_html(result)
    assert "font-variant-numeric: tabular-nums" in html
    assert 'font-feature-settings: "tnum" 1' in html


# ---------------------------------------------------------------------------
# 3. The ablation map
# ---------------------------------------------------------------------------


def test_all_sentences_and_flags_rendered(result: PanelResult) -> None:
    from markupsafe import escape

    html = render_html(result)
    for s in result.document.sentences:
        assert str(escape(s.text)) in html

    for eff in result.effects:
        if eff.significant:
            assert common.significance_marker(eff, 0.05) in ("*", "**")

    assert common.DELTA_COLUMN_HEADER in html
    assert "Benjamini-Hochberg adjusted across all" in html
    assert f"across all {len(result.effects)} sentences" in html

    deltas = [
        float(m) for m in re.findall(r'<td class="n delta [a-z]+ mono">([+\-0-9.]+)', html)
    ]
    assert len(deltas) == len(result.effects)
    assert deltas == sorted(deltas, reverse=True)


def test_double_and_single_star_thresholds(result: PanelResult) -> None:
    alpha = result.manifest.stats.alpha
    html = render_html(result)
    markers = {common.significance_marker(e, alpha) for e in result.effects}
    assert markers == {"", "*", "**"}, "fixture should exercise all three flag states"
    assert "**" in html and "*" in html
    term = render_terminal(result, 100)
    assert " ** " in term or term.count("**") >= 1
    assert "did NOT survive FDR correction" in term


def test_unflagged_effects_are_visibly_deemphasised(result: PanelResult) -> None:
    html = render_html(result)
    assert 'class="sent sent-pos sent-unflagged"' in html or "sent-unflagged" in html
    assert "sent-flagged" in html
    assert 'class="unflagged"' in html and 'class="flagged"' in html
    assert "not flagged" in html
    assert "did not survive FDR correction, shown faded" in html

    # Tint is capped for anything that did not survive correction, so a large but
    # unflagged effect can never be drawn as strongly as a flagged one.
    scale = common.delta_scale(result.effects)
    flagged = [common.tint_strength(e, scale) for e in result.effects if e.significant]
    unflagged = [common.tint_strength(e, scale) for e in result.effects if not e.significant]
    assert max(flagged) > max(unflagged)
    assert all(t <= 0.30 for t in unflagged)

    term = render_terminal(result, 100)
    rows = [ln for ln in term.splitlines() if re.match(r"^\s+\d+\s+[+\-]\d+\.\d{3}\s+\[", ln)]
    assert len(rows) == len(result.effects)
    n_dot = sum(1 for ln in rows if re.search(r"\s\.\s", ln))
    n_star = sum(1 for ln in rows if re.search(r"\s\*{1,2}\s", ln))
    assert n_dot == sum(1 for e in result.effects if not e.significant)
    assert n_star == sum(1 for e in result.effects if e.significant)


def test_never_a_number_without_its_interval(result: PanelResult) -> None:
    html = render_html(result)
    term = render_terminal(result, 100)
    for eff in result.effects:
        assert common.fmt_ci(eff.ci_low, eff.ci_high) in html
        assert f"{eff.ci_low:>7.3f}" in term and f"{eff.ci_high:>7.3f}" in term
    # Persona share is a proportion, and gets a Wilson interval in both renderers.
    for row in common.cluster_rows(result):
        assert common.fmt_percent(row.share) in html
        assert common.fmt_percent(row.share_low) in html or common.fmt_percent(row.share_low, 1) in html
        assert common.fmt_percent(row.share_low, 1) in term


def test_error_bars_are_inline_svg_on_one_shared_scale(result: PanelResult) -> None:
    html = render_html(result)
    svgs = re.findall(r"<svg class=\"bar[^\"]*\".*?</svg>", html, flags=re.S)
    assert len(svgs) == len(result.effects)
    for svg in svgs:
        assert 'class="whisker"' in svg and 'class="point"' in svg and 'class="zero"' in svg
        assert "viewBox" in svg
    widths = set(re.findall(r'<svg class="bar[^"]*" width="(\d+)"', html))
    assert len(widths) == 1, "all error bars must share one x-domain and width"


# ---------------------------------------------------------------------------
# 4. Objections
# ---------------------------------------------------------------------------


def test_objection_labels_marked_model_proposed(result: PanelResult) -> None:
    html = render_html(result)
    term = render_terminal(result, 100)
    assert result.objection_clusters
    for cluster in result.objection_clusters:
        i = html.index(cluster.label)
        assert "model-proposed" in html[i : i + 400]
        j = term.index(cluster.label)
        assert "model-proposed" in term[j : j + 200]


def test_objection_ranking_and_share(result: PanelResult) -> None:
    rows = common.cluster_rows(result)
    shares = [r.share for r in rows]
    assert shares == sorted(shares, reverse=True)
    html = render_html(result)
    first, second = rows[0].label, rows[1].label
    assert html.index(first) < html.index(second)
    assert f"{rows[0].n_personas} of {rows[0].n_personas_objecting}" in html
    for row in rows:
        assert row.share_low <= row.share <= row.share_high


def test_report_without_objections_does_not_crash() -> None:
    res = make_result("cold_pitch", clusters=())
    html = render_html(res)
    term = render_terminal(res, 100)
    assert "No objections were recorded in this run." in html
    assert "No objections were recorded in this run." in term


# ---------------------------------------------------------------------------
# 5. Escaping
# ---------------------------------------------------------------------------


def test_html_escaping() -> None:
    nasty = '<script>alert(1)</script> and "quoted" & ampersand.'
    text = "Dear reader.\n\n" + nasty + "\n"
    sentences = (
        Sentence(index=0, text="Dear reader.", start=0, end=len("Dear reader.")),
        Sentence(index=1, text=nasty, start=text.index(nasty), end=text.index(nasty) + len(nasty)),
    )
    doc = Document(id="evil", title="<b>evil</b> doc", text=text, sentences=sentences)
    res = make_result(document=doc, true_effects=(0.0, -0.9))
    html = render_html(res)
    assert "<script" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&amp; ampersand" in html
    assert "<b>evil</b>" not in html
    assert "&lt;b&gt;evil&lt;/b&gt;" in html
    # And the escaped text is still readable in the terminal renderer.
    assert "<script>alert(1)</script>" in render_terminal(res, 100)


# ---------------------------------------------------------------------------
# 6. Terminal shape and manifest
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("width", [56, 72, 100, 120, 160])
def test_terminal_width_and_manifest(result: PanelResult, width: int) -> None:
    term = render_terminal(result, width)
    for line in term.splitlines():
        assert len(line) <= width, repr(line)
    nterm = _norm(term)
    assert f"calls made ... {result.manifest.n_calls_made}" in re.sub(r"\.{2,}", "...", nterm)
    assert f"cache hits ... {result.manifest.n_cache_hits}" in re.sub(r"\.{2,}", "...", nterm)
    assert f"run id ... {result.manifest.run_id}" in re.sub(r"\.{2,}", "...", nterm)
    assert "#" in term  # the ASCII effect chart


def test_terminal_rejects_widths_that_cannot_show_intervals(result: PanelResult) -> None:
    with pytest.raises(ValueError):
        render_terminal(result, 40)


def test_dropped_sentences_are_loud(result: PanelResult) -> None:
    dropped = (15, 16, 17)
    res = make_result("cover_letter", dropped=dropped)
    assert len(res.effects) == res.document.n_sentences - len(dropped)

    term = render_terminal(res, 100)
    assert "WARNING" in term
    assert "15, 16, 17" in term

    html = render_html(res)
    assert "WARNING" in html
    assert "not measured" in html
    assert "sent-unmeasured" in html
    # The unmeasured sentences are still shown, just never as a zero effect.
    from markupsafe import escape

    for i in dropped:
        assert str(escape(res.document.sentences[i].text)) in html

    clean = render_terminal(result, 100)
    assert "WARNING" not in clean


def test_manifest_reports_provenance(result: PanelResult) -> None:
    html = render_html(result)
    m = result.manifest
    for value in (
        m.run_id,
        m.backend_name,
        m.model,
        str(m.n_calls_planned),
        str(m.n_calls_made),
        str(m.n_cache_hits),
        str(m.grid.panel_seed),
        str(m.stats.stats_seed),
        m.started_at,
        m.schema_version,
        m.document_sha256,
    ):
        assert value in html
    assert common.fmt_duration(m.duration_s) in html
    assert common.fmt_duration(97.5) == "0:01:38"  # h:mm:ss past a minute


# ---------------------------------------------------------------------------
# Reliability banding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, key, needle",
    [
        (0.95, "stable", "stable instrument"),
        (0.80, "stable", "stable instrument"),
        (0.79, "moderate", "treat the ranking as approximate"),
        (0.60, "moderate", "treat the ranking as approximate"),
        (0.59, "unstable", "increase repeats or panel size"),
        (-0.2, "unstable", "increase repeats or panel size"),
        (float("nan"), "unusable", "could not be computed"),
    ],
)
def test_reliability_bands(value: float, key: str, needle: str) -> None:
    band = common.reliability_band(value)
    assert band.key == key
    assert needle in band.verdict or needle in band.reading
    res = make_result("cold_pitch", spearman_brown=value if math.isfinite(value) else 0.0)
    if math.isfinite(value):
        html = render_html(res)
        term = render_terminal(res, 100)
        assert band.verdict in html
        assert band.verdict in _norm(term)  # the terminal wraps prose to width
        assert f"chip-{key}" in html


def test_unstable_panel_says_so_loudly() -> None:
    res = make_result("cold_pitch", spearman_brown=0.21, split_half_r=0.118)
    html = render_html(res)
    term = render_terminal(res, 100)
    for text in (html, _norm(term)):
        assert "unstable" in text
        assert "increase repeats or panel size" in text
        assert "did not agree" in text


# ---------------------------------------------------------------------------
# Determinism, file writing, all three fixtures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("doc_id", FIXTURE_IDS)
def test_renders_every_fixture(doc_id: str) -> None:
    res = make_result(doc_id)
    html = render_html(res)
    term = render_terminal(res, 100)
    assert VALIDITY_DISCLAIMER in html
    assert res.document.id in html
    for eff in res.effects:
        assert common.fmt_signed(eff.mean_z_delta) in html
        assert common.fmt_signed(eff.mean_z_delta) in term


def test_render_is_deterministic(result: PanelResult) -> None:
    assert render_html(result) == render_html(result)
    assert render_terminal(result, 90) == render_terminal(result, 90)


def test_write_html_creates_file(result: PanelResult, tmp_path: Path) -> None:
    out = write_html(result, tmp_path / "nested" / "report.html")
    assert out.exists()
    assert out.read_text(encoding="utf-8") == render_html(result)
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


# ---------------------------------------------------------------------------
# Integration: a result produced by the real pipeline, not by this file
# ---------------------------------------------------------------------------


def test_renders_a_real_pipeline_result(tmp_path: Path) -> None:
    """End-to-end: M1-M6 produce a PanelResult, M7 renders it.

    Failures here that are not about the report itself indicate an upstream
    module, not this one."""
    from thousand_readers.backends.embeddings import HashingEmbedder
    from thousand_readers.backends.simulated import SimulatedBackend
    from thousand_readers.document import load_document
    from thousand_readers.panel.runner import run_panel
    from thousand_readers.personas import sample_personas
    from tests.conftest import FIXTURES

    doc = load_document(FIXTURES / "cold_pitch.txt")
    gt = GroundTruth.from_json_file(fixture_effects_path("cold_pitch"))
    personas = sample_personas(8, 101)
    grid = GridConfig(n_personas=8, ablated_repeats=2, baseline_repeats=6, panel_seed=101)
    stats = StatsConfig(bootstrap_n=400, stats_seed=7)
    res = run_panel(doc, personas, SimulatedBackend(gt), HashingEmbedder(), grid, stats, tmp_path)

    html = render_html(res)
    term = render_terminal(res, 100)
    assert VALIDITY_DISCLAIMER in html
    assert html.index(VALIDITY_DISCLAIMER) < html.index(common.DELTA_COLUMN_HEADER)
    assert "http" not in html
    for line in term.splitlines():
        assert len(line) <= 100
    for eff in res.effects:
        assert common.fmt_ci(eff.ci_low, eff.ci_high) in html
    for cluster in res.objection_clusters:
        assert "model-proposed" in html[html.index(cluster.label) : html.index(cluster.label) + 400]
