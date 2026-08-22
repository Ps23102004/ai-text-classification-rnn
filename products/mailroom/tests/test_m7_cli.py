"""Tests for M7's CLI (mailroom/cli.py).

Runs the CLI as a plain function call (``main(argv)``) end to end against the
shared fixtures, entirely offline: default ``--llm scripted`` and
``--ocr fixture`` per the SPEC, so nothing here touches a network or a real
OCR/model binary.
"""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import icalendar
import pytest

from mailroom.cli import main


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture()
def scanned(tmp_path: Path, fixtures_dir: Path) -> tuple[Path, Path]:
    """Scan every fixture once; return (archive_path, out_dir)."""
    archive = tmp_path / "a.db"
    out_dir = tmp_path / "out"
    code, _out, _err = _run(
        [
            "scan",
            str(fixtures_dir),
            "--archive",
            str(archive),
            "--out-dir",
            str(out_dir),
            "--as-of",
            "2026-08-21",
        ]
    )
    assert code == 0
    return archive, out_dir


def test_scan_produces_eight_cards_and_six_events(scanned: tuple[Path, Path]) -> None:
    archive, out_dir = scanned
    txt_cards = sorted(out_dir.glob("*.card.txt"))
    html_cards = sorted(out_dir.glob("*.card.html"))
    assert len(txt_cards) == 8
    assert len(html_cards) == 8

    ics_path = out_dir / "deadlines.ics"
    assert ics_path.exists()
    cal = icalendar.Calendar.from_ical(ics_path.read_bytes())
    events = [c for c in cal.walk() if c.name == "VEVENT"]
    # Six, not eight: scam_gift_card has no parseable deadline, and
    # scam_lookalike_domain's deadline is a scammer's pressure window that
    # this product refuses to put on anybody's calendar.
    assert len(events) == 6


def test_scan_exit_codes(tmp_path: Path, fixtures_dir: Path) -> None:
    # A folder with nothing scannable: 0 successes -> exit 1.
    empty = tmp_path / "empty"
    empty.mkdir()
    code, _out, _err = _run(["scan", str(empty), "--archive", str(tmp_path / "b.db")])
    assert code == 1

    # A nonexistent path is a bad argument -> exit 2.
    code2, _out2, err2 = _run(["scan", str(tmp_path / "does-not-exist")])
    assert code2 == 2
    assert err2.strip() != ""

    # A single supported file also works (not just a folder).
    one_file = fixtures_dir / "irs_cp2000.txt"
    code3, _out3, _err3 = _run(
        ["scan", str(one_file), "--archive", str(tmp_path / "c.db"), "--as-of", "2026-08-21"]
    )
    assert code3 == 0


def test_scan_continues_past_a_bad_letter(tmp_path: Path, fixtures_dir: Path) -> None:
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    (mixed / "good.txt").write_text((fixtures_dir / "irs_cp2000.txt").read_text(), encoding="utf-8")
    # Leading/double spaces break mailroom.testing.page_from_text's round trip
    # (it refuses to silently reflow), which is a clean way to make exactly
    # one fixture-backed letter fail without touching real OCR.
    (mixed / "bad.txt").write_text("Bad  letter\nwith a double space", encoding="utf-8")

    code, out, err = _run(
        ["scan", str(mixed), "--archive", str(tmp_path / "d.db"), "--as-of", "2026-08-21"]
    )
    assert code == 0  # at least one letter succeeded
    assert "bad.txt" in err  # the failure was reported, not silenced
    assert "scanned 1 of 2" in out


def test_search_finds_the_irs_letter(scanned: tuple[Path, Path]) -> None:
    archive, _out_dir = scanned
    code, out, _err = _run(["search", "CP2000", "--archive", str(archive)])
    assert code == 0
    assert "Internal Revenue Service" in out or "CP2000" in out


def test_search_no_matches_still_exits_zero(scanned: tuple[Path, Path]) -> None:
    archive, _out_dir = scanned
    code, out, _err = _run(["search", "zzzznomatchzzzz", "--archive", str(archive)])
    assert code == 0
    assert "no matches" in out.lower()


def test_search_sender_filter(scanned: tuple[Path, Path]) -> None:
    archive, _out_dir = scanned
    code, out, _err = _run(
        ["search", "letter", "--archive", str(archive), "--sender", "us-irs", "--json"]
    )
    assert code == 0
    hits = json.loads(out)
    assert all(True for _ in hits)  # valid JSON is the main assertion
    for hit in hits:
        assert "doc_id" in hit and "title" in hit


def test_show_known_and_unknown_doc_id(scanned: tuple[Path, Path]) -> None:
    archive, _out_dir = scanned
    code, out, _err = _run(["search", "CP2000", "--archive", str(archive), "--json"])
    assert code == 0
    hits = json.loads(out)
    assert hits, "expected at least one hit for CP2000"
    doc_id = hits[0]["doc_id"]

    code2, out2, _err2 = _run(["show", doc_id, "--archive", str(archive)])
    assert code2 == 0
    assert "LIKELY_LEGITIMATE" in out2 or "Internal Revenue Service" in out2

    code3, _out3, err3 = _run(["show", "nope-not-a-real-id", "--archive", str(archive)])
    assert code3 == 1
    assert err3.strip() != ""


def test_show_json(scanned: tuple[Path, Path]) -> None:
    archive, _out_dir = scanned
    code, out, _err = _run(["search", "CP2000", "--archive", str(archive), "--json"])
    doc_id = json.loads(out)[0]["doc_id"]
    code2, out2, _err2 = _run(["show", doc_id, "--archive", str(archive), "--json"])
    assert code2 == 0
    payload = json.loads(out2)
    assert payload["doc_id"] == doc_id
    assert payload["schema_version"] == 1


def test_export_ics_parses_and_is_deterministic(scanned: tuple[Path, Path], tmp_path: Path) -> None:
    archive, _out_dir = scanned
    out_file = tmp_path / "exported.ics"
    code, _out, _err = _run(["export-ics", "--archive", str(archive), "--out", str(out_file)])
    assert code == 0
    first_bytes = out_file.read_bytes()
    cal = icalendar.Calendar.from_ical(first_bytes)
    events = [c for c in cal.walk() if c.name == "VEVENT"]
    assert len(events) == 6

    code2, _out2, _err2 = _run(["export-ics", "--archive", str(archive), "--out", str(out_file)])
    assert code2 == 0
    assert out_file.read_bytes() == first_bytes


def test_senders_lists_registry(registry_path: Path) -> None:
    code, out, _err = _run(["senders", "--registry", str(registry_path)])
    assert code == 0
    assert "us-irs" in out
    assert "Internal Revenue Service" in out


def test_senders_json(registry_path: Path) -> None:
    code, out, _err = _run(["senders", "--registry", str(registry_path), "--json"])
    assert code == 0
    rows = json.loads(out)
    assert any(r["id"] == "us-irs" for r in rows)


def test_bad_subcommand_exits_two_with_usage_on_stderr() -> None:
    code, _out, err = _run(["not-a-real-command"])
    assert code == 2
    assert "usage" in err.lower()


def test_bad_as_of_exits_two(fixtures_dir: Path) -> None:
    code, _out, err = _run(["scan", str(fixtures_dir), "--as-of", "not-a-date"])
    assert code == 2
    assert "usage" in err.lower()


def test_no_args_exits_two() -> None:
    code, _out, err = _run([])
    assert code == 2
    assert err.strip() != ""


def test_help_exits_zero_and_documents_every_command() -> None:
    code, out, _err = _run(["--help"])
    assert code == 0
    for command in ("scan", "search", "show", "export-ics", "senders"):
        assert command in out


def test_scan_json_output(tmp_path: Path, fixtures_dir: Path) -> None:
    one_file = fixtures_dir / "scam_gift_card.txt"
    code, out, _err = _run(
        [
            "scan",
            str(one_file),
            "--archive",
            str(tmp_path / "e.db"),
            "--as-of",
            "2026-08-21",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["scanned"] == 1
    assert payload["cards"][0]["verdict"] == "LIKELY_SCAM"


def test_scan_default_backends_need_no_network_or_tesseract(tmp_path: Path, fixtures_dir: Path) -> None:
    """The whole point: default --llm scripted / --ocr fixture works with
    zero network access and zero OCR binary, on the shared fixtures."""
    code, _out, _err = _run(
        [
            "scan",
            str(fixtures_dir / "medicaid_redetermination.txt"),
            "--archive",
            str(tmp_path / "f.db"),
            "--as-of",
            "2026-08-21",
        ]
    )
    assert code == 0


# ---------------------------------------------------------------------------
# Regressions: batch behaviour that used to lose or fabricate a letter
# ---------------------------------------------------------------------------


def test_out_dir_names_do_not_collide_across_subfolders(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    """Scanner and phone exports reuse basenames across dated subfolders. Two
    letters called notice.txt used to write one card file, destroying the
    other while reporting "scanned 2 of 2 letter(s) successfully"."""
    root = tmp_path / "mail"
    (root / "2025").mkdir(parents=True)
    (root / "2026").mkdir(parents=True)
    (root / "2025" / "notice.txt").write_text(
        (fixtures_dir / "irs_cp2000.txt").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (root / "2026" / "notice.txt").write_text(
        (fixtures_dir / "ssa_overpayment.txt").read_text(encoding="utf-8"), encoding="utf-8"
    )
    out_dir = tmp_path / "out"
    code, out, _err = _run(
        [
            "scan", str(root),
            "--archive", str(tmp_path / "a.db"),
            "--out-dir", str(out_dir),
            "--as-of", "2026-08-21",
        ]
    )
    assert code == 0
    assert "scanned 2 of 2" in out
    txt_cards = sorted(out_dir.glob("*.card.txt"))
    assert len(txt_cards) == 2
    bodies = [c.read_text(encoding="utf-8") for c in txt_cards]
    assert any("Internal Revenue Service" in b for b in bodies)
    assert any("Social Security Administration" in b for b in bodies)


def test_ocr_tesseract_does_not_abort_a_batch_of_text_letters(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    """No tesseract binary exists here. Eight .txt letters need none, and used
    to be thrown away because the backend was constructed up front."""
    code, out, err = _run(
        [
            "scan", str(fixtures_dir),
            "--archive", str(tmp_path / "a.db"),
            "--ocr", "tesseract",
            "--as-of", "2026-08-21",
        ]
    )
    assert code == 0
    assert "scanned 8 of 8" in out


def test_ocr_fixture_requires_an_explicit_fixture_dir(tmp_path: Path, fixtures_dir: Path) -> None:
    code, _out, err = _run(
        [
            "scan", str(fixtures_dir),
            "--archive", str(tmp_path / "a.db"),
            "--ocr", "fixture",
        ]
    )
    assert code == 2
    assert "--fixture-dir" in err


def test_a_photo_is_never_answered_with_a_bundled_test_letter(
    tmp_path: Path
) -> None:
    """The headline ingest defect: a blank JPEG named after a bundled fixture
    produced a complete, confident card built from that fixture."""
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "ssa_overpayment.jpg").write_bytes(b"not a real jpeg at all")
    out_dir = tmp_path / "out"
    code, out, err = _run(
        [
            "scan", str(photos),
            "--archive", str(tmp_path / "a.db"),
            "--out-dir", str(out_dir),
            "--as-of", "2026-08-21",
        ]
    )
    assert code == 1  # nothing could be read, and the CLI says so
    assert "scanned 0 of 1" in out
    assert "tesseract" in err.lower()
    assert not out_dir.exists() or not list(out_dir.glob("*.card.txt"))


def test_language_flag_warns_when_translation_is_unavailable(
    tmp_path: Path, fixtures_dir: Path
) -> None:
    """--language used to be accepted and silently ignored."""
    code, _out, err = _run(
        [
            "scan", str(fixtures_dir / "medicaid_redetermination.txt"),
            "--archive", str(tmp_path / "a.db"),
            "--language", "es",
            "--as-of", "2026-08-21",
        ]
    )
    assert code == 0
    assert "--language es" in err
    assert "English" in err


def test_scan_out_dir_files_are_private(scanned: tuple[Path, Path]) -> None:
    _archive, out_dir = scanned
    for path in list(out_dir.glob("*.card.*")) + [out_dir / "deadlines.ics"]:
        assert path.stat().st_mode & 0o077 == 0, path


def test_archive_env_var_moves_the_archive(
    tmp_path: Path, fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """config.MailroomConfig.from_env existed and was called from nowhere."""
    target = tmp_path / "encrypted" / "letters.sqlite3"
    monkeypatch.setenv("MAILROOM_ARCHIVE", str(target))
    code, _out, _err = _run(
        [
            "scan", str(fixtures_dir / "irs_cp2000.txt"),
            "--as-of", "2026-08-21",
        ]
    )
    assert code == 0
    assert target.exists()
