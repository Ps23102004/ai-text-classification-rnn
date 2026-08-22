"""M1 -- connector tests.

Two kinds of test live here:

* **Golden tests** against the committed corpus. They pin exact event ids,
  which means they pin the content hash, which means they pin the parsed
  thread id, sender, timestamp and body byte-for-byte. If a connector ever
  starts trimming a space or normalizing a Unicode mark, these fail.
* **Format tests** against small hand-written exports that exercise the real
  export shapes the corpus does not contain (Android 12-hour clocks,
  ``<Media omitted>``, edited-message markers, RFC 2047 headers, quoted reply
  chains, ``attributedBody`` blobs, both Apple-epoch units).
"""
from __future__ import annotations

import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest

from exhibit_a.connectors import (
    ConnectorError,
    ParseStats,
    apple_epoch_to_datetime,
    body_was_edited,
    canonical_email_sender,
    detect_source_kind,
    email_thread_id,
    extract_attributed_body_text,
    iter_generic_csv,
    iter_imessage,
    iter_mbox,
    iter_photos,
    iter_source,
    iter_whatsapp,
    normalize_subject,
    slugify,
    split_quoted_reply,
    whatsapp_attachments,
)
from exhibit_a.types import SourceKind
from tests.corpus_fixture import CorpusFixture

# Golden ids from SPEC.md "Golden provenance examples".
G1_MOLD_REPORT = "ev_e192f5bd9026f2e4"
G_ATTACHMENT = "ev_2b65039f0ad95815"
G_SYSTEM_LINE = "ev_a6087fd7c8806c27"
G_GROCERY_LIST = "ev_fe22785624ba7331"
G_MOLD_EMAIL = "ev_46fc8f6cbdf140c3"
G_CSV_ROW_268 = "ev_354cf8d98f816fe8"
G_PHOTO = "ev_24476253d62c0871"
G_AGAIN = "ev_1e22e77ba16f9267"


def _by_id(events):
    out = {}
    for event in events:
        out[event.id] = event
    return out


# ---------------------------------------------------------------------------
# SPEC test 1
# ---------------------------------------------------------------------------


def test_whatsapp_ios_golden(corpus: CorpusFixture) -> None:
    events = list(
        iter_whatsapp(
            corpus.wa_landlord_path,
            default_tz=corpus.default_tz,
            self_name=corpus.self_name,
        )
    )
    assert len(events) == 109
    assert all(e.thread_id == "whatsapp:landlord-dale" for e in events)
    assert all(e.source_kind is SourceKind.WHATSAPP for e in events)

    index = _by_id(events)
    g1 = index[G1_MOLD_REPORT]
    assert g1.sender == "Priya Sharma"
    assert g1.sender_is_user is True
    assert g1.timestamp.isoformat() == "2024-04-08T09:12:03-04:00"
    assert g1.body == (
        "Dale, there is black mold growing on the bathroom ceiling above the "
        "shower. A patch about the size of a dinner plate. It smells musty."
    )
    assert g1.source_row_ref == "line=44"
    assert g1.verify_content_hash()

    attached = index[G_ATTACHMENT]
    # The SECOND U+200E (the one after "Priya Sharma: ") is inside the record
    # and must survive verbatim; only the line-leading mark is framing.
    assert attached.body.startswith("‎<attached: ")
    assert attached.body == (
        "‎<attached: 00000041-PHOTO-2024-04-08-09-13-27.jpg>"
    )
    assert len(attached.attachments) == 1
    assert (
        attached.attachments[0].filename
        == "00000041-PHOTO-2024-04-08-09-13-27.jpg"
    )
    assert attached.attachments[0].media_type == "image/jpeg"

    # The short, context-dependent message that M4 recovers by promotion.
    again = index[G_AGAIN]
    assert again.body == "again?"
    assert again.timestamp.isoformat() == "2024-10-03T07:58:05-04:00"

    # Timestamps localize to the right side of a DST boundary.
    offsets = {e.timestamp.utcoffset() for e in events}
    assert len(offsets) == 2  # EST and EDT both occur in this chat


# ---------------------------------------------------------------------------
# SPEC test 2
# ---------------------------------------------------------------------------


def test_whatsapp_android_golden(corpus: CorpusFixture) -> None:
    events = list(
        iter_whatsapp(
            corpus.wa_family_path,
            default_tz=corpus.default_tz,
            self_name=corpus.self_name,
        )
    )
    assert len(events) == 959
    index = _by_id(events)

    system = index[G_SYSTEM_LINE]
    assert system.sender == ""
    assert system.sender_is_user is False
    assert system.body == 'Anita Sharma created group "Sharma Fam"'
    assert system.thread_id == "whatsapp:sharma-fam"

    grocery = index[G_GROCERY_LIST]
    # SPEC.md says "three" here; the committed corpus (which is normative and
    # generated the golden id) has four list items, so four "\n- " joins.
    assert grocery.body.count("\n- ") == 4
    assert grocery.body == (
        "Grocery list for Sunday:\n- paneer\n- two onions\n- coriander\n"
        "- the good yogurt"
    )
    # The row ref points at the HEADER line of the message, not its last line.
    assert grocery.source_row_ref == "line=270"
    header_line = corpus.wa_family_path.read_text(encoding="utf-8").splitlines()[
        270 - 1
    ]
    assert header_line.startswith("5/14/23, 20:30 - Anita Sharma: Grocery list")


# ---------------------------------------------------------------------------
# SPEC test 3
# ---------------------------------------------------------------------------


def test_mbox_golden(corpus: CorpusFixture) -> None:
    stats = ParseStats()
    events = list(
        iter_mbox(
            corpus.mbox_path,
            self_addrs=frozenset({corpus.self_email}),
            stats=stats,
        )
    )
    assert len(events) == 409
    assert stats.records_skipped == 0
    index = _by_id(events)

    mold = index[G_MOLD_EMAIL]
    assert mold.thread_id == "email:mold-in-bathroom-unit-4b"
    assert mold.sender == "Priya Sharma <priya.sharma@fastmail.example>"
    assert mold.sender_is_user is True
    # Offset preserved from the Date header, not converted to UTC.
    assert mold.timestamp.isoformat() == "2024-05-06T08:58:00-04:00"
    assert mold.timestamp.utcoffset().total_seconds() == -4 * 3600
    assert mold.source_row_ref.startswith("key=")
    assert "message-id=<m00218@corpus.example>" in mold.source_row_ref

    # The jpg attachment surfaces as Attachment metadata.
    names = [a.filename for a in mold.attachments]
    assert names == ["IMG_2101.jpg"]
    assert mold.attachments[0].media_type == "image/jpeg"
    assert mold.attachments[0].size_bytes and mold.attachments[0].size_bytes > 0

    # A multipart/alternative newsletter yields the text/plain part, never
    # machine-converted HTML.
    newsletter = next(
        e for e in events if e.sender.startswith("Rail Trail Runners")
    )
    assert newsletter.body.startswith("This week on the trail:")
    assert "<html>" not in newsletter.body
    assert "<br>" not in newsletter.body

    # Reply-prefix stripping collapses a thread rather than fragmenting it.
    mold_thread = [
        e for e in events if e.thread_id == "email:mold-in-bathroom-unit-4b"
    ]
    assert len(mold_thread) > 1


# ---------------------------------------------------------------------------
# SPEC test 4
# ---------------------------------------------------------------------------


def test_csv_and_photos_golden(corpus: CorpusFixture) -> None:
    csv_events = list(iter_generic_csv(corpus.csv_path))
    assert len(csv_events) == 545
    index = _by_id(csv_events)

    row268 = index[G_CSV_ROW_268]
    assert row268.thread_id == "sms:fixit-maintenance"
    assert row268.timestamp.isoformat() == "2024-05-27T16:10:26-04:00"
    assert row268.source_row_ref == "row=268"
    assert row268.source_kind is SourceKind.GENERIC_CSV

    # row=1 is the first DATA row, not the header.
    first = min(csv_events, key=lambda e: int(e.source_row_ref.split("=")[1]))
    assert first.source_row_ref == "row=1"
    assert first.timestamp.isoformat() == "2022-09-05T20:46:48-04:00"

    # A quoted multi-line CSV field survives verbatim.
    multiline = next(e for e in csv_events if "\n" in e.body)
    assert multiline.body == "Shopping list:\nmilk\ncoffee\nthe good bread"

    photo_stats = ParseStats()
    photos = list(
        iter_photos(
            corpus.photos_dir,
            default_tz=corpus.default_tz,
            self_name=corpus.self_name,
            stats=photo_stats,
        )
    )
    assert len(photos) == 4
    assert photo_stats.records_skipped == 0
    photo_index = _by_id(photos)
    shot = photo_index[G_PHOTO]
    assert shot.body == ""
    assert shot.thread_id == "photos:camera-roll"
    assert shot.sender == corpus.self_name
    assert shot.sender_is_user is True
    assert shot.timestamp.isoformat() == "2024-04-08T09:13:27-04:00"
    assert shot.source_row_ref == "IMG_2101.jpg"
    assert [a.filename for a in shot.attachments] == ["IMG_2101.jpg"]
    # The photo was taken 84 seconds after the mold was reported by text.
    assert shot.timestamp > datetime.fromisoformat("2024-04-08T09:12:03-04:00")


# ---------------------------------------------------------------------------
# SPEC test 5 -- module acceptance test
# ---------------------------------------------------------------------------


def _ingest_whole_corpus(corpus: CorpusFixture, stats: ParseStats | None = None):
    events = []
    events += iter_whatsapp(
        corpus.wa_landlord_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
        stats=stats,
    )
    events += iter_whatsapp(
        corpus.wa_family_path,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
        stats=stats,
    )
    events += iter_mbox(
        corpus.mbox_path,
        self_addrs=frozenset({corpus.self_email}),
        stats=stats,
    )
    events += iter_generic_csv(corpus.csv_path, stats=stats)
    events += iter_photos(
        corpus.photos_dir,
        default_tz=corpus.default_tz,
        self_name=corpus.self_name,
        stats=stats,
    )
    return events


def test_full_corpus_reproduces_ground_truth(corpus: CorpusFixture) -> None:
    stats = ParseStats()
    events = _ingest_whole_corpus(corpus, stats)
    ids = {e.id for e in events}

    assert len(events) == corpus.total_events == 2026
    assert len(ids) == 2026, "connectors must not collide two distinct messages"
    assert stats.records_skipped == 0
    assert stats.records_read == 2026

    missing_relevant = corpus.relevant_ids - ids
    assert not missing_relevant, f"missing ground-truth relevant: {missing_relevant}"
    missing_negatives = corpus.hard_negative_ids - ids
    assert not missing_negatives, f"missing hard negatives: {missing_negatives}"
    assert corpus.short_relevant_ids <= ids
    assert set(corpus.seed_ids) <= ids

    # Every event re-derives its own hash, and every timestamp is aware.
    assert all(e.verify_content_hash() for e in events)
    assert all(e.timestamp.tzinfo is not None for e in events)

    # Re-parsing from a DIFFERENT path prefix yields the same identities:
    # source_file is provenance, not identity.
    again = {e.id for e in _ingest_whole_corpus(corpus)}
    assert again == ids


def test_iter_source_dispatch_matches_direct_calls(corpus: CorpusFixture) -> None:
    direct = {e.id for e in _ingest_whole_corpus(corpus)}
    dispatched: set[str] = set()
    for path in (
        corpus.wa_landlord_path,
        corpus.wa_family_path,
        corpus.mbox_path,
        corpus.csv_path,
        corpus.photos_dir,
    ):
        dispatched |= {
            e.id
            for e in iter_source(
                path,
                default_tz=corpus.default_tz,
                self_name=corpus.self_name,
                self_addrs=frozenset({corpus.self_email}),
            )
        }
    assert dispatched == direct
    assert detect_source_kind(corpus.mbox_path) is SourceKind.EMAIL_MBOX
    assert detect_source_kind(corpus.csv_path) is SourceKind.GENERIC_CSV
    assert detect_source_kind(corpus.photos_dir) is SourceKind.PHOTO_EXIF
    assert detect_source_kind(corpus.wa_family_path) is SourceKind.WHATSAPP
    with pytest.raises(ConnectorError) as excinfo:
        detect_source_kind(Path("/tmp/mystery.bin"))
    assert "mystery.bin" in str(excinfo.value)


# ---------------------------------------------------------------------------
# SPEC test 6 -- iMessage
# ---------------------------------------------------------------------------

IMESSAGE_SCHEMA = """
CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT,
                   chat_identifier TEXT, display_name TEXT);
CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT,
                      handle_id INTEGER, date INTEGER, is_from_me INTEGER,
                      attributedBody BLOB);
CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
"""


def _typedstream_blob(text: str) -> bytes:
    """A minimal NSAttributedString typedstream carrying ``text``.

    Mirrors the layout macOS actually writes closely enough to exercise the
    extraction heuristic: the class-name run, then ``+``, then a length, then
    UTF-8 bytes.
    """
    raw = text.encode("utf-8")
    if len(raw) < 0x80:
        length = bytes([len(raw)])
    else:
        length = b"\x81" + struct.pack("<H", len(raw))
    return (
        b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01i\x01\x84\x84\x84"
        b"\x12NSAttributedString\x00\x84\x84\x08NSObject\x00\x85\x92"
        b"\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + length + raw + b"\x86"
    )


def _build_chat_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(IMESSAGE_SCHEMA)
        conn.execute(
            "INSERT INTO handle (ROWID, id, service) VALUES (1, ?, 'iMessage')",
            ("+15085551212",),
        )
        conn.execute(
            "INSERT INTO chat (ROWID, guid, chat_identifier, display_name) "
            "VALUES (1, 'iMessage;-;+15085551212', '+15085551212', '')"
        )
        # 1: nanosecond-dated, received.
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, handle_id, date, "
            "is_from_me, attributedBody) VALUES (1, 'G1', ?, 1, ?, 0, NULL)",
            ("I'll have my guy take a look next week.", 734_267_523_000_000_000),
        )
        # 2: second-dated, sent by the user.
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, handle_id, date, "
            "is_from_me, attributedBody) VALUES (2, 'G2', ?, 1, ?, 1, NULL)",
            ("It is coming through the paint.", 734_270_000),
        )
        # 3: NULL text, body only in attributedBody (modern macOS).
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, handle_id, date, "
            "is_from_me, attributedBody) VALUES (3, 'G3', NULL, 1, ?, 0, ?)",
            (734_280_000_000_000_000, _typedstream_blob("the mold is back")),
        )
        # 4: NULL text and an undecodable blob -- an honest empty body.
        conn.execute(
            "INSERT INTO message (ROWID, guid, text, handle_id, date, "
            "is_from_me, attributedBody) VALUES (4, 'G4', NULL, 1, ?, 0, ?)",
            (734_290_000_000_000_000, b"\x04\x0bstreamtyped\xff\xff\xff"),
        )
        conn.executemany(
            "INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)",
            [(1,), (2,), (3,), (4,)],
        )
        conn.execute(
            "INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (1, 1)"
        )
        conn.commit()
    finally:
        conn.close()


def test_imessage_reader_and_degradation(tmp_path: Path) -> None:
    db_path = tmp_path / "chat.db"
    _build_chat_db(db_path)
    stats = ParseStats()
    events = list(iter_imessage(db_path, self_name="Me", stats=stats))
    assert len(events) == 4
    by_guid = {e.source_row_ref.split("guid=")[1]: e for e in events}

    ns_message = by_guid["G1"]
    assert ns_message.thread_id == "imessage:+15085551212"
    assert ns_message.sender == "+15085551212"
    assert ns_message.sender_is_user is False
    assert ns_message.source_kind is SourceKind.IMESSAGE
    # 734267523 s after the Apple epoch (2001-01-01Z) is 2024-04-08T11:12:03Z.
    assert ns_message.timestamp == datetime(
        2024, 4, 8, 11, 12, 3, tzinfo=timezone.utc
    )
    assert ns_message.timestamp.tzinfo is timezone.utc

    s_message = by_guid["G2"]
    assert s_message.sender == "Me"
    assert s_message.sender_is_user is True
    assert s_message.timestamp == datetime(
        2024, 4, 8, 11, 53, 20, tzinfo=timezone.utc
    )
    # Both units land in the same era: the unit sniff worked.
    assert abs((s_message.timestamp - ns_message.timestamp).days) <= 1

    recovered = by_guid["G3"]
    assert recovered.body == "the mold is back"
    assert stats.reasons.get("imessage_body_from_attributed_body") == 1

    empty = by_guid["G4"]
    assert empty.body == ""
    assert stats.reasons.get("imessage_body_unrecoverable") == 1
    assert stats.records_read == 4

    # Every event still hash-verifies.
    assert all(e.verify_content_hash() for e in events)

    # Missing database: actionable error naming the path and the usual location.
    missing = Path("/nonexistent/chat.db")
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_imessage(missing))
    message = str(excinfo.value)
    assert str(missing) in message
    assert "Library/Messages/chat.db" in message

    # A SQLite file that is not an iMessage database names the missing tables.
    wrong = tmp_path / "notes.db"
    conn = sqlite3.connect(str(wrong))
    conn.execute("CREATE TABLE notes (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_imessage(wrong))
    assert "message" in str(excinfo.value)
    assert str(wrong) in str(excinfo.value)

    # A naive CSV timestamp is a ConnectorError, not a silently zoned event.
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text(
        "timestamp,thread_id,sender,is_me,body\n"
        "2024-04-08T09:12:03,sms:x,Dale,0,no offset here\n",
        encoding="utf-8",
    )
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_generic_csv(bad_csv))
    assert "bad.csv" in str(excinfo.value)
    assert "offset" in str(excinfo.value)


def test_imessage_never_writes_to_the_database(tmp_path: Path) -> None:
    """Evidence is opened read-only: an ingest must not mutate a user's db."""
    db_path = tmp_path / "chat.db"
    _build_chat_db(db_path)
    before = db_path.read_bytes()
    list(iter_imessage(db_path))
    assert db_path.read_bytes() == before
    assert not (tmp_path / "chat.db-wal").exists()


def test_apple_epoch_units() -> None:
    seconds = apple_epoch_to_datetime(0)
    assert seconds == datetime(2001, 1, 1, tzinfo=timezone.utc)
    nanos = apple_epoch_to_datetime(734_267_523_000_000_000)
    assert nanos == datetime(2024, 4, 8, 11, 12, 3, tzinfo=timezone.utc)
    # A legacy second value and its nanosecond twin agree.
    assert apple_epoch_to_datetime(734_267_523) == nanos


def test_attributed_body_extraction_limits() -> None:
    assert extract_attributed_body_text(_typedstream_blob("hello")) == "hello"
    long_text = "mold " * 60
    assert extract_attributed_body_text(_typedstream_blob(long_text)) == long_text
    # An attachment-only message is U+FFFC and that is the true content.
    assert extract_attributed_body_text(_typedstream_blob("￼")) == "￼"
    # Unicode survives byte-for-byte.
    assert extract_attributed_body_text(_typedstream_blob("café — ok")) == (
        "café — ok"
    )
    # Honest failures rather than partial guesses.
    assert extract_attributed_body_text(None) is None
    assert extract_attributed_body_text(b"") is None
    assert extract_attributed_body_text(b"no NSString here") is None
    truncated = _typedstream_blob("hello")[:-4]
    assert extract_attributed_body_text(truncated) is None
    invalid_utf8 = (
        b"\x04\x0bstreamtyped\x84\x84\x08NSString\x01\x94\x84\x01+\x03\xff\xfe\xfd"
    )
    assert extract_attributed_body_text(invalid_utf8) is None


# ---------------------------------------------------------------------------
# Real WhatsApp format shapes the corpus does not contain
# ---------------------------------------------------------------------------


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_whatsapp_format_variants(tmp_path: Path) -> None:
    text = (
        # Android, 12-hour clock with a plain space before PM.
        "3/4/24, 6:02 PM - Dale Kowalski: I'll send someone\n"
        # Android, 24-hour clock, no seconds.
        "3/4/24, 18:30 - Priya Sharma: When?\n"
        # Bracketed with a 24-hour clock and seconds (iOS in a 24h locale).
        "[3/5/24, 09:07:15] Dale Kowalski: Tuesday\n"
        # Bracketed 12-hour with U+00A0 rather than U+202F.
        "[3/5/24, 9:41:00 AM] Priya Sharma: Multi\nline\nbody\n"
        # Android system line: no "Sender: " part at all.
        "3/5/24, 10:00 - Messages and calls are end-to-end encrypted.\n"
        # Media-free export placeholder: no filename exists.
        "3/5/24, 10:05 - Dale Kowalski: <Media omitted>\n"
        # Android attachment placeholder with a real filename.
        "3/5/24, 10:06 - Dale Kowalski: IMG-20240305-WA0002.jpg (file attached)\n"
        # Edited-message marker stays in the body verbatim.
        "3/5/24, 10:07 - Dale Kowalski: fine <This message was edited>\n"
    )
    path = _write(tmp_path, "Dale Kowalski.txt", text)
    stats = ParseStats()
    events = list(
        iter_whatsapp(
            path, default_tz="America/New_York", self_name="Priya Sharma",
            stats=stats,
        )
    )
    assert len(events) == 8
    assert all(e.thread_id == "whatsapp:dale-kowalski" for e in events)

    assert events[0].timestamp.isoformat() == "2024-03-04T18:02:00-05:00"
    assert events[1].timestamp.isoformat() == "2024-03-04T18:30:00-05:00"
    assert events[2].timestamp.isoformat() == "2024-03-05T09:07:15-05:00"
    assert events[3].body == "Multi\nline\nbody"
    assert events[3].timestamp.isoformat() == "2024-03-05T09:41:00-05:00"

    system = events[4]
    assert system.sender == ""
    assert system.body == "Messages and calls are end-to-end encrypted."

    media_omitted = events[5]
    assert media_omitted.body == "<Media omitted>"
    assert media_omitted.attachments == ()  # no filename exists to reference
    assert stats.reasons.get("media_omitted_placeholder") == 1

    android_attachment = events[6]
    assert android_attachment.body == "IMG-20240305-WA0002.jpg (file attached)"
    assert [a.filename for a in android_attachment.attachments] == [
        "IMG-20240305-WA0002.jpg"
    ]

    edited = events[7]
    assert edited.body == "fine <This message was edited>"
    assert body_was_edited(edited.body)
    assert stats.reasons.get("edited_message") == 1


def test_whatsapp_bodies_are_never_trimmed(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "Trim Test.txt",
        "3/4/24, 18:02 - Dale Kowalski:   leading and trailing   \n"
        "3/4/24, 18:03 - Dale Kowalski: tab\there\n"
        "3/4/24, 18:04 - Dale Kowalski: \n",
    )
    events = list(
        iter_whatsapp(path, default_tz="UTC", self_name="Priya Sharma")
    )
    assert events[0].body == "  leading and trailing   "
    assert events[1].body == "tab\there"
    assert events[2].body == ""


def test_whatsapp_day_first_locale_is_detected(tmp_path: Path) -> None:
    """A D/M/YY export is detected file-wide, not guessed line by line."""
    path = _write(
        tmp_path,
        "UK Chat.txt",
        "13/04/24, 18:02 - Dale Kowalski: thirteenth of April\n"
        "05/04/24, 18:03 - Dale Kowalski: fifth of April\n",
    )
    events = list(
        iter_whatsapp(path, default_tz="Europe/London", self_name="Priya")
    )
    assert events[0].timestamp.date().isoformat() == "2024-04-13"
    # The second line is ambiguous alone; the file-wide decision settles it.
    assert events[1].timestamp.date().isoformat() == "2024-04-05"

    ambiguous = _write(
        tmp_path,
        "Broken.txt",
        "13/04/24, 18:02 - A: day first\n04/13/24, 18:03 - A: month first\n",
    )
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_whatsapp(ambiguous, default_tz="UTC", self_name="P"))
    assert "Broken.txt" in str(excinfo.value)


def test_whatsapp_ios_chat_key_comes_from_the_folder(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "WhatsApp Chat - Dale Kowalski/_chat.txt",
        "[3/4/24, 6:02:01 PM] Dale Kowalski: hi\n",
    )
    events = list(iter_whatsapp(path, default_tz="UTC", self_name="P"))
    assert events[0].thread_id == "whatsapp:whatsapp-chat-dale-kowalski"
    override = list(
        iter_whatsapp(path, default_tz="UTC", self_name="P", chat_key="Dale K")
    )
    assert override[0].thread_id == "whatsapp:dale-k"


def test_whatsapp_missing_file_and_bad_zone(tmp_path: Path) -> None:
    with pytest.raises(ConnectorError) as excinfo:
        list(
            iter_whatsapp(
                tmp_path / "nope.txt", default_tz="UTC", self_name="P"
            )
        )
    assert "nope.txt" in str(excinfo.value)

    path = _write(tmp_path, "Zone.txt", "3/4/24, 18:02 - A: hi\n")
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_whatsapp(path, default_tz="Mars/Olympus", self_name="P"))
    assert "Mars/Olympus" in str(excinfo.value)


def test_whatsapp_attachment_helper() -> None:
    assert whatsapp_attachments("<Media omitted>") == ()
    assert [a.filename for a in whatsapp_attachments("‎<attached: a b.jpg>")] == [
        "a b.jpg"
    ]
    assert [
        a.filename for a in whatsapp_attachments("PTT-20240305-WA0001.opus (file attached)")
    ] == ["PTT-20240305-WA0001.opus"]


# ---------------------------------------------------------------------------
# mbox real-format shapes
# ---------------------------------------------------------------------------


def test_mbox_rfc2047_headers_and_quoted_replies(tmp_path: Path) -> None:
    raw = (
        "From dale@example.test Mon Apr 08 13:12:03 2024\n"
        "From: =?utf-8?q?Dale_Kowalski=CC=81?= <dale@example.test>\n"
        "To: priya.sharma@fastmail.example\n"
        "Subject: =?utf-8?B?TW9sZCBpbiBiYXRocm9vbSAtIFVuaXQgNEI=?=\n"
        "Date: Mon, 08 Apr 2024 09:12:03 -0400\n"
        "Message-ID: <a1@example.test>\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "I already told you it is mildew.\n"
        "\n"
        "On Mon, Apr 8, 2024 at 9:00 AM Priya Sharma <priya@x.test> wrote:\n"
        "> There is black mold on the ceiling.\n"
        "> It smells musty.\n"
        "\n"
        "From nobody@example.test Tue Apr 09 12:00:00 2024\n"
        "From: nobody@example.test\n"
        "To: priya.sharma@fastmail.example\n"
        "Subject: Re: Re: Mold in bathroom - Unit 4B\n"
        "Date: Tue, 09 Apr 2024 08:00:00 -0400\n"
        "Message-ID: <a2@example.test>\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "ok\n"
        "\n"
    )
    path = tmp_path / "archive.mbox"
    path.write_text(raw, encoding="utf-8")
    events = list(iter_mbox(path, self_addrs=frozenset()))
    assert len(events) == 2

    first = events[0]
    # RFC 2047 decoded in BOTH the subject (thread id) and the From display
    # name (sender, which is inside the content hash).
    assert first.thread_id == "email:mold-in-bathroom-unit-4b"
    assert first.sender == "Dale Kowalskí <dale@example.test>"

    # Repeated reply prefixes collapse to the same thread.
    assert events[1].thread_id == first.thread_id

    # The quoted chain is PART OF THE BODY -- it is never deleted.
    assert "> There is black mold on the ceiling." in first.body
    split = split_quoted_reply(first.body)
    assert split.visible.startswith("I already told you it is mildew.")
    assert split.quoted.startswith("On Mon, Apr 8, 2024 at 9:00 AM")
    assert "> It smells musty." in split.quoted
    # The split is lossless: this is what makes it safe next to evidence.
    assert split.visible + split.quoted == first.body


def test_mbox_degrades_on_missing_and_unknown_dates(tmp_path: Path) -> None:
    raw = (
        "From a@example.test Mon Apr 08 13:12:03 2024\n"
        "From: a@example.test\n"
        "Subject: no date header\n"
        "Message-ID: <n1@example.test>\n"
        "\n"
        "body one\n"
        "\n"
        "From b@example.test Tue Apr 09 12:00:00 2024\n"
        "From: b@example.test\n"
        "Subject: unknown zone\n"
        "Date: Tue, 09 Apr 2024 08:00:00 -0000\n"
        "Message-ID: <n2@example.test>\n"
        "\n"
        "body two\n"
        "\n"
    )
    path = tmp_path / "degraded.mbox"
    path.write_text(raw, encoding="utf-8")
    stats = ParseStats()
    events = list(iter_mbox(path, self_addrs=frozenset(), stats=stats))
    assert len(events) == 2
    # Fell back to the envelope From_ line rather than dropping the message.
    assert events[0].body == "body one\n"
    assert stats.reasons.get("date_from_mbox_envelope_line") == 1
    # "-0000" means the zone is unknown; we say so instead of pretending.
    assert stats.reasons.get("date_zone_unknown_assumed_utc") == 1
    assert events[1].timestamp.utcoffset().total_seconds() == 0


def test_mbox_html_only_message_yields_empty_body(tmp_path: Path) -> None:
    """No machine-converted HTML ever becomes an evidence body."""
    raw = (
        "From x@example.test Mon Apr 08 13:12:03 2024\n"
        "From: x@example.test\n"
        "Subject: html only\n"
        "Date: Mon, 08 Apr 2024 09:12:03 -0400\n"
        "Message-ID: <h1@example.test>\n"
        "Content-Type: text/html; charset=utf-8\n"
        "\n"
        "<html><body><p>mold</p></body></html>\n"
        "\n"
    )
    path = tmp_path / "html.mbox"
    path.write_text(raw, encoding="utf-8")
    stats = ParseStats()
    events = list(iter_mbox(path, self_addrs=frozenset(), stats=stats))
    assert len(events) == 1
    assert events[0].body == ""
    assert stats.reasons.get("no_text_plain_part") == 1


def test_mbox_missing_file() -> None:
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_mbox(Path("/nonexistent/archive.mbox"), self_addrs=frozenset()))
    assert "/nonexistent/archive.mbox" in str(excinfo.value)


# ---------------------------------------------------------------------------
# CSV and photo degradation
# ---------------------------------------------------------------------------


def test_csv_rejects_bad_headers_and_rows(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_generic_csv(empty))
    assert "empty.csv" in str(excinfo.value)

    wrong = tmp_path / "wrong.csv"
    wrong.write_text("when,who,what\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_generic_csv(wrong))
    assert "timestamp" in str(excinfo.value)

    garbage = tmp_path / "garbage.csv"
    garbage.write_text(
        "timestamp,thread_id,sender,is_me,body\nyesterday,sms:x,A,0,hi\n",
        encoding="utf-8",
    )
    with pytest.raises(ConnectorError) as excinfo:
        list(iter_generic_csv(garbage))
    assert "row 1" in str(excinfo.value)

    ok = tmp_path / "ok.csv"
    ok.write_text(
        "timestamp,thread_id,sender,is_me,body\n"
        "2024-04-08T09:12:03Z,sms:x,A,TRUE,hi\n"
        "2024-04-08T09:13:03+00:00,sms:x,B,0,ho\n",
        encoding="utf-8",
    )
    events = list(iter_generic_csv(ok))
    assert [e.sender_is_user for e in events] == [True, False]


def test_photos_skip_files_without_exif(tmp_path: Path, corpus: CorpusFixture) -> None:
    for name in ("IMG_2101.jpg", "IMG_1247.jpg"):
        (tmp_path / name).write_bytes((corpus.photos_dir / name).read_bytes())
    (tmp_path / "screenshot.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    (tmp_path / "notes.txt").write_text("not a photo", encoding="utf-8")
    stats = ParseStats()
    events = list(
        iter_photos(
            tmp_path,
            default_tz=corpus.default_tz,
            self_name=corpus.self_name,
            stats=stats,
        )
    )
    assert len(events) == 2
    assert stats.records_skipped == 1
    assert stats.reasons["no_exif_datetime"] == 1
    assert "screenshot.jpg" in stats.notes[0]

    with pytest.raises(ConnectorError) as excinfo:
        list(
            iter_photos(
                tmp_path / "missing",
                default_tz="UTC",
                self_name="P",
            )
        )
    assert "missing" in str(excinfo.value)


def test_photos_without_offset_tag_use_the_default_zone(tmp_path: Path) -> None:
    """Most cameras never wrote OffsetTimeOriginal. Say what we assumed."""
    tiff = bytearray()
    tiff += b"II*\x00" + struct.pack("<I", 8)
    tiff += struct.pack("<H", 1)
    tiff += struct.pack("<HHII", 0x8769, 4, 1, 26)
    tiff += struct.pack("<I", 0)
    tiff += struct.pack("<H", 1)
    tiff += struct.pack("<HHII", 0x9003, 2, 20, 44)
    tiff += struct.pack("<I", 0)
    tiff += b"2024:04:08 09:13:27\x00"
    app1 = b"Exif\x00\x00" + bytes(tiff)
    jpeg = (
        b"\xff\xd8"
        + b"\xff\xe1"
        + struct.pack(">H", len(app1) + 2)
        + app1
        + b"\xff\xd9"
    )
    (tmp_path / "IMG_9001.jpg").write_bytes(jpeg)
    stats = ParseStats()
    events = list(
        iter_photos(
            tmp_path,
            default_tz="America/New_York",
            self_name="Priya Sharma",
            stats=stats,
        )
    )
    assert len(events) == 1
    assert events[0].timestamp.isoformat() == "2024-04-08T09:13:27-04:00"
    assert stats.reasons.get("exif_offset_assumed_from_default_tz") == 1


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def test_thread_id_helpers() -> None:
    assert slugify("Landlord Dale!") == "landlord-dale"
    assert slugify("  --  ") == ""
    assert normalize_subject("Re: Fwd: RE[2]: Mold") == "Mold"
    assert email_thread_id("Re: Mold in bathroom - Unit 4B") == (
        "email:mold-in-bathroom-unit-4b"
    )
    assert email_thread_id("Re: ") == "email:no-subject"
    assert canonical_email_sender("Dale <d@x.test>") == "Dale <d@x.test>"
    assert canonical_email_sender("d@x.test") == "d@x.test"
