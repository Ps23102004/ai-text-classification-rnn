"""Tests for M8: the CLI. Drives ``main([...])`` directly and asserts on
capsys/caplog and the filesystem, exactly as SPEC.md M8 prescribes.

M5/M6 land in parallel with M4 (SPEC.md section 0.8); a full ``run``/``demo``
needs the whole stack (M4 through M7) to be importable and correct, so those
tests skip cleanly via ``pytest.importorskip`` if a sibling module is not yet
in the checkout, and start running for real the moment it lands.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import FIXTURES, fixture_effects_path
from thousand_readers.cli import DEFAULT_MAX_CALLS, main
from thousand_readers.document import load_document
from thousand_readers.personas import axis_marginals
from thousand_readers.types import VALIDITY_DISCLAIMER

pytest.importorskip("thousand_readers.stats.effects")
pytest.importorskip("thousand_readers.objections.pipeline")
pytest.importorskip("thousand_readers.report.terminal")

COLD_PITCH_TXT = str(FIXTURES / "cold_pitch.txt")
COLD_PITCH_GT = str(fixture_effects_path("cold_pitch"))
COVER_LETTER_TXT = str(FIXTURES / "cover_letter.txt")


def _norm(text: str) -> str:
    """Whitespace-normalize, matching M7's own verbatim check: the terminal
    renderer word-wraps to a target width, so "verbatim" for that output means
    every word in order, unaltered -- not identical newline placement."""
    return " ".join(text.split())


# ---------------------------------------------------------------------------
# estimate
# ---------------------------------------------------------------------------


def test_estimate_json_matches_formula(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["estimate", COVER_LETTER_TXT, "--personas", "8", "--json"])
    assert exit_code == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    # cover_letter.txt has 18 sentences; default ablated_repeats=2, baseline_repeats=6.
    assert data["n_calls"] == 8 * (6 + 18 * 2) + 1
    assert data["grid"]["n_personas"] == 8

    exit_code2 = main(["estimate", COVER_LETTER_TXT, "--personas", "8"])
    assert exit_code2 == 0
    text = capsys.readouterr().out
    assert "wall clock" in text.lower()
    # the plain-language assumptions string states the concurrency and latency
    # arithmetic the wall-clock number was derived from.
    assert "concurrency=" in text
    assert "latency" in text.lower()


def test_estimate_makes_no_backend_calls_and_flags_truncation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # cover_letter.txt has 18 sentences; max_sentences=10 forces truncation.
    # estimate must still succeed (M2's all_variants never raises for oversized
    # docs) and must say so in plain language, without requiring --allow-truncate
    # (estimate has no such flag -- it makes no calls at all).
    exit_code = main(["estimate", COVER_LETTER_TXT, "--personas", "4", "--max-sentences", "10"])
    assert exit_code == 0
    text = capsys.readouterr().out
    assert "10..17" not in text  # not required to name indices, but must warn
    assert "--allow-truncate" in text
    assert "dropped" in text.lower() or "drop" in text.lower()


def test_estimate_missing_document_is_a_runtime_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(["estimate", "/no/such/document.txt"])
    assert exit_code == 1
    err = capsys.readouterr().err
    assert "no/such/document.txt" in err


# ---------------------------------------------------------------------------
# run / resume
# ---------------------------------------------------------------------------

_TINY_RUN_ARGS = [
    "--personas", "6",
    "--baseline-repeats", "3",
    "--ablated-repeats", "1",
    "--ground-truth", COLD_PITCH_GT,
]


def test_run_simulated_end_to_end_tiny(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "runs"
    exit_code = main(["run", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code == 0

    run_dirs = list(cache_dir.iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    assert (run_dir / "result.json").exists()
    assert (run_dir / "report.html").exists()
    assert (run_dir / "reads.jsonl").exists()

    result_text = (run_dir / "result.json").read_text(encoding="utf-8")
    assert VALIDITY_DISCLAIMER in result_text  # loads as a valid PanelResult
    from thousand_readers.types import PanelResult

    result = PanelResult.from_dict(json.loads(result_text))
    assert result.document.id == "cold_pitch"

    html_text = (run_dir / "report.html").read_text(encoding="utf-8")
    assert VALIDITY_DISCLAIMER in html_text

    out = _norm(capsys.readouterr().out)
    assert _norm(VALIDITY_DISCLAIMER) in out
    reliability_idx = out.index("Spearman-Brown")
    first_sentence_idx = out.index(_norm(result.document.sentences[0].text))
    assert reliability_idx < first_sentence_idx


def test_run_writes_to_out_dir_when_given(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "runs"
    out_dir = tmp_path / "out"
    exit_code = main(
        [
            "run",
            COLD_PITCH_TXT,
            *_TINY_RUN_ARGS,
            "--cache-dir",
            str(cache_dir),
            "--out",
            str(out_dir),
        ]
    )
    assert exit_code == 0
    assert (out_dir / "result.json").exists()
    assert (out_dir / "report.html").exists()


def test_budget_refusal_and_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache_dir = tmp_path / "runs"
    exit_code = main(
        ["run", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir), "--max-calls", "10"]
    )
    assert exit_code == 2
    err = capsys.readouterr().err
    assert "10" in err
    assert "103" in err  # 6 * (3 + 14*1) + 1 = 6*17+1 = 103
    assert not cache_dir.exists() or not list(cache_dir.iterdir())

    exit_code2 = main(
        [
            "run",
            COLD_PITCH_TXT,
            *_TINY_RUN_ARGS,
            "--cache-dir",
            str(cache_dir),
            "--max-calls",
            "10",
            "--yes",
        ]
    )
    assert exit_code2 == 0
    assert cache_dir.exists() and list(cache_dir.iterdir())


def test_resume_zero_new_reads_and_fresh_cache_dir_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "runs"
    exit_code = main(["run", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code == 0
    capsys.readouterr()

    exit_code2 = main(["resume", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code2 == 0
    err = capsys.readouterr().err
    assert "0 new reads" in err

    fresh_dir = tmp_path / "nothing_here"
    exit_code3 = main(["resume", COLD_PITCH_TXT, "--cache-dir", str(fresh_dir)])
    assert exit_code3 == 1
    err3 = capsys.readouterr().err
    assert "no existing run" in err3.lower()


def test_resume_after_partial_cache_makes_only_missing_calls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from thousand_readers.panel.cache import ReadCache, run_id_for
    from thousand_readers.backends.simulated import SimulatedBackend
    from thousand_readers.types import GridConfig, GroundTruth

    cache_dir = tmp_path / "runs"
    exit_code = main(["run", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code == 0
    capsys.readouterr()

    document = load_document(COLD_PITCH_TXT)
    grid = GridConfig(n_personas=6, ablated_repeats=1, baseline_repeats=3, panel_seed=1234)
    gt = GroundTruth.from_json_file(COLD_PITCH_GT)
    backend = SimulatedBackend(gt)
    run_id = run_id_for(document, backend.name, grid)
    reads_path = cache_dir / run_id / "reads.jsonl"
    lines = reads_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) > 4
    reads_path.write_text("\n".join(lines[:-4]) + "\n", encoding="utf-8")

    exit_code2 = main(["resume", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code2 == 0
    err = capsys.readouterr().err
    assert "4 new reads" in err
    assert len(reads_path.read_text(encoding="utf-8").splitlines()) == len(lines)


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def test_report_roundtrip_and_personas_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache_dir = tmp_path / "runs"
    exit_code = main(["run", COLD_PITCH_TXT, *_TINY_RUN_ARGS, "--cache-dir", str(cache_dir)])
    assert exit_code == 0
    capsys.readouterr()

    run_dir = next(cache_dir.iterdir())
    result_path = run_dir / "result.json"
    html_path = tmp_path / "rerendered.html"

    exit_code2 = main(["report", str(result_path), "--html", str(html_path)])
    assert exit_code2 == 0
    out = capsys.readouterr().out
    assert "Spearman-Brown" in out
    assert html_path.exists()
    assert VALIDITY_DISCLAIMER in html_path.read_text(encoding="utf-8")

    exit_code3 = main(["report", str(result_path), "--json"])
    assert exit_code3 == 0
    result_json_out = capsys.readouterr().out
    parsed = json.loads(result_json_out)
    assert parsed["document"]["id"] == "cold_pitch"

    exit_code4 = main(["report", "/no/such/result.json"])
    assert exit_code4 == 1

    exit_code5 = main(["personas", "--n", "24", "--json"])
    assert exit_code5 == 0
    personas_out = capsys.readouterr().out
    personas_data = json.loads(personas_out)
    assert len(personas_data) == 24

    from thousand_readers.types import Persona

    personas = [Persona.from_dict(d) for d in personas_data]
    marginals = axis_marginals(personas)
    for axis_counts in marginals.values():
        counts = list(axis_counts.values())
        assert max(counts) - min(counts) <= 1


def test_personas_text_mode_and_bounds(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["personas", "--n", "6", "--seed", "1"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert VALIDITY_DISCLAIMER in out  # personas prints it unwrapped, on one line
    assert "axis marginals" in out
    for line_fragment in ("role=", "seniority=", "skepticism=", "time_pressure=", "domain_familiarity="):
        assert line_fragment in out

    exit_code2 = main(["personas", "--n", "1"])
    assert exit_code2 == 1


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------


def test_demo_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        ["demo", "--fixture", "cold_pitch", "--personas", "16", "--cache-dir", str(tmp_path / "runs")]
    )
    assert exit_code == 0
    out = _norm(capsys.readouterr().out)
    assert _norm(VALIDITY_DISCLAIMER) in out
    assert "DEMO RESULT" in out
    assert "Reliability" in out
    disclaimer_idx = out.index(_norm(VALIDITY_DISCLAIMER))
    demo_idx = out.index("DEMO RESULT")
    assert demo_idx < disclaimer_idx


def test_demo_json_mode(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "demo",
            "--fixture",
            "grant_abstract",
            "--personas",
            "16",
            "--cache-dir",
            str(tmp_path / "runs"),
            "--json",
        ]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["document"]["id"] == "grant_abstract"
    assert len(data["effects"]) == 14
