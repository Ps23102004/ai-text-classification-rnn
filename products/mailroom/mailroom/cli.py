r"""M7 CLI: the offline command line for Mailroom.

THE MODEL READS. THE CODE DECIDES. This file orchestrates modules M1
(ingest), M2 (sender), M4 (llm), M5 (outputs), and M6 (card) -- it never
extracts a fact, decides a verdict, or writes a sentence itself. Its only
jobs are: parse arguments, pick backends, walk a folder of letters, and print
or write what M6/M5 produced.

Commands (SPEC M7)::

    mailroom scan PATH [--archive PATH] [--out-dir DIR] [--language LANG]
                        [--llm scripted|ollama] [--ocr fixture|tesseract]
                        [--as-of YYYY-MM-DD] [--json]
    mailroom search QUERY [--archive PATH] [--sender ID] [--json]
    mailroom show DOC_ID [--archive PATH] [--json]
    mailroom export-ics [--archive PATH] [--out FILE]
    mailroom senders [--registry PATH] [--json]

Defaults matter here more than anywhere else in the product. ``--llm
scripted`` is the default, so ``mailroom scan letters/`` works end to end on a
machine with no Ollama daemon -- which is exactly this container. The scripted
backend is not a toy: it repeats only strings deterministic code already
produced, and its output goes through the same validator a real model's does.

``--ocr`` defaults to ``tesseract`` and NOT to the fixture backend, which is
test scaffolding and now requires an explicit ``--fixture-dir``. As the CLI
default it silently answered any photo whose filename stem matched a bundled
test letter WITH that letter: a blank JPEG named ``ssa_overpayment.jpg``
produced a confident card asserting SSA wanted $3,180.00 by September 2, none
of it from the user's file.

Exit codes are meaningful, not decorative: ``scan`` returns 0 if at least one
letter succeeded, 1 if none did (even with zero fatal errors -- an empty
folder is not success), and 2 for a bad invocation (bad path, bad flag, a
malformed ``--as-of``). ``show`` returns 1 for an unknown doc id. Every other
command returns 0 even on an empty result (``search`` with zero hits prints
"no matches" and still exits 0 -- a query that found nothing is not a CLI
failure).

Honest gap: ``--llm ollama`` and ``--ocr tesseract`` are wired to the real
backends (:class:`~mailroom.llm.OllamaBackend`,
:class:`~mailroom.ingest.TesseractOcrBackend`) and cannot work in this
container, because neither an Ollama daemon nor a tesseract binary is
installed here. Both degrade rather than abort, and that is the tested path:

* no tesseract -> :class:`~mailroom.ingest.UnavailableOcrBackend`, so every
  ``.txt`` and text-layer PDF in the folder still produces a card and only the
  image files fail, one stderr line each. Constructing the real backend up
  front used to abort the whole run before reading anything.
* no Ollama daemon -> ``classify_blocks`` labels every block ``OTHER`` and the
  summarizer falls back to its deterministic template, so the letter still
  gets a complete card with its computed deadline. Every number on a card is
  produced by code, so a missing model costs legibility, not correctness.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mailroom import config
from mailroom.card import build_action_card, render_text
from mailroom.ingest import (
    SUPPORTED_EXTENSIONS,
    FixtureOcrBackend,
    TesseractOcrBackend,
    UnavailableOcrBackend,
    discover_files,
    load_document,
)
from mailroom.llm import OllamaBackend, ScriptedBackend
from mailroom.outputs import (
    Archive,
    ArgosTranslationBackend,
    IdentityTranslationBackend,
    build_ics,
    secure_path,
)
from mailroom.sender import load_registry
from mailroom.types import (
    ActionCard,
    LlmBackend,
    MailroomError,
    OcrBackend,
    OcrUnavailableError,
    Sender,
    TranslationBackend,
    TranslationUnavailableError,
)

__all__ = ["main", "build_parser"]


# ---------------------------------------------------------------------------
# Backend factories -- the only place a CLI flag becomes a concrete adapter.
# ---------------------------------------------------------------------------


def _llm_backend(name: str, *, ollama_host: str | None = None) -> LlmBackend:
    if name == "scripted":
        return ScriptedBackend()
    if name == "ollama":
        return OllamaBackend(**({"host": ollama_host} if ollama_host else {}))
    raise ValueError(f"unknown --llm backend: {name!r}")


def _ocr_backend(name: str, fixture_dir: Path | None = None) -> OcrBackend:
    """Resolve ``--ocr`` to a backend, NEVER aborting the batch.

    ``tesseract`` degrades to :class:`UnavailableOcrBackend` when the binary is
    missing, instead of raising at construction: ``.txt`` letters and
    born-digital PDFs never call an OCR backend at all, so a missing tesseract
    must not stop the eight text files in the folder from being read. Only the
    files that genuinely need OCR then fail, one stderr line each.

    ``fixture`` is test scaffolding and requires an explicit ``--fixture-dir``.
    It used to be the default, silently answering a user's photo with a
    same-named letter from the repository's test corpus.
    """
    if name == "fixture":
        if fixture_dir is None:
            raise MailroomError(
                "--ocr fixture is test scaffolding and needs --fixture-dir DIR "
                "naming the folder of .txt transcripts to read instead of "
                "images. For real letters use --ocr tesseract."
            )
        if not Path(fixture_dir).is_dir():
            raise MailroomError(f"--fixture-dir is not a folder: {fixture_dir}")
        return FixtureOcrBackend(Path(fixture_dir))
    if name == "tesseract":
        try:
            return TesseractOcrBackend()
        except OcrUnavailableError as exc:
            return UnavailableOcrBackend(str(exc))
    raise ValueError(f"unknown --ocr backend: {name!r}")


def _translator(language: str) -> tuple[TranslationBackend | None, str | None]:
    """(backend, warning). ``--language`` used to be accepted and ignored.

    English needs no translator. Any other language needs argostranslate and a
    language pack; when those are missing the card is still produced, in
    English, and the caller prints the warning -- silently ignoring a flag an
    immigrant family set is worse than having no flag.
    """
    if language == "en":
        return IdentityTranslationBackend(), None
    try:
        return ArgosTranslationBackend(), None
    except TranslationUnavailableError as exc:
        return None, (
            f"--language {language} requested, but offline translation is not "
            f"available: {exc} Cards will be written in English."
        )


def _parse_iso_date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid --as-of date {value!r}: expected YYYY-MM-DD"
        ) from exc


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    # MAILROOM_* environment variables become the FLAG DEFAULTS. config.py has
    # always been able to read them and nothing ever called it, so a user who
    # set MAILROOM_ARCHIVE to move their letters onto an encrypted volume
    # silently kept writing to ~/.mailroom.
    cfg = config.MailroomConfig.from_env()
    parser = argparse.ArgumentParser(
        prog="mailroom",
        description=(
            "Mailroom: an offline reader for official mail. Everything runs "
            "on this machine; nothing is uploaded anywhere."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    scan = subparsers.add_parser(
        "scan", help="Read every letter under PATH and produce an action card for each."
    )
    scan.add_argument("path", metavar="PATH", help="A letter file, or a folder of letters.")
    scan.add_argument(
        "--archive", type=Path, default=cfg.archive_path,
        help=f"SQLite archive path (default: {cfg.archive_path}; $MAILROOM_ARCHIVE).",
    )
    scan.add_argument(
        "--out-dir", type=Path, default=None,
        help=(
            "Write <stem>.<id>.card.txt, <stem>.<id>.card.html per letter, "
            "plus one deadlines.ics for the batch."
        ),
    )
    scan.add_argument(
        "--language", default=cfg.language,
        help=(
            f"Card language (default: {cfg.language}; $MAILROOM_LANGUAGE). "
            "Anything but 'en' needs argostranslate and a language pack; "
            "without them Mailroom says so and writes the card in English."
        ),
    )
    scan.add_argument(
        "--llm", choices=["scripted", "ollama"], default="scripted",
        help="LLM backend (default: scripted -- no network, no model weights).",
    )
    scan.add_argument(
        "--ocr", choices=["tesseract", "fixture"], default="tesseract",
        help=(
            "OCR backend for images and scanned PDFs (default: tesseract). "
            ".txt letters and PDFs with a text layer never use it. 'fixture' "
            "is test scaffolding and requires --fixture-dir."
        ),
    )
    scan.add_argument(
        "--fixture-dir", type=Path, default=None,
        help="Folder of .txt transcripts for --ocr fixture (test scaffolding).",
    )
    scan.add_argument(
        "--as-of", type=_parse_iso_date, default=None, metavar="YYYY-MM-DD",
        help="Date to compute 'days from now' against (default: today).",
    )
    scan.add_argument(
        "--registry", type=Path, default=None,
        help="Sender registry path (default: bundled; $MAILROOM_REGISTRY).",
    )
    scan.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of text.")

    search = subparsers.add_parser("search", help="Full-text search the archive.")
    search.add_argument("query", metavar="QUERY")
    search.add_argument("--archive", type=Path, default=cfg.archive_path)
    search.add_argument("--sender", default=None, metavar="ID", help="Filter to one sender id.")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--json", action="store_true")

    show = subparsers.add_parser("show", help="Print one archived letter's action card.")
    show.add_argument("doc_id", metavar="DOC_ID")
    show.add_argument("--archive", type=Path, default=cfg.archive_path)
    show.add_argument("--json", action="store_true")

    export_ics = subparsers.add_parser("export-ics", help="Export every archived deadline as an .ics feed.")
    export_ics.add_argument("--archive", type=Path, default=cfg.archive_path)
    export_ics.add_argument("--out", type=Path, default=Path("deadlines.ics"))

    senders = subparsers.add_parser("senders", help="List the bundled sender registry.")
    senders.add_argument("--registry", type=Path, default=None)
    senders.add_argument("--json", action="store_true")

    return parser


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def _files_for_path(path: Path) -> list[Path] | str:
    """Resolve PATH to a sorted file list, or an error message string."""
    if path.is_dir():
        return discover_files(path)
    if path.is_file():
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return f"unsupported file type: {path} (supported: {sorted(SUPPORTED_EXTENSIONS)})"
        return [path]
    return f"no such file or folder: {path}"


def _write_out_dir(card: ActionCard, stem: str, out_dir: Path) -> list[Path]:
    """Write one letter's two card files, named so they cannot collide.

    ``discover_files`` walks recursively and scanner exports routinely reuse
    basenames across dated subfolders, so keying the output on the bare stem
    silently destroyed one letter's card while reporting both as scanned. The
    short doc id makes the name unique per letter and stable across re-scans.
    """
    from mailroom.card import render_html

    out_dir.mkdir(parents=True, exist_ok=True)
    secure_path(out_dir, 0o700)
    base = f"{stem}.{card.doc_id[:8]}"
    written: list[Path] = []
    for suffix, body in (
        ("card.txt", render_text(card)),
        ("card.html", render_html(card)),
    ):
        path = out_dir / f"{base}.{suffix}"
        path.write_text(body, encoding="utf-8")
        secure_path(path, 0o600)
        written.append(path)
    return written


def _cmd_scan(args: argparse.Namespace) -> int:
    path = Path(args.path)
    files = _files_for_path(path)
    if isinstance(files, str):
        print(f"mailroom scan: {files}", file=sys.stderr)
        return 2

    try:
        ocr = _ocr_backend(args.ocr, getattr(args, "fixture_dir", None))
        llm = _llm_backend(args.llm, ollama_host=config.MailroomConfig.from_env().ollama_host)
        registry = load_registry(args.registry)
    except MailroomError as exc:
        print(f"mailroom scan: {exc}", file=sys.stderr)
        return 2

    translator, translation_warning = _translator(args.language)
    if translation_warning is not None:
        print(f"mailroom scan: {translation_warning}", file=sys.stderr)

    as_of = args.as_of or dt.date.today()
    cards: list[ActionCard] = []
    results: list[dict[str, Any]] = []
    total = len(files)

    with Archive(args.archive) as archive:
        for index, file_path in enumerate(files, start=1):
            print(f"[{index}/{total}] {file_path} ...", file=sys.stderr)
            try:
                doc = load_document(file_path, ocr)
                card = build_action_card(
                    doc,
                    llm=llm,
                    registry=registry,
                    translator=translator,
                    language=args.language,
                    as_of=as_of,
                )
                archive.add_card(card, doc.text)
            except MailroomError as exc:
                print(f"mailroom scan: {file_path}: {exc}", file=sys.stderr)
                continue
            except Exception as exc:  # noqa: BLE001 -- one bad letter must not abort the batch
                print(f"mailroom scan: {file_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
                continue

            cards.append(card)
            verdict = card.scam.verdict.value
            sender_name = card.sender.sender.display_name if card.sender else "unknown sender"
            print(f"[{index}/{total}] {file_path} -> {sender_name}: {verdict}", file=sys.stderr)

            row: dict[str, Any] = {
                "doc_id": card.doc_id,
                "source_path": str(file_path),
                "verdict": verdict,
            }
            if args.out_dir is not None:
                written = _write_out_dir(card, file_path.stem, args.out_dir)
                row["written"] = [str(path) for path in written]
            results.append(row)

    if args.out_dir is not None and cards:
        ics_path = args.out_dir / "deadlines.ics"
        ics_path.write_bytes(build_ics(cards, as_of=as_of))
        secure_path(ics_path, 0o600)

    if args.json:
        print(json.dumps({"scanned": len(cards), "total": total, "cards": results}, indent=2))
    else:
        print(f"scanned {len(cards)} of {total} letter(s) successfully.")
        for row in results:
            print(f"  {row['doc_id']}  {row['verdict']:<18} {row['source_path']}")

    return 0 if cards else 1


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


def _cmd_search(args: argparse.Namespace) -> int:
    with Archive(args.archive) as archive:
        hits = archive.search(args.query, sender_id=args.sender, limit=args.limit)

    if args.json:
        payload = [
            {
                "doc_id": h.doc_id,
                "source_path": h.source_path,
                "title": h.title,
                "snippet": h.snippet,
                "score": h.score,
                "created_at": h.created_at.isoformat(),
                "due_date": h.due_date.isoformat() if h.due_date else None,
            }
            for h in hits
        ]
        print(json.dumps(payload, indent=2))
        return 0

    if not hits:
        print("no matches")
        return 0
    for hit in hits:
        print(f"{hit.doc_id}  {hit.title}")
        print(f"  {hit.snippet}")
    return 0


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


def _cmd_show(args: argparse.Namespace) -> int:
    with Archive(args.archive) as archive:
        card = archive.get_card(args.doc_id)

    if card is None:
        print(f"mailroom show: no letter with doc_id {args.doc_id!r} in the archive", file=sys.stderr)
        return 1

    if args.json:
        from mailroom.types import card_to_dict

        print(json.dumps(card_to_dict(card), indent=2))
    else:
        print(render_text(card))
    return 0


# ---------------------------------------------------------------------------
# export-ics
# ---------------------------------------------------------------------------


def _cmd_export_ics(args: argparse.Namespace) -> int:
    today = dt.date.today()
    with Archive(args.archive) as archive:
        cards = archive.all_cards(as_of=today)
    args.out.write_bytes(build_ics(cards, as_of=today))
    secure_path(args.out, 0o600)
    print(f"wrote {args.out} ({len(cards)} card(s) considered)")
    return 0


# ---------------------------------------------------------------------------
# senders
# ---------------------------------------------------------------------------


def _sender_row(sender: Sender) -> dict[str, Any]:
    return {
        "id": sender.id,
        "display_name": sender.display_name,
        "agency_kind": sender.agency_kind.value,
    }


def _cmd_senders(args: argparse.Namespace) -> int:
    registry = load_registry(args.registry)
    if args.json:
        print(json.dumps([_sender_row(s) for s in registry], indent=2))
        return 0
    for sender in registry:
        print(f"{sender.id:<28} {sender.agency_kind.value:<12} {sender.display_name}")
    return 0


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

_HANDLERS = {
    "scan": _cmd_scan,
    "search": _cmd_search,
    "show": _cmd_show,
    "export-ics": _cmd_export_ics,
    "senders": _cmd_senders,
}


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Never raises for a well-formed invocation: argparse
    failures (bad subcommand, bad flag, bad --as-of) are converted to exit
    code 2 rather than propagating a ``SystemExit``, so this function is
    testable as a plain call returning an int."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2

    handler = _HANDLERS.get(args.command)
    if handler is None:  # pragma: no cover -- argparse's `required=True` prevents this
        parser.print_usage(sys.stderr)
        return 2

    try:
        return handler(args)
    except MailroomError as exc:
        print(f"mailroom: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
