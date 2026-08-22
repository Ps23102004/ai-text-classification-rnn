r"""M5 outputs -- archive.py: local full-text-searchable archive.

One SQLite file. One ``documents`` row per letter, upserted by ``doc_id`` so
re-scanning a folder never duplicates a row, plus an FTS5 virtual table kept
in sync by hand (INSERT/DELETE on ``docs_fts`` mirror ``documents``) so
"what did SSA send me in March" is a query, not a filesystem search.

THE MODEL READS. THE CODE DECIDES: this module never derives a fact. It only
stores what M6 already assembled and lets M7 query it back.

SSN safety (a deliberate hardening beyond the SPEC's ``ics``/``archive`` API
list, called out explicitly in this module's build brief): ``ExtractedFact``
is defined in ``mailroom.types`` so that, for ``kind == SSN``, ``normalized``
is masked (``***-**-1234``) but ``raw_text`` -- by the very provenance
invariant that makes the whole product trustworthy (``raw_text ==
page.text[char_start:char_end]``) -- is NOT masked; it is the verbatim SSN
from the letter. ``card_to_dict`` serializes ``raw_text`` as-is. If that JSON
went into a database file unmodified, a Social Security number would sit at
rest on disk merely because the SSN happened to appear on a page the archive
also stores wholesale for search. ``mailroom.extract.idnum.redact_ssns`` runs on the JSON
blob and on ``doc_text`` before either reaches SQLite, replacing any SSN-shaped
run with a form that keeps only the last four digits, e.g. ``123-45-6789`` ->
``***-**-6789``. This is length-preserving, so it never disturbs any other
stored offset.

That function is IMPORTED, not reimplemented. This module previously carried
its own copy anchored with ``\b``, which does not match ``546-22-9187A`` --
the beneficiary's SSN plus a benefit code, which is how SSA prints a claim
number on every notice it mails -- nor any space-separated or separator-free
form that real OCR produces. Those numbers reached the database, the FTS
index, ``mailroom search`` output, and the served HTML.

Files at rest: the archive directory is created ``0700`` and the database file
``0600``. Redaction is pointless if every other account on a shared machine
can open the file.

Consequence, documented rather than silently accepted: :meth:`Archive.get_card`
is NOT a byte-for-byte inverse of :meth:`Archive.add_card` for a card whose
``facts`` include an SSN fact -- the round trip returns the redacted
``raw_text``, not the original. Every renderer downstream (M6) is already
required to never display an SSN fact's ``raw_text`` at all, so this changes
nothing a user ever sees; it only means the archive file itself can never
leak one. ``tests/test_m5_outputs.py`` tests the plain round trip with a
card that carries no SSN fact, and separately proves the redaction directly
against the raw database file.

FTS5 fallback: if the installed sqlite3 lacks the FTS5 extension,
``CREATE VIRTUAL TABLE ... USING fts5(...)`` raises ``sqlite3.OperationalError``
at construction time; ``self.fts_enabled`` is set False, one warning line is
printed to stderr, and :meth:`search` falls back to a ``LIKE``-based scan of
the ``documents`` table. FTS5 is present in this container (verified), so
this path is exercised in tests via a small connection wrapper that fakes
the OperationalError -- not by actually rebuilding sqlite3.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

# ONE definition of SSN redaction in this product. This module used to keep a
# second copy whose \b anchors missed ``546-22-9187A`` -- the SSA claim-number
# form -- and every separator-free form real OCR produces, so full Social
# Security numbers reached SQLite, the FTS index, ``mailroom search`` on
# stdout, and the HTML the local web server returns. Re-exported below so
# ``mailroom.outputs.redact_ssns`` keeps working.
from mailroom.extract.idnum import redact_ssns
from mailroom.types import ActionCard, SearchHit, card_from_dict, card_to_dict

#: Archive directory and files are created private to the owner. Nothing in
#: this product sets a umask, and the default 022 on essentially every
#: Linux/macOS install made ``~/.mailroom/archive.sqlite3`` -- the whole
#: correspondence archive, on the shared family desktop this is built for --
#: readable by every other local account.
DIR_MODE: int = 0o700
FILE_MODE: int = 0o600

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    source_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    sender_id TEXT,
    sender_display TEXT,
    due_date TEXT,
    verdict TEXT NOT NULL,
    card_json TEXT NOT NULL,
    doc_text TEXT NOT NULL
);
"""

_FTS_SQL = "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(doc_id UNINDEXED, title, body)"


def secure_path(path: Path, mode: int) -> None:
    """Best-effort ``chmod``; never fatal (Windows, odd filesystems, NFS)."""
    try:
        os.chmod(path, mode)
    except OSError:  # pragma: no cover -- platform dependent
        pass


class Archive:
    """SQLite archive with FTS5 (falls back to LIKE if FTS5 is unavailable).

    Usable as a context manager (``with Archive(path) as a: ...`` closes the
    connection on exit).
    """

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
            secure_path(self.db_path.parent, DIR_MODE)
        self._con = sqlite3.connect(str(self.db_path))
        if str(self.db_path) != ":memory:":
            secure_path(self.db_path, FILE_MODE)
        self._con.row_factory = sqlite3.Row
        self.fts_enabled = True
        self._init_schema()

    # -- schema -------------------------------------------------------

    def _init_schema(self) -> None:
        """Idempotent migrations: safe to call on every open, every process."""
        self._con.execute(_SCHEMA_SQL)
        try:
            self._con.execute(_FTS_SQL)
        except sqlite3.OperationalError:
            self.fts_enabled = False
            print(
                "mailroom: sqlite3 FTS5 extension unavailable; "
                "falling back to LIKE search",
                file=sys.stderr,
            )
        self._con.commit()

    # -- writes ---------------------------------------------------------

    @staticmethod
    def _title_for(card: ActionCard) -> str:
        sender_display = card.sender.sender.display_name if card.sender is not None else ""
        first_sentence = card.summary[0] if card.summary else ""
        return f"{sender_display} {first_sentence}".strip()

    def add_card(self, card: ActionCard, doc_text: str) -> None:
        """Insert or replace (upsert by ``doc_id``) one letter's card + text."""
        card_json = redact_ssns(json.dumps(card_to_dict(card)))
        safe_doc_text = redact_ssns(doc_text)
        title = redact_ssns(self._title_for(card))
        sender_id = card.sender.sender.id if card.sender is not None else None
        sender_display = card.sender.sender.display_name if card.sender is not None else None
        due_date = card.deadline.due_date.isoformat() if card.deadline is not None else None

        with self._con:
            self._con.execute(
                """
                INSERT INTO documents
                    (doc_id, source_path, created_at, sender_id, sender_display,
                     due_date, verdict, card_json, doc_text)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    source_path = excluded.source_path,
                    created_at = excluded.created_at,
                    sender_id = excluded.sender_id,
                    sender_display = excluded.sender_display,
                    due_date = excluded.due_date,
                    verdict = excluded.verdict,
                    card_json = excluded.card_json,
                    doc_text = excluded.doc_text
                """,
                (
                    card.doc_id,
                    card.source_path,
                    card.created_at.isoformat(),
                    sender_id,
                    sender_display,
                    due_date,
                    card.scam.verdict.value,
                    card_json,
                    safe_doc_text,
                ),
            )
            if self.fts_enabled:
                self._con.execute("DELETE FROM docs_fts WHERE doc_id = ?", (card.doc_id,))
                self._con.execute(
                    "INSERT INTO docs_fts (doc_id, title, body) VALUES (?, ?, ?)",
                    (card.doc_id, title, safe_doc_text),
                )

    # -- reads ------------------------------------------------------------

    @staticmethod
    def _refresh_countdown(card: ActionCard, as_of: dt.date | None) -> ActionCard:
        """Recompute every deadline's ``days_from_now`` against ``as_of``.

        ``days_from_now`` is the one value on a card that is relative to the
        WALL CLOCK, and it was frozen at scan time. An archived Medicaid card
        scanned 24 days before its deadline went on telling the reader "That is
        24 day(s) from today" forever -- including three weeks after the
        deadline expired, where the renderers' "already passed" branch could
        never fire. It is refreshed here, at the moment somebody asks for the
        card, which is the only time the answer is knowable.
        """
        today = as_of if as_of is not None else dt.date.today()
        for deadline in (card.deadline, *card.secondary_deadlines):
            if deadline is not None:
                deadline.days_from_now = deadline.days_from(today)
        return card

    def get_card(self, doc_id: str, *, as_of: dt.date | None = None) -> ActionCard | None:
        row = self._con.execute(
            "SELECT card_json FROM documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        if row is None:
            return None
        card = card_from_dict(json.loads(row["card_json"]))
        return self._refresh_countdown(card, as_of)

    def all_cards(self, *, as_of: dt.date | None = None) -> list[ActionCard]:
        """Every archived card, newest ``created_at`` first."""
        rows = self._con.execute(
            "SELECT card_json FROM documents ORDER BY created_at DESC, doc_id ASC"
        ).fetchall()
        return [
            self._refresh_countdown(card_from_dict(json.loads(r["card_json"])), as_of)
            for r in rows
        ]

    # -- search -------------------------------------------------------------

    @staticmethod
    def _sanitize_fts_query(query: str) -> str:
        """Wrap each whitespace token in double quotes so free text like
        'what did SSA send me in March' cannot crash the FTS5 query parser
        (bare words are otherwise interpreted as FTS operators/column
        filters in ways a novice query should never trip over)."""
        tokens = query.split()
        if not tokens:
            return '""'
        return " ".join('"' + t.replace('"', '""') + '"' for t in tokens)

    def search(self, query: str, *, sender_id: str | None = None, limit: int = 20) -> list[SearchHit]:
        query = query.strip()
        if not query:
            return []
        if self.fts_enabled:
            return self._search_fts(query, sender_id=sender_id, limit=limit)
        return self._search_like(query, sender_id=sender_id, limit=limit)

    def _search_fts(
        self, query: str, *, sender_id: str | None, limit: int
    ) -> list[SearchHit]:
        fts_query = self._sanitize_fts_query(query)
        sql = (
            "SELECT d.doc_id AS doc_id, d.source_path AS source_path, "
            "d.created_at AS created_at, d.due_date AS due_date, "
            "docs_fts.title AS title, "
            "snippet(docs_fts, 2, '[', ']', '...', 12) AS snip, "
            "-bm25(docs_fts) AS score "
            "FROM docs_fts JOIN documents AS d ON d.doc_id = docs_fts.doc_id "
            "WHERE docs_fts MATCH ?"
        )
        params: list[Any] = [fts_query]
        if sender_id is not None:
            sql += " AND d.sender_id = ?"
            params.append(sender_id)
        sql += " ORDER BY score DESC LIMIT ?"
        params.append(limit)
        try:
            rows = self._con.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            # A pathological query (even after quoting) -- fail closed to no
            # results rather than raising into the caller's search box.
            return []
        return [
            SearchHit(
                doc_id=r["doc_id"],
                source_path=r["source_path"],
                title=r["title"],
                snippet=r["snip"],
                score=float(r["score"]),
                created_at=dt.datetime.fromisoformat(r["created_at"]),
                due_date=dt.date.fromisoformat(r["due_date"]) if r["due_date"] else None,
            )
            for r in rows
        ]

    def _search_like(
        self, query: str, *, sender_id: str | None, limit: int
    ) -> list[SearchHit]:
        tokens = [t.lower() for t in query.split()]
        sql = "SELECT doc_id, source_path, created_at, due_date, sender_display, doc_text FROM documents"
        params: list[Any] = []
        if sender_id is not None:
            sql += " WHERE sender_id = ?"
            params.append(sender_id)
        rows = self._con.execute(sql, params).fetchall()

        hits: list[SearchHit] = []
        for r in rows:
            body = r["doc_text"]
            body_lower = body.lower()
            if tokens and not all(t in body_lower for t in tokens):
                continue
            title = (r["sender_display"] or "").strip() or "Unknown sender"
            hits.append(
                SearchHit(
                    doc_id=r["doc_id"],
                    source_path=r["source_path"],
                    title=title,
                    snippet=self._like_snippet(body, tokens),
                    score=1.0,
                    created_at=dt.datetime.fromisoformat(r["created_at"]),
                    due_date=dt.date.fromisoformat(r["due_date"]) if r["due_date"] else None,
                )
            )
        hits.sort(key=lambda h: h.created_at, reverse=True)
        return hits[:limit]

    @staticmethod
    def _like_snippet(body: str, tokens: Sequence[str], *, radius: int = 40) -> str:
        body_lower = body.lower()
        pos = -1
        for t in tokens:
            pos = body_lower.find(t)
            if pos >= 0:
                break
        if pos < 0:
            return body[:80].replace("\n", " ") + ("..." if len(body) > 80 else "")
        start = max(0, pos - radius)
        end = min(len(body), pos + radius)
        prefix = "..." if start > 0 else ""
        suffix = "..." if end < len(body) else ""
        return (prefix + body[start:end] + suffix).replace("\n", " ")

    # -- lifecycle ------------------------------------------------------

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "Archive":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


__all__ = ["Archive", "redact_ssns", "secure_path", "DIR_MODE", "FILE_MODE"]
