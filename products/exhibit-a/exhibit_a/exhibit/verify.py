"""Re-derive every quoted character in an exhibit from the event store.

This is the module that answers the question the whole product is built to
survive: *did an AI touch this evidence?* The answer it gives is not an
assurance, it is a recomputation. For every entry in the sidecar it goes
back to the store, rebuilds the content hash from the stored row's own
fields, compares that to the hash the exhibit recorded, and compares the
stored body to the quoted body one byte at a time.

Four different tampers are distinguishable here, and the reason strings say
which one happened:

* A **store row edited after rendering** -- the stored fields no longer
  produce the hash the exhibit recorded.
* A **store row edited consistently**, its own hash column updated to
  match -- the row is now self-consistent but still does not produce the
  exhibit's hash, which is why the exhibit's recorded hash is compared
  against a recomputation rather than against the stored column.
* A **manifest edited by hand** -- the quoted body, sender or timestamp in
  the sidecar no longer produce the content hash sitting next to them.
* A **swapped PDF** -- the file's sha256 is not the one recorded when it
  was written.

What this cannot detect is a rewrite consistent across all of them: store
row, store hash column, sidecar body, sidecar hash, ``body_sha256`` map and
the PDF, all changed together by someone with write access to the machine.
No hash chain that lives entirely on one disk can detect that; detecting it
needs an external timestamp or a copy somebody else holds. Saying so is
part of the report's honesty, and the docstring is the place it belongs.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from exhibit_a.provenance import body_sha256
from exhibit_a.store import EventStore
from exhibit_a.types import (
    NON_COMPLETENESS_STATEMENT,
    SourceKind,
    compute_content_hash,
)


@dataclass(frozen=True, slots=True)
class VerificationFailure:
    """One thing that did not check out.

    ``entry_number`` is 0 for document-level problems (a sidecar that will
    not parse, an entry numbering that skips) so that a caller can print
    every failure with one loop.
    """

    entry_number: int
    event_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """The structured pass/fail answer.

    ``pdf_expected`` is additive to SPEC.md's field list: a sidecar produced
    by ``render_pdf`` always records a PDF hash, but a JSON export made
    without rendering one does not, and a verification of that export must
    not be marked failed for the absence of a file it never claimed.
    """

    entries_checked: int
    pdf_present: bool
    pdf_sha256_matches: bool
    manifest_statement_ok: bool
    failures: tuple[VerificationFailure, ...]
    pdf_expected: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.failures, tuple):
            object.__setattr__(self, "failures", tuple(self.failures))

    @property
    def ok(self) -> bool:
        if self.failures or not self.manifest_statement_ok:
            return False
        if self.pdf_expected and not (
            self.pdf_present and self.pdf_sha256_matches
        ):
            return False
        return True

    def summary(self) -> str:
        """One line for a CLI, with no comforting adjectives."""
        verdict = "PASS" if self.ok else "FAIL"
        return (
            f"{verdict}: {self.entries_checked} entry/entries checked, "
            f"{len(self.failures)} failure(s), "
            f"non-completeness statement "
            f"{'verbatim' if self.manifest_statement_ok else 'ALTERED'}, "
            f"pdf {_pdf_words(self)}"
        )


def _pdf_words(report: VerificationReport) -> str:
    if not report.pdf_expected:
        return "not part of this record"
    if not report.pdf_present:
        return "MISSING"
    return "hash matches" if report.pdf_sha256_matches else "HASH MISMATCH"


def _first_difference(stored: str, quoted: str) -> str:
    """Where two strings stop agreeing, in words a person can act on."""
    limit = min(len(stored), len(quoted))
    index = limit
    for i in range(limit):
        if stored[i] != quoted[i]:
            index = i
            break
    if index == limit and len(stored) != len(quoted):
        longer = "quoted" if len(quoted) > len(stored) else "stored"
        return (
            f"identical for {limit} character(s), then the {longer} text "
            f"continues ({len(stored)} stored vs {len(quoted)} quoted)"
        )
    stored_char = stored[index] if index < len(stored) else "(end of text)"
    quoted_char = quoted[index] if index < len(quoted) else "(end of text)"
    return (
        f"first difference at character {index}: stored {stored_char!r} "
        f"versus quoted {quoted_char!r}"
    )


def _parse_failure(reason: str) -> VerificationReport:
    return VerificationReport(
        entries_checked=0,
        pdf_present=False,
        pdf_sha256_matches=False,
        manifest_statement_ok=False,
        failures=(VerificationFailure(0, "", reason),),
        pdf_expected=False,
    )


def _locate_pdf(manifest_path: Path, data: dict[str, Any]) -> Path:
    """The PDF this sidecar describes, resolved beside the sidecar.

    The recorded name is used as a bare filename even if it somehow carries
    directory separators: a sidecar is a document that travels, and it must
    not be able to point a verifier at an arbitrary path.
    """
    recorded = data.get("pdf_filename")
    name = Path(str(recorded)).name if recorded else ""
    if not name:
        text = manifest_path.name
        suffix = ".manifest.json"
        name = text[: -len(suffix)] if text.endswith(suffix) else text + ".pdf"
    return manifest_path.parent / name


def _check_entry(
    entry: dict[str, Any],
    store: EventStore,
    body_hashes: dict[str, Any],
) -> VerificationFailure | None:
    """At most one failure per entry: the most specific thing that is wrong.

    One row per broken entry rather than one per broken property, because a
    single edited character trips several checks at once and a report that
    lists it four times reads like four problems.
    """
    number = entry.get("number", 0)
    if not isinstance(number, int):
        number = 0
    event_id = str(entry.get("event_id", ""))
    quoted_body = entry.get("body")
    declared_hash = str(entry.get("content_hash", ""))

    if not event_id or not declared_hash or not isinstance(quoted_body, str):
        return VerificationFailure(
            number,
            event_id,
            "sidecar entry is missing an event id, a content hash or a body",
        )

    event = store.get_event(event_id)
    if event is None:
        return VerificationFailure(
            number,
            event_id,
            "the store contains no event with this id; the exhibit quotes a "
            "message the store cannot produce",
        )

    store_recomputed = event.recompute_content_hash()
    if store_recomputed != event.content_hash:
        return VerificationFailure(
            number,
            event_id,
            f"content hash mismatch: the stored row is internally "
            f"inconsistent -- its fields hash to {store_recomputed[:16]} but "
            f"its stored content_hash column says {event.content_hash[:16]}. "
            f"The store row has been modified since it was ingested.",
        )
    if store_recomputed != declared_hash:
        detail = (
            _first_difference(event.body, quoted_body)
            if event.body != quoted_body
            else "the body still matches, so another hashed field "
            "(sender, thread, timestamp or source kind) was changed"
        )
        return VerificationFailure(
            number,
            event_id,
            f"content hash mismatch: the stored row now hashes to "
            f"{store_recomputed[:16]} but this exhibit recorded "
            f"{declared_hash[:16]}. The store row changed after the exhibit "
            f"was rendered -- {detail}",
        )

    try:
        manifest_recomputed = compute_content_hash(
            SourceKind(entry["source_kind"]),
            str(entry["thread_id"]),
            str(entry["sender"]),
            datetime.fromisoformat(str(entry["timestamp"])),
            quoted_body,
        )
    except (KeyError, ValueError) as exc:
        return VerificationFailure(
            number,
            event_id,
            f"sidecar entry cannot be re-hashed from its own fields: {exc}",
        )
    if manifest_recomputed != declared_hash:
        detail = (
            _first_difference(event.body, quoted_body)
            if event.body != quoted_body
            else "the body matches the store, so a sender, thread, timestamp "
            "or source kind field in the sidecar was edited"
        )
        return VerificationFailure(
            number,
            event_id,
            f"this sidecar entry has been edited: its own fields hash to "
            f"{manifest_recomputed[:16]}, not the {declared_hash[:16]} "
            f"recorded beside them -- {detail}",
        )

    if event.body != quoted_body:
        return VerificationFailure(
            number,
            event_id,
            f"quoted body differs from the stored message: "
            f"{_first_difference(event.body, quoted_body)}",
        )

    recorded_body_hash = body_hashes.get(event_id)
    if recorded_body_hash is not None:
        actual = body_sha256(quoted_body)
        if actual != recorded_body_hash:
            return VerificationFailure(
                number,
                event_id,
                f"the body_sha256 recorded for this entry is "
                f"{str(recorded_body_hash)[:16]} but the quoted body hashes "
                f"to {actual[:16]}",
            )

    for field, stored_value in (
        ("source_file", event.source_file),
        ("source_row_ref", event.source_row_ref),
    ):
        quoted_value = entry.get(field)
        if quoted_value is not None and str(quoted_value) != stored_value:
            return VerificationFailure(
                number,
                event_id,
                f"provenance field {field!r} says {quoted_value!r} but the "
                f"store says {stored_value!r}. This field is not covered by "
                "the content hash, so it is checked separately.",
            )
    return None


def verify_exhibit(
    manifest_path: Path, store: EventStore
) -> VerificationReport:
    """Check a rendered exhibit against the store it was built from.

    Reads the JSON sidecar written by
    :func:`~exhibit_a.exhibit.render_pdf.render_pdf` -- never the PDF's text,
    which has been wrapped and font-escaped and is not the record.

    Raises:
        FileNotFoundError: the sidecar itself is not there.
    """
    manifest_path = Path(manifest_path)
    if not manifest_path.exists():
        raise FileNotFoundError(
            f"no exhibit sidecar at {manifest_path}; verification needs the "
            "JSON manifest written next to the PDF, not the PDF"
        )
    try:
        raw = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        return _parse_failure(f"sidecar could not be read: {exc}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return _parse_failure(
            f"sidecar is not valid JSON at line {exc.lineno} column "
            f"{exc.colno}: {exc.msg}. It has been truncated or edited."
        )
    if not isinstance(data, dict):
        return _parse_failure("sidecar is valid JSON but not a JSON object")

    failures: list[VerificationFailure] = []

    manifest = data.get("manifest")
    statement_ok = (
        isinstance(manifest, dict)
        and manifest.get("non_completeness_statement")
        == NON_COMPLETENESS_STATEMENT
    )

    entries = data.get("entries")
    if not isinstance(entries, list):
        return _parse_failure(
            "sidecar has no 'entries' list; this is not an exhibit manifest"
        )

    raw_body_hashes = data.get("body_sha256")
    body_hashes = raw_body_hashes if isinstance(raw_body_hashes, dict) else {}

    known_ordinals = {
        inc.get("ordinal")
        for inc in data.get("incidents", [])
        if isinstance(inc, dict)
    }

    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            failures.append(
                VerificationFailure(
                    position, "", "sidecar entry is not a JSON object"
                )
            )
            continue
        if entry.get("number") != position:
            failures.append(
                VerificationFailure(
                    position,
                    str(entry.get("event_id", "")),
                    f"entry numbering is not contiguous: position {position} "
                    f"carries number {entry.get('number')!r}. An entry has "
                    "been inserted or removed since rendering.",
                )
            )
            continue
        if known_ordinals and entry.get("incident_ordinal") not in known_ordinals:
            failures.append(
                VerificationFailure(
                    position,
                    str(entry.get("event_id", "")),
                    f"entry names incident ordinal "
                    f"{entry.get('incident_ordinal')!r}, which is not in this "
                    "exhibit",
                )
            )
            continue
        failure = _check_entry(entry, store, body_hashes)
        if failure is not None:
            failures.append(failure)

    recorded_pdf_hash = data.get("pdf_sha256")
    pdf_expected = isinstance(recorded_pdf_hash, str) and bool(recorded_pdf_hash)
    pdf_present = False
    pdf_matches = False
    if pdf_expected:
        pdf_path = _locate_pdf(manifest_path, data)
        pdf_present = pdf_path.is_file()
        if pdf_present:
            digest = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
            pdf_matches = digest == recorded_pdf_hash
            if not pdf_matches:
                failures.append(
                    VerificationFailure(
                        0,
                        "",
                        f"{pdf_path.name} hashes to {digest[:16]} but the "
                        f"sidecar records {str(recorded_pdf_hash)[:16]}. The "
                        "PDF beside this manifest is not the one that was "
                        "rendered from it.",
                    )
                )
        else:
            failures.append(
                VerificationFailure(
                    0,
                    "",
                    f"the sidecar records a PDF hash but {pdf_path.name} is "
                    "not next to it; the rendered document is missing",
                )
            )

    if not statement_ok:
        failures.append(
            VerificationFailure(
                0,
                "",
                "the non-completeness statement in the manifest is not "
                "verbatim. An exhibit that has had that paragraph edited is "
                "making a claim this tool did not make.",
            )
        )

    return VerificationReport(
        entries_checked=len(entries),
        pdf_present=pdf_present,
        pdf_sha256_matches=pdf_matches,
        manifest_statement_ok=statement_ok,
        failures=tuple(failures),
        pdf_expected=pdf_expected,
    )


__all__ = ["VerificationFailure", "VerificationReport", "verify_exhibit"]
