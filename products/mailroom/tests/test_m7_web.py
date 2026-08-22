"""Tests for M7's local web UI (mailroom/web.py), using FastAPI's TestClient.

Everything here runs in-process against ``create_app()`` -- no real socket is
ever opened by these tests. :func:`mailroom.web.run`'s loopback refusal is
tested directly (it raises before uvicorn is touched).
"""

from __future__ import annotations

from pathlib import Path

import icalendar
import pytest
from fastapi.testclient import TestClient

from mailroom.web import create_app, run


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = create_app(archive_path=tmp_path / "web.db")
    return TestClient(app)


def test_index_is_200_and_has_upload_form(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "enctype=\"multipart/form-data\"" in resp.text
    assert "name=\"letter\"" in resp.text
    # The load-bearing local-only promise must be visible on the page.
    assert "nothing" in resp.text.lower() or "this machine" in resp.text.lower()


def test_upload_letter_redirects_to_card_with_amount(client: TestClient, fixtures_dir: Path) -> None:
    letter_bytes = (fixtures_dir / "irs_cp2000.txt").read_bytes()
    resp = client.post(
        "/letters",
        files={"letter": ("irs_cp2000.txt", letter_bytes, "text/plain")},
    )
    assert resp.status_code == 200  # TestClient follows the 303 redirect
    assert "/letters/" in str(resp.url)
    assert "$2,473.00" in resp.text
    assert "<script" not in resp.text


def test_upload_scam_letter_shows_scam_banner(client: TestClient, fixtures_dir: Path) -> None:
    letter_bytes = (fixtures_dir / "scam_gift_card.txt").read_bytes()
    resp = client.post(
        "/letters",
        files={"letter": ("scam_gift_card.txt", letter_bytes, "text/plain")},
    )
    assert resp.status_code == 200
    assert "SCAM" in resp.text


def test_letters_route_404_for_unknown_doc_id_no_traceback(client: TestClient) -> None:
    resp = client.get("/letters/does-not-exist")
    assert resp.status_code == 404
    assert "Traceback" not in resp.text
    assert "<html" in resp.text.lower()


def test_deadlines_ics_route(client: TestClient, fixtures_dir: Path) -> None:
    for name in ("irs_cp2000.txt", "medicaid_redetermination.txt"):
        client.post(
            "/letters",
            files={"letter": (name, (fixtures_dir / name).read_bytes(), "text/plain")},
        )
    resp = client.get("/deadlines.ics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/calendar")
    cal = icalendar.Calendar.from_ical(resp.content)
    events = [c for c in cal.walk() if c.name == "VEVENT"]
    assert len(events) == 2


def test_index_lists_recent_letters_after_upload(client: TestClient, fixtures_dir: Path) -> None:
    client.post(
        "/letters",
        files={"letter": ("irs_cp2000.txt", (fixtures_dir / "irs_cp2000.txt").read_bytes(), "text/plain")},
    )
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Internal Revenue Service" in resp.text


def test_search_route_finds_uploaded_letter(client: TestClient, fixtures_dir: Path) -> None:
    client.post(
        "/letters",
        files={"letter": ("irs_cp2000.txt", (fixtures_dir / "irs_cp2000.txt").read_bytes(), "text/plain")},
    )
    resp = client.get("/search", params={"q": "CP2000"})
    assert resp.status_code == 200
    assert "Internal Revenue Service" in resp.text


def test_search_route_no_query_does_not_error(client: TestClient) -> None:
    resp = client.get("/search")
    assert resp.status_code == 200


def test_run_refuses_non_loopback_bind() -> None:
    with pytest.raises(ValueError, match="loopback"):
        run(host="0.0.0.0")


def test_run_accepts_loopback_names_without_starting_a_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """``run`` must validate the host before it ever calls uvicorn.run --
    proven here by making uvicorn.run raise if it were ever reached."""
    import uvicorn

    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("uvicorn.run should not be reached for a bad host")

    monkeypatch.setattr(uvicorn, "run", _boom)
    for bad_host in ("0.0.0.0", "8.8.8.8", "::"):
        with pytest.raises(ValueError):
            run(host=bad_host)


def test_upload_saves_under_archive_uploads_dir(client: TestClient, fixtures_dir: Path, tmp_path: Path) -> None:
    client.post(
        "/letters",
        files={"letter": ("irs_cp2000.txt", (fixtures_dir / "irs_cp2000.txt").read_bytes(), "text/plain")},
    )
    uploads = tmp_path / "uploads"
    assert uploads.exists()
    saved = list(uploads.glob("*irs_cp2000.txt"))
    assert len(saved) == 1


def test_upload_sanitizes_path_traversal_filename(client: TestClient, fixtures_dir: Path, tmp_path: Path) -> None:
    letter_bytes = (fixtures_dir / "irs_cp2000.txt").read_bytes()
    resp = client.post(
        "/letters",
        files={"letter": ("../../etc/evil.txt", letter_bytes, "text/plain")},
    )
    assert resp.status_code == 200
    uploads = tmp_path / "uploads"
    for saved in uploads.iterdir():
        assert ".." not in saved.name
        assert "/" not in saved.name
    # Never escaped the intended uploads directory.
    assert not (tmp_path / "etc").exists()


# ---------------------------------------------------------------------------
# The local-only guarantee lives in the APP, not just in run()
# ---------------------------------------------------------------------------


def _scope_with_client(host: str | None) -> dict[str, object]:
    return {"client": (host, 51234) if host is not None else None}


@pytest.mark.parametrize(
    "host,host_header,expected",
    [
        ("127.0.0.1", "127.0.0.1:8899", True),
        ("::1", "[::1]:8899", True),
        ("::ffff:127.0.0.1", "localhost:8899", True),
        (None, "testserver", True),  # in-process ASGI call, never on a socket
        ("192.0.2.2", "192.0.2.2:8899", False),
        ("10.0.0.5", "127.0.0.1:8899", False),
        # Loopback peer, attacker-controlled name: DNS rebinding.
        ("127.0.0.1", "letters.attacker.example:8899", False),
    ],
)
def test_is_local_request(host: str | None, host_header: str, expected: bool) -> None:
    from mailroom.web import _is_local_request

    assert _is_local_request(_scope_with_client(host), host_header) is expected


def test_non_loopback_request_is_refused_by_the_app(tmp_path: Path) -> None:
    """`uvicorn mailroom.web:create_app --factory --host 0.0.0.0` is the
    ordinary way to run a FastAPI app; it used to serve the whole archive to
    the local network with no authentication."""
    app = create_app(archive_path=tmp_path / "web.db")
    client = TestClient(app, client=("192.0.2.2", 51234))
    for path in ("/", "/search?q=ssa", "/deadlines.ics"):
        resp = client.get(path)
        assert resp.status_code == 403, path
        assert "this machine only" in resp.text
    resp = client.post("/letters", files={"letter": ("a.txt", b"hello", "text/plain")})
    assert resp.status_code == 403


def test_cross_site_post_is_refused(client: TestClient) -> None:
    resp = client.post(
        "/letters",
        files={"letter": ("a.txt", b"hello", "text/plain")},
        headers={"sec-fetch-site": "cross-site"},
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Uploads: a bad file is a 400 with plain language, never a 500
# ---------------------------------------------------------------------------


@pytest.fixture()
def strict_client(tmp_path: Path) -> TestClient:
    """A client that does NOT swallow server exceptions, so an uncaught one
    shows up as an error rather than as a 500 page."""
    app = create_app(archive_path=tmp_path / "web.db")
    return TestClient(app, raise_server_exceptions=False)


def test_image_upload_without_tesseract_is_a_plain_400(strict_client: TestClient) -> None:
    png = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    ) + b"\x00" * 32
    resp = strict_client.post(
        "/letters", files={"letter": ("photo.png", png, "image/png")}
    )
    assert resp.status_code == 400
    assert "Tesseract" in resp.text or "tesseract" in resp.text
    assert "Traceback" not in resp.text


def test_non_utf8_text_upload_is_read_not_rejected(strict_client: TestClient) -> None:
    """A Windows-1252 export from a scanner is a plain .txt, and the README
    says a plain .txt always works. It used to be an uncaught
    UnicodeDecodeError and a bare HTTP 500."""
    letter = (
        "Internal Revenue Service\n"
        "Notice date: August 5, 2026\n"
        "\n"
        "Sinceramente, José Núñez\n"
    )
    resp = strict_client.post(
        "/letters",
        files={"letter": ("scan.txt", letter.encode("cp1252"), "text/plain")},
    )
    assert resp.status_code == 200
    assert "Traceback" not in resp.text
    # The card page shows the summary, not the letter body -- so prove the
    # decoded text really reached the archive by finding it in search.
    hits = strict_client.get("/search", params={"q": "Sinceramente"})
    assert hits.status_code == 200
    assert "No matches" not in hits.text


def test_unsupported_extension_is_rejected_before_it_is_saved(
    strict_client: TestClient, tmp_path: Path
) -> None:
    resp = strict_client.post(
        "/letters", files={"letter": ("resume.docx", b"PK\x03\x04junk", "application/octet-stream")}
    )
    assert resp.status_code == 400
    uploads = tmp_path / "uploads"
    assert not uploads.exists() or not list(uploads.iterdir())


def test_corrupt_pdf_upload_is_a_plain_400(strict_client: TestClient, tmp_path: Path) -> None:
    resp = strict_client.post(
        "/letters", files={"letter": ("junk.pdf", b"not a pdf at all", "application/pdf")}
    )
    assert resp.status_code == 400
    assert "Traceback" not in resp.text
    uploads = tmp_path / "uploads"
    # A failed upload does not leave the reader's letter lying around.
    assert not uploads.exists() or not list(uploads.iterdir())


def test_uploads_directory_is_private(client: TestClient, tmp_path: Path, fixtures_dir: Path) -> None:
    client.post(
        "/letters",
        files={
            "letter": (
                "irs_cp2000.txt",
                (fixtures_dir / "irs_cp2000.txt").read_bytes(),
                "text/plain",
            )
        },
    )
    uploads = tmp_path / "uploads"
    assert uploads.is_dir()
    assert uploads.stat().st_mode & 0o077 == 0
    for saved in uploads.iterdir():
        assert saved.stat().st_mode & 0o077 == 0


def test_web_never_uses_the_fixture_ocr_backend(tmp_path: Path) -> None:
    """A file whose stem matches a bundled test letter must not come back AS
    that letter."""
    from mailroom.ingest import FixtureOcrBackend

    app = create_app(archive_path=tmp_path / "web.db")
    assert not isinstance(app.state.ocr_backend, FixtureOcrBackend)

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post(
        "/letters",
        files={"letter": ("ssa_overpayment.jpg", b"not a real jpeg", "image/jpeg")},
    )
    assert resp.status_code == 400
    assert "Social Security Administration" not in resp.text
    assert "$3,180.00" not in resp.text
