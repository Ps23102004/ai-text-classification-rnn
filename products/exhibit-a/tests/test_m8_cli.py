"""Tests for M8 -- the CLI (exhibit_a/cli.py).

Every test drives ``main([...])`` in-process against a temporary
``--data-dir``, exactly as a real invocation would, and reads stdout via
``capsys``. Nothing here talks to a network or shells out to the installed
console script; that keeps the suite fast and fully offline, matching the
rest of the product.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from exhibit_a.cli import main
from exhibit_a.exhibit.verify import verify_exhibit
from exhibit_a.store import EventStore
from exhibit_a.types import NON_COMPLETENESS_STATEMENT

CORPUS_DIR = Path(__file__).resolve().parent / "fixtures" / "corpus"


def _ingest_corpus(data_dir: Path, corpus) -> None:
    rc = main([
        "--data-dir", str(data_dir), "ingest",
        str(corpus.wa_landlord_path),
        str(corpus.wa_family_path),
        str(corpus.mbox_path),
        str(corpus.csv_path),
        str(corpus.photos_dir),
        "--tz", corpus.default_tz,
        "--self-name", corpus.self_name,
        "--self-addr", corpus.self_email,
    ])
    assert rc == 0


def _set_issue(data_dir: Path, corpus, *, seeds: bool = False) -> None:
    args = [
        "--data-dir", str(data_dir), "issue", "set",
        corpus.issue_description, "--name", "test-issue",
    ]
    if seeds:
        for seed in corpus.seed_ids:
            args += ["--seed", seed]
    assert main(args) == 0


# ---------------------------------------------------------------------------
# 1. ingest + coverage --json
# ---------------------------------------------------------------------------


def test_ingest_and_coverage_json(tmp_path, corpus, capsys):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    capsys.readouterr()

    rc = main(["--data-dir", str(data_dir), "coverage", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["total_events"] == corpus.total_events == 2026
    assert len(out["gaps"]) >= 1
    lo, hi = corpus.gap
    big_gaps = [g for g in out["gaps"] if g["start"] < g["end"]]
    assert big_gaps
    # The detected gap runs from the last real event before the seeded
    # empty span to the first real event after it, which sit just outside
    # that span -- hence a 2-day tolerance, matching M6's own test.
    assert any(abs((_date(g["start"]) - lo).days) <= 2 for g in big_gaps)
    assert any(abs((_date(g["end"]) - hi).days) <= 2 for g in big_gaps)


def _date(iso: str):
    from datetime import date
    return date.fromisoformat(iso[:10])


# ---------------------------------------------------------------------------
# 2. issue -> search -> judge
# ---------------------------------------------------------------------------


def test_issue_search_judge_flow(tmp_path, corpus, capsys):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    capsys.readouterr()

    rc = main(["--data-dir", str(data_dir), "search", "--json"])
    assert rc == 0
    candidates = json.loads(capsys.readouterr().out)
    assert len(candidates) == 300

    rc = main(["--data-dir", str(data_dir), "judge", "--backend", "keyword"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "No judging failures" in out

    store = EventStore(str(data_dir / "store.db"))
    judgments = store.load_judgments()
    store.close()
    assert len(judgments) > 0
    assert all(j.decided_by.value == "model" for j in judgments)


# ---------------------------------------------------------------------------
# 3. calibrate --label (non-interactive) and interactively
# ---------------------------------------------------------------------------


def _judged_data_dir(tmp_path: Path, corpus) -> Path:
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    assert main(["--data-dir", str(data_dir), "judge", "--backend", "keyword"]) == 0
    return data_dir


def test_calibrate_noninteractive(tmp_path, corpus, capsys):
    data_dir = _judged_data_dir(tmp_path, corpus)
    store = EventStore(str(data_dir / "store.db"))
    judgments = store.load_judgments()
    store.close()

    from exhibit_a.calibrate import stratified_sample
    sample = stratified_sample(judgments, n=40, seed=7)
    labels = [
        f"{eid}={'yes' if eid in corpus.relevant_ids else 'no'}"
        for eid in sample.event_ids
    ]
    assert len(labels) == min(40, len(judgments))
    capsys.readouterr()

    args = ["--data-dir", str(data_dir), "calibrate", "--n", "40"]
    for lbl in labels:
        args += ["--label", lbl]
    rc = main(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "threshold" in out.lower()
    assert "recall" in out.lower()
    assert "CI" in out or "interval" in out.lower()
    assert (data_dir / "calibration.json").exists()

    rc = main(["--data-dir", str(data_dir), "calibrate", "--n", "40",
               *sum((["--label", lbl] for lbl in labels), []), "--json"])
    assert rc == 0
    result = json.loads(capsys.readouterr().out)
    assert "chosen_threshold" in result
    assert result["chosen_threshold"] in result["thresholds"]


def test_calibrate_interactive(tmp_path, corpus, monkeypatch, capsys):
    data_dir = _judged_data_dir(tmp_path, corpus)
    store = EventStore(str(data_dir / "store.db"))
    judgments = store.load_judgments()
    store.close()

    from exhibit_a.calibrate import stratified_sample
    sample = stratified_sample(judgments, n=10, seed=7)
    answers = iter(
        "y" if eid in corpus.relevant_ids else "n" for eid in sample.event_ids
    )
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    capsys.readouterr()

    rc = main(["--data-dir", str(data_dir), "calibrate", "--n", "10"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "CALIBRATION ON HAND LABELS" in out
    assert "Message 1 of 10" in out


def test_calibrate_before_judge_fails(tmp_path, corpus):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    rc = main(["--data-dir", str(data_dir), "calibrate", "--n", "5"])
    assert rc == 1


# ---------------------------------------------------------------------------
# 4. incidents -> exhibit -> verify roundtrip
# ---------------------------------------------------------------------------


def test_exhibit_verify_roundtrip(tmp_path, corpus, capsys):
    data_dir = _judged_data_dir(tmp_path, corpus)
    capsys.readouterr()

    rc = main(["--data-dir", str(data_dir), "incidents", "--threshold", "0.4"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "incident(s)" in out

    pdf_path = tmp_path / "exhibit.pdf"
    rc = main([
        "--data-dir", str(data_dir), "exhibit", "--out", str(pdf_path),
        "--text", "--json-export",
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert NON_COMPLETENESS_STATEMENT in out
    assert pdf_path.exists()
    manifest_path = Path(str(pdf_path) + ".manifest.json")
    assert manifest_path.exists()
    assert pdf_path.with_suffix(".txt").exists()
    assert pdf_path.with_suffix(".json").exists()

    rc = main([
        "--data-dir", str(data_dir), "verify", "--manifest", str(manifest_path),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "PASS" in out

    # corrupt the pdf and re-verify: exit 1, mismatch named
    pdf_path.write_bytes(b"not a pdf")
    rc = main([
        "--data-dir", str(data_dir), "verify", "--manifest", str(manifest_path),
        "--json",
    ])
    assert rc == 1
    report = json.loads(capsys.readouterr().out)
    assert report["pdf_sha256_matches"] is False


def test_incidents_propose_labels_with_keyword_backend_does_not_crash(tmp_path, corpus):
    data_dir = _judged_data_dir(tmp_path, corpus)
    rc = main([
        "--data-dir", str(data_dir), "incidents", "--threshold", "0.4",
        "--propose-labels", "--backend", "keyword",
    ])
    # DeterministicKeywordBackend cannot propose labels; propose_incident_labels
    # catches that and leaves labels empty rather than crashing the command.
    assert rc == 0


# ---------------------------------------------------------------------------
# 5. demo end to end
# ---------------------------------------------------------------------------


def test_demo_end_to_end(tmp_path, capsys):
    out_dir = tmp_path / "demo-out"
    rc = main(["demo", "--out", str(out_dir)])
    out = capsys.readouterr().out
    assert rc == 0

    assert "keyword heuristic" in out.lower() or "keyword" in out.lower()
    assert "not a language model" in out.lower()
    assert NON_COMPLETENESS_STATEMENT in out
    # The only place completeness is discussed at all is inside the
    # canonical statement itself (which explicitly denies it); nothing else
    # printed should claim the exhibit is exhaustive.
    other_text = out.replace(NON_COMPLETENESS_STATEMENT, "")
    assert "all relevant messages" not in other_text.lower()
    assert "all the relevant" not in other_text.lower()

    pdf_path = out_dir / "exhibit.pdf"
    manifest_path = out_dir / "exhibit.pdf.manifest.json"
    assert pdf_path.exists()
    assert manifest_path.exists()
    assert (out_dir / "coverage.json").exists()

    manifest = json.loads(manifest_path.read_text())
    entry_ids = {e["event_id"] for e in manifest["entries"]}

    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tests.corpus_fixture import load_corpus
    corpus = load_corpus()
    overlap = entry_ids & corpus.relevant_ids
    assert len(overlap) >= 30

    store = EventStore(str(out_dir / "data" / "store.db"))
    report = verify_exhibit(manifest_path, store)
    store.close()
    assert report.ok
    assert report.entries_checked == len(manifest["entries"])


# ---------------------------------------------------------------------------
# 6. unknown / bad input paths
# ---------------------------------------------------------------------------


def test_unknown_and_bad_input_paths(tmp_path, capsys):
    data_dir = tmp_path / "data"

    rc = main([
        "--data-dir", str(data_dir), "ingest",
        str(tmp_path / "does-not-exist.txt"),
    ])
    assert rc == 1
    err = capsys.readouterr().err
    assert "does-not-exist.txt" in err

    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text(
        "timestamp,thread_id,sender,is_me,body\n"
        "2024-01-01 10:00:00,sms:test,Alice,0,hello\n"
    )
    rc = main(["--data-dir", str(data_dir), "ingest", str(bad_csv)])
    assert rc == 1
    err = capsys.readouterr().err
    assert str(bad_csv) in err

    rc = main(["--data-dir", str(data_dir), "issue", "set", "some issue"])
    assert rc == 0
    capsys.readouterr()
    rc = main([
        "--data-dir", str(data_dir), "exhibit", "--out", str(tmp_path / "x.pdf"),
    ])
    assert rc == 1
    err = capsys.readouterr().err
    assert "incidents" in err.lower() or "judge" in err.lower()


# ---------------------------------------------------------------------------
# Flag placement, help, exit codes
# ---------------------------------------------------------------------------


def test_json_flag_works_before_and_after_subcommand(tmp_path, corpus, capsys):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    capsys.readouterr()

    assert main(["--data-dir", str(data_dir), "coverage", "--json"]) == 0
    a = json.loads(capsys.readouterr().out)
    assert main(["--json", "--data-dir", str(data_dir), "coverage"]) == 0
    b = json.loads(capsys.readouterr().out)
    assert main(["--json", "coverage", "--data-dir", str(data_dir)]) == 0
    c = json.loads(capsys.readouterr().out)
    assert a["total_events"] == b["total_events"] == c["total_events"]


def test_no_command_prints_help_and_exits_usage(capsys):
    rc = main([])
    assert rc == 2
    out = capsys.readouterr().out
    assert "exhibit-a" in out.lower()


def test_missing_store_is_operational_error(tmp_path, capsys):
    data_dir = tmp_path / "data"
    rc = main(["--data-dir", str(data_dir), "coverage"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "ingest" in err.lower()


def test_issue_show_before_set_is_operational_error(tmp_path, capsys):
    data_dir = tmp_path / "data"
    rc = main(["--data-dir", str(data_dir), "issue", "show"])
    assert rc == 1


def test_issue_with_no_action_prints_help(tmp_path, capsys):
    data_dir = tmp_path / "data"
    rc = main(["--data-dir", str(data_dir), "issue"])
    assert rc == 2


def test_scripted_backend_judge(tmp_path, corpus, capsys):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    capsys.readouterr()

    responses_path = tmp_path / "scripted.json"
    responses_path.write_text(json.dumps({
        "responses": {},
        "default_response": {"score": 0.1, "rationale": "scripted default"},
    }))
    rc = main([
        "--data-dir", str(data_dir), "judge",
        "--backend", f"scripted:{responses_path}", "--limit", "20",
    ])
    assert rc == 0
    store = EventStore(str(data_dir / "store.db"))
    judgments = store.load_judgments()
    store.close()
    assert judgments
    assert all(abs(j.score - 0.1) < 1e-9 for j in judgments)


def test_no_rationale_reaches_exhibit_output(tmp_path, corpus, capsys):
    """Cross-module invariant M8 owns (see SPEC.md's build-order section):
    a model's rationale text must never appear in a rendered exhibit, no
    matter which backend produced it."""
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    capsys.readouterr()

    sentinel = "RATIONALE_SENTINEL_CLI_TEST"
    store = EventStore(str(data_dir / "store.db"))
    from exhibit_a.retrieve import build_index, get_embedding_backend, retrieve_candidates
    from exhibit_a.types import Issue

    issue = Issue(description=corpus.issue_description)
    backend = get_embedding_backend("offline")
    index = build_index(backend, store.all_events())
    candidates = retrieve_candidates(store, index, issue, limit=60)
    store.close()

    responses = {
        c.event_id: {"score": 0.9, "rationale": sentinel} for c in candidates
    }
    responses_path = tmp_path / "sentinel.json"
    responses_path.write_text(json.dumps({
        "responses": responses,
        "default_response": {"score": 0.9, "rationale": sentinel},
    }))
    assert main([
        "--data-dir", str(data_dir), "judge",
        "--backend", f"scripted:{responses_path}", "--limit", "60",
    ]) == 0

    judge_out = capsys.readouterr()
    # the rationale IS allowed in the judge --json audit view
    assert main([
        "--data-dir", str(data_dir), "judge",
        "--backend", f"scripted:{responses_path}", "--limit", "60", "--json",
    ]) == 0
    audit = json.loads(capsys.readouterr().out)
    assert any(sentinel in j["model_rationale"] for j in audit["judgments"])

    assert main(["--data-dir", str(data_dir), "incidents", "--threshold", "0.5"]) == 0
    capsys.readouterr()

    pdf_path = tmp_path / "sentinel-exhibit.pdf"
    assert main([
        "--data-dir", str(data_dir), "exhibit", "--out", str(pdf_path),
        "--text", "--json-export",
    ]) == 0
    exhibit_stdout = capsys.readouterr().out

    manifest_path = Path(str(pdf_path) + ".manifest.json")
    haystacks = [
        pdf_path.read_bytes(),
        manifest_path.read_bytes(),
        pdf_path.with_suffix(".txt").read_bytes(),
        pdf_path.with_suffix(".json").read_bytes(),
        exhibit_stdout.encode("utf-8"),
    ]
    for haystack in haystacks:
        assert sentinel not in haystack.decode("latin-1", errors="replace")


def test_ollama_backend_rejects_remote_host(tmp_path, corpus):
    data_dir = tmp_path / "data"
    _ingest_corpus(data_dir, corpus)
    _set_issue(data_dir, corpus)
    rc = main([
        "--data-dir", str(data_dir), "judge", "--backend", "ollama",
        "--ollama-base-url", "http://example.com:11434", "--limit", "5",
    ])
    assert rc == 2
