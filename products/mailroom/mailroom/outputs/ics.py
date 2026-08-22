r"""M5 outputs -- ics.py: deadlines as a calendar feed.

One all-day VEVENT per :class:`~mailroom.types.ActionCard` that carries a
primary :class:`~mailroom.types.Deadline`. Two kinds of card are skipped
entirely, for the same reason -- there is nothing honest to put on a calendar:

* a card with no deadline (e.g. a scam letter whose only pressure is "within
  48 hours", which M3 deliberately does not turn into a calendar date);
* a card whose verdict is ``LIKELY_SCAM``. The scam engine did its job and
  this module used to throw the answer away: the look-alike-domain fixture --
  the phishing letter that asks for a full SSN and a bank routing number --
  exported as ``SUMMARY:Internal Revenue Service: reply by August 24, 2026``
  with three alarms and a description reading "This letter is from Internal
  Revenue Service", every warning stripped.

And an ``UNVERIFIED`` card is exported under "Unverified letter", never under
the registry display name. A sender match means "the letter CLAIMS to be from
this sender"; a calendar reminder that says it flatly, weeks later, with the
card long gone, converts that claim into an assertion.

THE MODEL READS. THE CODE DECIDES: this module never invents a date. It only
formats ``card.deadline.due_date``, which M3 already computed deterministically
and M6 already carried through untouched onto the card.

UID stability, stated precisely: ``card.doc_id`` is ``Document.doc_id``, a
sha256 of the source file NAME plus its canonical OCR text (see
``mailroom.types.Document.doc_id``). Re-scanning the same FILE yields the same
``doc_id`` and therefore the same ``UID`` (``f'{doc_id}@mailroom.local'``), so
re-exporting the same folder updates the existing event instead of duplicating
it -- calendar apps de-duplicate/replace by UID.

Identity is per FILE, not per letter, and this docstring used to claim
otherwise. Rename a letter, or scan both a photo and its transcript, and you
get two archive rows and two calendar events for one piece of mail. Hashing
the text alone would fix that and was not done: ``source_path`` is what the
reader recognizes ("the one I photographed in the kitchen"), and two files
with identical text but different names are, to this product, two things the
reader has. The duplicate-on-rename behaviour is real and is listed in the
README's limitations.

Determinism: no ``datetime.now()``/``date.today()`` anywhere in this module.
DTSTAMP (required by RFC 5545 on every VEVENT, though the SPEC's own
description of this function does not mention it) is derived from
``card.created_at``, which every caller already supplies explicitly -- so two
calls with the same input cards produce byte-identical output, as required by
SPEC test 2, without reaching for wall-clock time.
"""

from __future__ import annotations

import datetime as dt
from typing import Sequence

from icalendar import Alarm, Calendar, Event

from mailroom import config
from mailroom.types import ActionCard, ScamVerdict, format_long_date

_ALARM_OFFSETS_DAYS: tuple[int, ...] = (7, 3, 1)

#: What an UNVERIFIED card's event is called. Never the registry display name:
#: an unconfirmed letterhead is the one thing a scammer controls, and a
#: calendar entry reading "Internal Revenue Service" is an assertion this
#: product has not earned.
_UNVERIFIED_LABEL: str = "Unverified letter"


def _event_for_card(card: ActionCard, *, as_of: dt.date | None = None) -> Event | None:
    deadline = card.deadline
    if deadline is None:
        return None
    if card.scam.verdict is ScamVerdict.LIKELY_SCAM:
        # There is nothing honest to put on a calendar. The card gets this
        # right -- red banner, "do not pay, call, or share information using
        # this letter" -- and the export used to throw all of it away, emitting
        # "Internal Revenue Service: reply by August 24, 2026" with three
        # phone alarms. Weeks later the card is gone and the reader's phone is
        # enforcing the scammer's manufactured pressure window on its owner.
        return None

    due = deadline.due_date
    if card.scam.verdict is ScamVerdict.UNVERIFIED or card.sender is None:
        summary_sender = _UNVERIFIED_LABEL
        opening = "Mailroom could not confirm who sent this letter."
    else:
        summary_sender = card.sender.sender.display_name
        opening = card.summary[0] if card.summary else ""

    event = Event()
    event.add("uid", f"{card.doc_id}@mailroom.local")
    event.add("summary", f"{summary_sender}: reply by {format_long_date(due)}")
    event.add("dtstart", due)  # a date (not datetime) -> icalendar emits VALUE=DATE
    event.add("dtstamp", card.created_at)

    description = "\n".join([opening, deadline.computation, config.DISCLAIMER])
    event.add("description", description)

    # Alarms that fire before a date already in the past would never fire at
    # all; the event is still exported so the reader can see the missed date.
    if as_of is None or due >= as_of:
        for offset in _ALARM_OFFSETS_DAYS:
            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add(
                "description", f"Reminder: {summary_sender} reply by {format_long_date(due)}"
            )
            alarm.add("trigger", dt.timedelta(days=-offset))
            event.add_component(alarm)

    return event


def build_ics(
    cards: Sequence[ActionCard],
    *,
    calendar_name: str = "Mailroom deadlines",
    as_of: dt.date | None = None,
) -> bytes:
    """Build a VCALENDAR of all-day deadline reminders, one VEVENT per card
    that has a primary deadline AND is not judged a scam. Secondary deadlines
    are not exported as separate events (SPEC: "One all-day VEVENT per card
    WITH a deadline") -- the primary card page already shows secondary
    deadlines, and a calendar entry per secondary deadline would double-book
    the same letter.

    ``as_of`` (optional) suppresses alarms on deadlines already in the past.
    Passing it changes no event's identity, so the feed stays idempotent.
    """
    cal = Calendar()
    cal.add("prodid", "-//Mailroom//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", calendar_name)

    for card in cards:
        event = _event_for_card(card, as_of=as_of)
        if event is not None:
            cal.add_component(event)

    return cal.to_ical()


__all__ = ["build_ics"]
