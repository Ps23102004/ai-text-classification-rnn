r"""M7 web: a local, loopback-only FastAPI UI for Mailroom.

THE MODEL READS. THE CODE DECIDES. This file renders what M5/M6 already
produced; it extracts nothing and decides no verdict itself. Every route is
server-rendered Jinja2 -- no client-side JavaScript is required for any
function, no external stylesheet or script is loaded (inline CSS only), and
nothing here makes an outbound network request of any kind. The only network
traffic this process ever originates is the optional local Ollama call made
by :class:`mailroom.llm.OllamaBackend`, entirely opt-in via ``--llm ollama``,
to ``127.0.0.1`` by default.

Routes (SPEC M7)::

    GET  /                 upload form + recent archived cards
    POST /letters          multipart upload (field "letter") -> build a card,
                            archive it, redirect 303 to its card page
    GET  /letters/{doc_id} render_html(card)
    GET  /search?q=        full-text search over the archive
    GET  /deadlines.ics    every archived deadline, text/calendar

Binding discipline, in two places because one was not enough:

* :func:`run` refuses anything but a loopback host -- ``127.0.0.1``, ``::1``,
  or ``localhost`` -- and raises before uvicorn is ever called, so there is no
  window where this process could bind a non-loopback interface.
* the app itself refuses any request whose peer is not loopback. ``create_app``
  is exported and documented, and ``uvicorn mailroom.web:create_app --factory
  --host 0.0.0.0`` is the ordinary way people run a FastAPI app; it served the
  whole archive -- every letter, searchable, plus an upload form -- to anyone
  on the same Wi-Fi, with no authentication, while printing "nothing you
  upload or search here is sent anywhere else". The middleware makes the
  promise true however the app is started.

Honest gap: an uploaded ``.pdf``/image is OCR'd with
:class:`~mailroom.ingest.TesseractOcrBackend` when the tesseract binary is
installed. It is not installed in this container, so an image upload returns a
400 page naming that as the reason. A plain ``.txt`` upload and a PDF with a
text layer always work, because :func:`mailroom.ingest.load_document` reads
those directly without invoking OCR at all. This app never uses
``FixtureOcrBackend``: it used to, and a file whose stem matched a bundled
test letter was answered with that letter -- a fabricated sender, deadline and
amount on a card naming the user's own upload.

Uploads: the original file is kept under ``<archive dir>/uploads`` so a card
can be rebuilt without asking the reader to re-photograph the letter. That
directory is created ``0700`` and each file ``0600``, and it is the one place
in the product where redaction is deliberately NOT applied -- it holds the
letter as it arrived. The startup banner names the directory for that reason.
"""

from __future__ import annotations

import datetime as dt
import html
import ipaddress
import re
import uuid
from pathlib import Path
from typing import Any

from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import DictLoader, Environment, select_autoescape

from mailroom import config
from mailroom.card import build_action_card, render_html as render_card_html
from mailroom.ingest import (
    SUPPORTED_EXTENSIONS,
    TesseractOcrBackend,
    UnavailableOcrBackend,
    load_document,
)
from mailroom.llm import OllamaBackend, ScriptedBackend
from mailroom.outputs import Archive, build_ics, secure_path
from mailroom.sender import load_registry
from mailroom.types import (
    ActionCard,
    MailroomError,
    OcrUnavailableError,
    SearchHit,
)

__all__ = ["create_app", "run"]

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_NO_LEAK_BANNER = (
    "Mailroom runs entirely on this machine, and only this machine can reach "
    "this page. Nothing you upload or search here is sent anywhere else. Your "
    "letters, and the original file of everything you upload, are kept in a "
    "folder on this computer that only your account can read."
)

_BASE_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 1.5rem 1.25rem 3rem; background: #ffffff; color: #111111;
  font-family: "Segoe UI", Arial, Helvetica, sans-serif; font-size: 18px; line-height: 1.5;
}
main { max-width: 40rem; margin: 0 auto; }
h1 { font-size: 1.5em; margin: 0 0 0.25rem; }
.banner {
  background: #eef4ff; border: 2px solid #1a3d7c; border-radius: 8px;
  padding: 0.6rem 0.9rem; margin: 0.75rem 0 1.5rem; font-size: 0.95em;
}
form.upload {
  border: 2px dashed #666; border-radius: 8px; padding: 1.25rem; margin-bottom: 1.5rem;
}
input[type=file] { display: block; margin: 0.75rem 0; }
button, input[type=submit] {
  background: #1a3d7c; color: #fff; border: none; border-radius: 6px;
  padding: 0.5rem 1rem; font-size: 1em; cursor: pointer;
}
input[type=text] {
  font-size: 1em; padding: 0.4rem 0.6rem; width: 60%; border: 1px solid #888; border-radius: 6px;
}
table { border-collapse: collapse; width: 100%; margin-top: 0.5rem; }
th, td { text-align: left; padding: 0.4rem 0.5rem; border-bottom: 1px solid #ddd; font-size: 0.92em; }
a { color: #1a3d7c; }
.verdict-scam { color: #7a1913; font-weight: bold; }
.verdict-unverified { color: #7a5a00; font-weight: bold; }
.verdict-legit { color: #1b5e20; font-weight: bold; }
.error-page { max-width: 32rem; margin: 3rem auto; text-align: center; }
"""

_INDEX_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Mailroom</title>
<style>{{ css }}</style>
</head>
<body>
<main>
  <h1>Mailroom</h1>
  <div class="banner">{{ banner }}</div>

  <form class="upload" action="/letters" method="post" enctype="multipart/form-data">
    <label for="letter">Add a letter (.txt, .pdf, or an image):</label>
    <input type="file" id="letter" name="letter" required>
    <button type="submit">Read this letter</button>
  </form>

  <form action="/search" method="get">
    <input type="text" name="q" placeholder="Search your letters (e.g. what did SSA send in March)">
    <button type="submit">Search</button>
  </form>

  <h2>Recent letters</h2>
  {% if cards %}
  <table>
    <tr><th>Sender</th><th>Verdict</th><th>Deadline</th><th></th></tr>
    {% for c in cards %}
    <tr>
      <td>{{ c.sender.sender.display_name if c.sender else "Unknown sender" }}</td>
      <td class="verdict-{{ c.scam.verdict.value|lower|replace('likely_', '') }}">{{ c.scam.verdict.value }}</td>
      <td>{{ c.deadline.due_date.isoformat() if c.deadline else "" }}</td>
      <td><a href="/letters/{{ c.doc_id }}">view</a></td>
    </tr>
    {% endfor %}
  </table>
  <p><a href="/deadlines.ics">Download all deadlines (.ics)</a></p>
  {% else %}
  <p>No letters yet. Upload one above to get started.</p>
  {% endif %}
</main>
</body>
</html>
"""

_SEARCH_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Mailroom search</title>
<style>{{ css }}</style>
</head>
<body>
<main>
  <h1>Search</h1>
  <div class="banner">{{ banner }}</div>
  <form action="/search" method="get">
    <input type="text" name="q" value="{{ q }}">
    <button type="submit">Search</button>
  </form>
  {% if hits %}
  <table>
    <tr><th>Title</th><th>Snippet</th></tr>
    {% for h in hits %}
    <tr>
      <td><a href="/letters/{{ h.doc_id }}">{{ h.title }}</a></td>
      <td>{{ h.snippet }}</td>
    </tr>
    {% endfor %}
  </table>
  {% else %}
  <p>No matches for "{{ q }}".</p>
  {% endif %}
  <p><a href="/">Back</a></p>
</main>
</body>
</html>
"""

_ERROR_TEMPLATE = """
<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Mailroom - {{ status }}</title><style>{{ css }}</style></head>
<body>
<main class="error-page">
  <h1>{{ status }}</h1>
  <p>{{ message }}</p>
  <p><a href="/">Back to Mailroom</a></p>
</main>
</body>
</html>
"""

_env = Environment(
    loader=DictLoader(
        {
            "index.html": _INDEX_TEMPLATE,
            "search.html": _SEARCH_TEMPLATE,
            "error.html": _ERROR_TEMPLATE,
        }
    ),
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=True),
)


def _sanitize_filename(name: str) -> str:
    """A safe, collision-resistant basename for a saved upload.

    Strips any path components, keeps only ``[A-Za-z0-9._-]``, and prefixes a
    short random token so two uploads of ``letter.txt`` never collide.
    """
    base = Path(name or "letter").name
    cleaned = _SAFE_NAME_RE.sub("_", base) or "letter"
    return f"{uuid.uuid4().hex[:8]}_{cleaned}"


def _error_response(status: int, message: str) -> HTMLResponse:
    body = _env.get_template("error.html").render(css=_BASE_CSS, status=status, message=message)
    return HTMLResponse(content=body, status_code=status)


def _peer_address(scope: Any) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The request's network peer, or None when there is no TCP peer at all.

    ``None`` covers an in-process ASGI call (a ``TestClient``, an embedding
    application): those did not arrive over a socket, so there is no remote
    machine to keep out. A real server always records an IP here.
    """
    client = scope.get("client")
    if not client:
        return None
    try:
        address = ipaddress.ip_address(str(client[0]).split("%")[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _hostname_of(host_header: str) -> str:
    """The hostname part of a ``Host:`` header, without port or brackets."""
    host = host_header.strip()
    if host.startswith("["):  # [::1]:8899
        return host[1 : host.find("]")] if "]" in host else host[1:]
    return host.rsplit(":", 1)[0] if ":" in host else host


def _is_local_request(scope: Any, host_header: str) -> bool:
    """True when the request came from this machine, for this machine.

    ``run()`` refuses a non-loopback bind, but ``create_app`` is exported,
    documented, and an ordinary FastAPI app -- ``uvicorn mailroom.web:create_app
    --factory --host 0.0.0.0`` served the entire archive to the LAN with no
    auth, while the startup banner told the user "nothing you upload or search
    here is sent anywhere else". The guarantee has to live in the app, not in
    one launcher.

    Two checks, because they stop different things. The PEER address stops
    another machine on the coffee-shop Wi-Fi. The ``Host`` header stops DNS
    rebinding: a browser on this same machine, pointed at a name the attacker
    controls that resolves to 127.0.0.1, connects from a loopback peer and
    would otherwise be able to read every letter.
    """
    peer = _peer_address(scope)
    if peer is None:
        return True  # in-process call: never crossed a network
    if not peer.is_loopback:
        return False
    return _hostname_of(host_header) in _LOOPBACK_HOSTS


def _ocr_for_web() -> Any:
    """Real OCR when tesseract is installed; otherwise a backend that says so.

    Never the fixture backend. This app used to hardcode
    ``FixtureOcrBackend()``, which answers any upload whose stem matches a
    bundled test letter WITH that letter -- a complete, confident card built
    from a document the user never supplied.
    """
    try:
        return TesseractOcrBackend()
    except OcrUnavailableError as exc:
        return UnavailableOcrBackend(str(exc))


def create_app(*, archive_path: Path | None = None, llm: str = "scripted") -> FastAPI:
    """Build the Mailroom FastAPI app. Bound to nothing until :func:`run` is
    called (or a test's ``TestClient`` drives it in-process) -- this function
    itself never opens a socket."""
    resolved_archive_path = Path(archive_path) if archive_path is not None else config.DEFAULT_ARCHIVE_PATH
    uploads_dir = resolved_archive_path.parent / "uploads"

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        print("=" * 64)
        print("Mailroom local web UI")
        print(_NO_LEAK_BANNER)
        print(f"Letters and the archive are stored under {resolved_archive_path.parent}")
        print("=" * 64)
        yield

    app = FastAPI(title="Mailroom", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.archive_path = resolved_archive_path
    app.state.uploads_dir = uploads_dir
    app.state.registry = load_registry()
    app.state.ocr_backend = _ocr_for_web()
    app.state.llm_backend = ScriptedBackend() if llm != "ollama" else OllamaBackend()

    @app.middleware("http")
    async def _loopback_only(request: Request, call_next):  # noqa: ANN001
        """Refuse every request that did not come from this machine.

        The whole product promise is that letters never leave the machine.
        Enforcing that only inside :func:`run` left the ordinary
        ``uvicorn ... --host 0.0.0.0`` invocation serving the archive to the
        local network.
        """
        if not _is_local_request(request.scope, request.headers.get("host", "")):
            return _error_response(
                403,
                "Mailroom serves this machine only. This request came from "
                "another computer and was refused.",
            )
        # Defence in depth against a cross-site form post from a page the user
        # happens to be visiting. Browsers always send Sec-Fetch-Site; command
        # line clients send nothing, and are not the threat here.
        fetch_site = request.headers.get("sec-fetch-site")
        if request.method not in ("GET", "HEAD") and fetch_site not in (
            None,
            "same-origin",
            "none",
        ):
            return _error_response(
                403, "Mailroom only accepts uploads made from its own pages."
            )
        return await call_next(request)

    def _archive() -> Archive:
        return Archive(app.state.archive_path)

    def _verdict_cards(archive: Archive) -> list[ActionCard]:
        return archive.all_cards()

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        with _archive() as archive:
            cards = _verdict_cards(archive)[:20]
        body = _env.get_template("index.html").render(
            css=_BASE_CSS, banner=_NO_LEAK_BANNER, cards=cards
        )
        return HTMLResponse(content=body)

    @app.post("/letters")
    async def upload_letter(letter: UploadFile = File(...)) -> Response:
        """Read one uploaded letter, archive it, and redirect to its card.

        Every failure here used to be an uncaught exception: a phone photo
        (``FileNotFoundError`` from the fixture OCR backend), a Windows-1252
        ``.txt`` (``UnicodeDecodeError``), a corrupt PDF -- each produced a
        bare HTTP 500 stack-trace page for a reader the product describes as
        80 years old or not a confident English speaker, and left the file
        sitting in ``~/.mailroom/uploads`` with no mention of it anywhere.
        """
        raw_name = letter.filename or "letter.txt"
        suffix = Path(raw_name).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            return _error_response(
                400,
                "Mailroom cannot read that kind of file. It reads text files "
                "(.txt), PDFs, and photos of letters "
                f"({', '.join(sorted(SUPPORTED_EXTENSIONS))}).",
            )

        uploads_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        secure_path(uploads_dir, 0o700)
        dest = uploads_dir / _sanitize_filename(raw_name)
        dest.write_bytes(await letter.read())
        secure_path(dest, 0o600)

        try:
            doc = load_document(dest, app.state.ocr_backend)
            card = build_action_card(
                doc, llm=app.state.llm_backend, registry=app.state.registry
            )
            with _archive() as archive:
                archive.add_card(card, doc.text)
        except OcrUnavailableError:
            dest.unlink(missing_ok=True)
            return _error_response(
                400,
                "Mailroom could not read this image. Reading photos of letters "
                "needs the Tesseract OCR program installed on this machine. "
                "A text file (.txt) or a PDF that already contains text works "
                "without it.",
            )
        except MailroomError as exc:
            dest.unlink(missing_ok=True)
            return _error_response(400, str(exc))
        except Exception:  # noqa: BLE001 -- one bad upload is not a crash
            dest.unlink(missing_ok=True)
            return _error_response(
                400,
                "Mailroom could not read this file. It may be damaged, or it "
                "may be a kind of document Mailroom does not understand. Try "
                "a photo of the letter, or a PDF.",
            )

        return RedirectResponse(url=f"/letters/{card.doc_id}", status_code=303)

    @app.get("/letters/{doc_id}", response_class=HTMLResponse)
    def show_letter(doc_id: str) -> HTMLResponse:
        with _archive() as archive:
            card = archive.get_card(doc_id)
        if card is None:
            return _error_response(404, f"No letter with id {html.escape(doc_id)} in the archive.")
        return HTMLResponse(content=render_card_html(card))

    @app.get("/search", response_class=HTMLResponse)
    def search(q: str = "") -> HTMLResponse:
        hits: list[SearchHit] = []
        if q.strip():
            with _archive() as archive:
                hits = archive.search(q)
        body = _env.get_template("search.html").render(
            css=_BASE_CSS, banner=_NO_LEAK_BANNER, q=q, hits=hits
        )
        return HTMLResponse(content=body)

    @app.get("/deadlines.ics")
    def deadlines_ics() -> Response:
        today = dt.date.today()
        with _archive() as archive:
            cards = archive.all_cards(as_of=today)
        return Response(
            content=build_ics(cards, as_of=today), media_type="text/calendar"
        )

    @app.exception_handler(404)
    async def not_found(request: Request, exc: Any) -> HTMLResponse:  # noqa: ARG001
        return _error_response(404, "That page does not exist.")

    @app.exception_handler(MailroomError)
    async def mailroom_error(request: Request, exc: MailroomError) -> HTMLResponse:  # noqa: ARG001
        return _error_response(400, str(exc))

    return app


def run(host: str = config.DEFAULT_WEB_HOST, port: int = config.DEFAULT_WEB_PORT) -> None:
    """Start the web UI. Refuses to bind anything but loopback.

    Raises ``ValueError`` before touching uvicorn (and therefore before any
    socket is opened) if ``host`` is not one of ``127.0.0.1``, ``::1``, or
    ``localhost``.
    """
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"Mailroom binds loopback only (got {host!r}); "
            f"use one of {sorted(_LOOPBACK_HOSTS)}"
        )
    import uvicorn

    print("=" * 64)
    print(f"Mailroom starting at http://{host}:{port}")
    print(_NO_LEAK_BANNER)
    print("=" * 64)
    uvicorn.run(create_app(), host=host, port=port)
