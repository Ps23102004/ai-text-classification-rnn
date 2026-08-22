#!/usr/bin/env python3
"""Deterministic synthetic corpus generator for Exhibit A.

Generates a realistic multi-source personal message archive:

  corpus/whatsapp/landlord-dale/_chat.txt   iOS WhatsApp export, 12h clock,
                                            U+200E marks, U+202F before AM/PM
  corpus/whatsapp/sharma-fam.txt            Android WhatsApp export, 24h clock,
                                            system lines, minute precision
  corpus/email/archive.mbox                 stdlib-mailbox mbox, mixed inbox
                                            and sent mail, one multipart
                                            thread with jpg attachments
  corpus/sms/sms_export.csv                 generic CSV SMS export
  corpus/photos/IMG_*.jpg                   minimal JPEGs with real EXIF
                                            (DateTimeOriginal + OffsetTime)
  corpus/ground_truth.json                  which event ids are truly relevant
                                            and which incident each belongs to
  corpus/corpus_manifest.json               corpus statistics and file hashes

The seeded story: Priya Sharma's landlord (Dale Kowalski) ignores a black
mold problem in her bathroom from April 2024 to March 2025. The relevant
messages (including short, context-dependent ones like "again?" and
"still nothing") are buried in roughly 1,600 messages of ordinary life,
plus deliberate hard negatives (a dishwasher repair saga, building notices
about plumbing work, jokes about moldy leftovers).

There is a deliberate coverage hole: no source contains any message dated
2023-11-12 through 2024-03-18 (the user "changed phones and lost the
backups" for that stretch).

DETERMINISM: a fixed seed, no wall-clock reads, and per-source RNG streams.
Running this script twice produces byte-identical output. The generated
files are committed; regenerate only if you change this script, and then
recommit both.

NORMATIVE REFERENCE PARSERS: parse_whatsapp(), parse_mbox(), parse_csv()
and parse_photos() in this file define, together with SPEC.md, exactly how
the M1 connectors must interpret these formats. Ground-truth event ids are
computed by running these parsers over the generated files and hashing with
exhibit_a.types.compute_content_hash, so a correct M1 connector reproduces
the ground-truth ids exactly.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, parseaddr, parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
PRODUCT_ROOT = HERE.parents[1]
if str(PRODUCT_ROOT) not in sys.path:
    sys.path.insert(0, str(PRODUCT_ROOT))

from exhibit_a.types import (  # noqa: E402
    SourceKind,
    compute_content_hash,
    event_id_from_hash,
)

SEED = 20250821
GENERATOR_VERSION = "1.0.0"
TZ_NAME = "America/New_York"
TZ = ZoneInfo(TZ_NAME)
UTC = timezone.utc

SELF_NAME = "Priya Sharma"
SELF_EMAIL = "priya.sharma@fastmail.example"

SPAN_START = date(2022, 9, 5)
SPAN_END = date(2025, 8, 10)
# No events may carry a local date d with GAP_START <= d <= GAP_END.
GAP_START = date(2023, 11, 12)
GAP_END = date(2024, 3, 18)

CORPUS_DIR_DEFAULT = HERE / "corpus"

WA_LANDLORD_REL = "whatsapp/landlord-dale/_chat.txt"
WA_FAMILY_REL = "whatsapp/sharma-fam.txt"
MBOX_REL = "email/archive.mbox"
CSV_REL = "sms/sms_export.csv"
PHOTOS_REL = "photos"

THREAD_WA_LANDLORD = "whatsapp:landlord-dale"
THREAD_WA_FAMILY = "whatsapp:sharma-fam"
THREAD_PHOTOS = "photos:camera-roll"

ISSUE_NAME = "mold"
ISSUE_DESCRIPTION = (
    "My landlord Dale has been ignoring the black mold in our bathroom at "
    "Unit 4B since April 2024. I reported it to him over text, then to "
    "Harborview Property Management by email. They sent someone who just "
    "wiped it down and it keeps coming back. I need every message where I "
    "told the landlord or the management company about the mold, everything "
    "they said back, the maintenance visit scheduling texts, and my texts "
    "with Marcus about it."
)


def in_gap(d: date) -> bool:
    return GAP_START <= d <= GAP_END


def local(y: int, mo: int, d: int, h: int, mi: int, s: int = 0) -> datetime:
    return datetime(y, mo, d, h, mi, s, tzinfo=TZ)


@dataclass
class Msg:
    """A planned message, before serialization to its source format."""

    source: str  # wa_landlord | wa_family | mbox | csv | photo
    ts: datetime
    sender: str
    body: str
    is_me: bool = False
    thread: str = ""  # csv only
    rel_key: str | None = None  # incident key when ground-truth relevant
    tag: str | None = None  # e.g. "hard_negative"
    # email-only fields
    subject: str = ""
    from_name: str = ""
    from_addr: str = ""
    to_addr: str = ""
    attach_photos: tuple[str, ...] = ()
    html_alt: bool = False
    # photo-only fields
    filename: str = ""


# ---------------------------------------------------------------------------
# Scripted content: the mold issue (ground-truth relevant)
# ---------------------------------------------------------------------------

MGMT_MAINT = ("Harborview Property Management", "maintenance@harborviewpm.example")
TANYA = ("Tanya Brooks", "tanya.brooks@harborviewpm.example")
NOTICES = ("Harborview Property Management", "notices@harborviewpm.example")
PRIYA = (SELF_NAME, SELF_EMAIL)

EMAIL_SUBJECT_MOLD = "Mold in bathroom - Unit 4B"
EMAIL_SUBJECT_NOTICE = "Formal notice - mold remediation required - Unit 4B"


def scripted_relevant() -> list[Msg]:
    """All ground-truth relevant messages, hand-written, incident-keyed."""
    m: list[Msg] = []

    def wa(key: str, ts: datetime, sender: str, body: str) -> None:
        m.append(Msg("wa_landlord", ts, sender, body,
                     is_me=(sender == SELF_NAME), rel_key=key))

    def fam(key: str, ts: datetime, sender: str, body: str) -> None:
        assert ts.second == 0, "android export has minute precision"
        m.append(Msg("wa_family", ts, sender, body,
                     is_me=(sender == SELF_NAME), rel_key=key))

    def sms(key: str, ts: datetime, sender: str, thread: str, body: str) -> None:
        m.append(Msg("csv", ts, sender, body, is_me=(sender == SELF_NAME),
                     thread=thread, rel_key=key))

    def mail(key: str, ts: datetime, frm: tuple[str, str], to: tuple[str, str],
             subject: str, body: str,
             attach_photos: tuple[str, ...] = ()) -> None:
        m.append(Msg("mbox", ts, formataddr(frm) if frm[0] else frm[1],
                     body, is_me=(frm[1] == SELF_EMAIL), subject=subject,
                     from_name=frm[0], from_addr=frm[1], to_addr=to[1],
                     rel_key=key, attach_photos=attach_photos))

    P = SELF_NAME
    D = "Dale Kowalski"
    M_ = "Marcus Webb"
    FIX = "FixIt Maintenance"
    T_MARCUS = "sms:marcus-webb"
    T_FIXIT = "sms:fixit-maintenance"

    # I1: discovery and first report (2024-04-08/09)
    wa("I1", local(2024, 4, 8, 9, 12, 3), P,
       "Dale, there is black mold growing on the bathroom ceiling above the "
       "shower. A patch about the size of a dinner plate. It smells musty.")
    wa("I1", local(2024, 4, 8, 9, 13, 27), P,
       "\u200e<attached: 00000041-PHOTO-2024-04-08-09-13-27.jpg>")
    wa("I1", local(2024, 4, 8, 11, 47, 55), D,
       "Probably just mildew. Spray some bleach on it.")
    wa("I1", local(2024, 4, 8, 11, 52, 18), P,
       "It is coming through the paint, not sitting on top of it. I think "
       "there is moisture behind the wall. Can you send someone to look?")
    wa("I1", local(2024, 4, 9, 8, 30, 40), D,
       "I'll have my guy take a look next week.")

    # I2: the no-show (2024-04-22/23)
    wa("I2", local(2024, 4, 22, 17, 5, 12), P,
       "Hi Dale, it has been two weeks. Nobody has come to look at the mold.")
    wa("I2", local(2024, 4, 23, 9, 41, 2), P, "still nothing")
    wa("I2", local(2024, 4, 23, 12, 2, 47), D, "Busy month. He'll get to it.")
    sms("I2", local(2024, 4, 23, 12, 31, 9), P, T_MARCUS,
        "Landlord's guy never showed. Two weeks since I sent him the mold "
        "photos.")
    sms("I2", local(2024, 4, 23, 12, 33, 41), M_, T_MARCUS,
        "Put it in writing to the management company. Paper trail.")

    # I3: first formal email (2024-05-06/07)
    mail("I3", local(2024, 5, 6, 8, 58, 0), PRIYA, MGMT_MAINT,
         EMAIL_SUBJECT_MOLD,
         "Dear Harborview Property Management,\n"
         "\n"
         "I am writing to formally report black mold in the bathroom of "
         "Unit 4B\n"
         "at 12 Harborview Lane. I first reported this to the owner, Dale "
         "Kowalski,\n"
         "by text message on April 8. The affected area is the ceiling above "
         "the\n"
         "shower and it is spreading. Photos are attached.\n"
         "\n"
         "Please arrange a professional inspection and remediation as soon "
         "as\n"
         "possible, and confirm receipt of this request in writing.\n"
         "\n"
         "Thank you,\n"
         "Priya Sharma\n"
         "Unit 4B",
         attach_photos=("IMG_2101.jpg",))
    mail("I3", local(2024, 5, 6, 9, 3, 0), MGMT_MAINT, PRIYA,
         "Re: " + EMAIL_SUBJECT_MOLD,
         "Thank you for contacting Harborview Property Management.\n"
         "Work order HV-2214 has been created for Unit 4B.\n"
         "A representative will contact you to schedule service.\n"
         "This mailbox is monitored during business hours.")
    wa("I3", local(2024, 5, 7, 18, 20, 33), P, "any update?")
    wa("I3", local(2024, 5, 7, 19, 2, 8), D,
       "Talk to Harborview, they handle work orders now.")

    # I4: the wipe-down visit and immediate recurrence (2024-05-27..31)
    sms("I4", local(2024, 5, 27, 16, 10, 26), FIX, T_FIXIT,
        "This is Rick with FixIt Maintenance, scheduled for your unit "
        "Tuesday 9am re: work order HV-2214.")
    wa("I4", local(2024, 5, 28, 10, 15, 51), P,
       "Your guy came, sprayed something on the ceiling and wiped it off. "
       "Twenty minutes. He said it should be fine now.")
    sms("I4", local(2024, 5, 28, 10, 22, 34), P, T_MARCUS,
        "Twenty minutes and a rag. That is the mold remediation, apparently.")
    wa("I4", local(2024, 5, 30, 21, 3, 17), P, "it's back.")
    wa("I4", local(2024, 5, 31, 8, 11, 46), P, "same spot, darker this time")
    wa("I4", local(2024, 5, 31, 9, 0, 29), D, "Give it a few days to dry out.")

    # I5: 30-day follow-up email (2024-06-30..07-01)
    mail("I5", local(2024, 6, 30, 10, 15, 0), PRIYA, MGMT_MAINT,
         "Re: " + EMAIL_SUBJECT_MOLD,
         "Hello,\n"
         "\n"
         "Following up on work order HV-2214. It has now been more than 30 "
         "days\n"
         "since my written report. The only action taken was a surface "
         "wipe-down\n"
         "on May 28, and the mold returned within 48 hours. There is now a "
         "musty\n"
         "smell in the hallway closet that shares the bathroom wall.\n"
         "\n"
         "I am requesting a professional mold assessment, not another "
         "wipe-down.\n"
         "\n"
         "Priya Sharma, Unit 4B")
    fam("I5", local(2024, 6, 30, 19, 2), P,
        "Sorry to miss Sunday dinner. Spent the evening writing a formal "
        "follow-up to the management company about the mold. Month three of "
        "this.")
    mail("I5", local(2024, 7, 1, 14, 5, 0), TANYA, PRIYA,
         "Re: " + EMAIL_SUBJECT_MOLD,
         "Ms. Sharma,\n"
         "\n"
         "We have requested authorization from the property owner for a\n"
         "professional assessment of Unit 4B. We will follow up when we "
         "have\n"
         "scheduling information. Work order HV-2214 remains open.\n"
         "\n"
         "Tanya Brooks\n"
         "Harborview Property Management")
    sms("I5", local(2024, 7, 1, 14, 40, 55), P, T_MARCUS,
        "Management finally replied. They need Dale to authorize an "
        "assessment. So it is back on Dale.")

    # I6: the "condensation" assessment (2024-08-11..12)
    sms("I6", local(2024, 8, 11, 15, 2, 13), FIX, T_FIXIT,
        "FixIt Maintenance: assessment visit Monday 10am, Unit 4B, work "
        "order HV-2214.")
    wa("I6", local(2024, 8, 12, 12, 30, 42), P,
       "Your inspector spent ten minutes and says it is condensation and I "
       "should crack a window. There is mold INSIDE the wall cavity, you can "
       "see it where the paint bubbles.")
    wa("I6", local(2024, 8, 12, 14, 55, 6), D,
       "That's what the pro said. Ventilation issue.")
    sms("I6", local(2024, 8, 12, 15, 30, 58), P, T_MARCUS,
        "They are calling it condensation. In a bathroom with a working fan. "
        "Unbelievable.")

    # I7: autumn recurrence (2024-10-03/04)
    wa("I7", local(2024, 10, 3, 7, 57, 40), P,
       "\u200e<attached: 00000112-PHOTO-2024-10-03-07-57-40.jpg>")
    wa("I7", local(2024, 10, 3, 7, 58, 5), P, "again?")
    wa("I7", local(2024, 10, 3, 9, 31, 19), D, "I thought this was resolved.")
    wa("I7", local(2024, 10, 3, 9, 33, 50), P,
       "It was never fixed, it was wiped down. The stain is twice the size "
       "now and the grout is going black.")
    wa("I7", local(2024, 10, 4, 8, 12, 24), P,
       "worse today, it has spread to the corner over the window")
    sms("I7", local(2024, 10, 4, 9, 0, 37), P, T_MARCUS,
        "Mold is back and bigger. I am done being polite about it.")
    fam("I7", local(2024, 10, 4, 19, 30), P,
        "And the bathroom mold is back AGAIN, third time since spring. "
        "Landlord acts like I am imagining it.")

    # I8: the health angle (2025-01-19/20)
    wa("I8", local(2025, 1, 19, 19, 45, 11), P,
       "Maya's cough is not going away.\n"
       "The pediatrician asked if there was any damp or mold at home and I "
       "had to say yes.\n"
       "This has to be dealt with properly now. Professional remediation, "
       "not a rag.")
    sms("I8", local(2025, 1, 19, 20, 10, 48), P, T_MARCUS,
        "Told the doctor about the mold. She said document everything and "
        "push the landlord in writing.")
    mail("I8", local(2025, 1, 20, 8, 40, 0), PRIYA, MGMT_MAINT,
         "Re: " + EMAIL_SUBJECT_MOLD,
         "Hello,\n"
         "\n"
         "Work order HV-2214 is still unresolved after eight months. Our\n"
         "daughter's pediatrician has now asked about damp and mold at "
         "home\n"
         "in connection with a persistent cough.\n"
         "\n"
         "Please send me a written remediation plan within 14 days.\n"
         "\n"
         "Priya Sharma, Unit 4B")
    wa("I8", local(2025, 1, 20, 10, 5, 2), D,
       "You can't pin a cough on the bathroom. Kids get coughs in winter.")

    # I9: formal notice and resolution (2025-03-11/12)
    mail("I9", local(2025, 3, 11, 9, 5, 0), PRIYA, MGMT_MAINT,
         EMAIL_SUBJECT_NOTICE,
         "To Harborview Property Management and the owner of Unit 4B:\n"
         "\n"
         "This is formal notice that the black mold condition in the "
         "bathroom\n"
         "of Unit 4B remains unremediated. Timeline of written notice:\n"
         "\n"
         "- April 8, 2024: first report to owner Dale Kowalski by text\n"
         "- May 6, 2024: written report, work order HV-2214 opened\n"
         "- June 30, 2024: written follow-up after failed wipe-down\n"
         "- January 20, 2025: written health concern, no remediation plan\n"
         "\n"
         "If professional remediation is not scheduled within 14 days I "
         "will\n"
         "contact the city code enforcement office and pursue all remedies\n"
         "available to me, including rent escrow.\n"
         "\n"
         "Priya Sharma, Unit 4B")
    mail("I9", local(2025, 3, 12, 16, 22, 0), TANYA, PRIYA,
         "Re: " + EMAIL_SUBJECT_NOTICE,
         "Ms. Sharma,\n"
         "\n"
         "The owner has authorized full remediation for Unit 4B. Beacon\n"
         "Environmental will contact you within a few days to schedule the\n"
         "work. Work order HV-2214.\n"
         "\n"
         "Tanya Brooks\n"
         "Harborview Property Management")
    wa("I9", local(2025, 3, 12, 17, 40, 45), P,
       "Harborview says you finally authorized remediation. I have it in "
       "writing this time.")
    sms("I9", local(2025, 3, 12, 17, 55, 21), P, T_MARCUS,
        "IT IS HAPPENING. Full remediation authorized. Only took eleven "
        "months.")

    return m


INCIDENT_LABELS: dict[str, str] = {
    "I1": "First mold report to landlord, brushed off as mildew",
    "I2": "Two-week no-show after promised inspection",
    "I3": "First written complaint to management, work order HV-2214",
    "I4": "Surface wipe-down visit; mold returns within 48 hours",
    "I5": "30-day written follow-up requesting professional assessment",
    "I6": "Assessment dismisses mold as condensation",
    "I7": "Autumn recurrence, larger than before",
    "I8": "Pediatrician raises mold in connection with daughter's cough",
    "I9": "Formal notice citing remedies; owner authorizes remediation",
}


# ---------------------------------------------------------------------------
# Scripted hard negatives: lexically close to the issue, truly irrelevant
# ---------------------------------------------------------------------------


def scripted_hard_negatives() -> list[Msg]:
    m: list[Msg] = []
    P = SELF_NAME
    D = "Dale Kowalski"

    def wa(ts: datetime, sender: str, body: str) -> None:
        m.append(Msg("wa_landlord", ts, sender, body,
                     is_me=(sender == SELF_NAME), tag="hard_negative"))

    def fam(ts: datetime, sender: str, body: str) -> None:
        m.append(Msg("wa_family", ts, sender, body,
                     is_me=(sender == SELF_NAME), tag="hard_negative"))

    def sms(ts: datetime, sender: str, thread: str, body: str) -> None:
        m.append(Msg("csv", ts, sender, body, is_me=(sender == SELF_NAME),
                     thread=thread, tag="hard_negative"))

    # The dishwasher saga (2022): same landlord, same complaint rhythm,
    # overlapping vocabulary ("still waiting", "any news", "third time").
    wa(local(2022, 10, 12, 18, 22, 4), P,
       "The dishwasher stopped mid-cycle again. Third time this week.")
    wa(local(2022, 10, 12, 18, 40, 31), D, "Try flipping the breaker.")
    wa(local(2022, 10, 12, 19, 5, 12), P, "Did that. Still dead.")
    wa(local(2022, 10, 14, 9, 10, 44), D, "I'll order a part.")
    wa(local(2022, 10, 28, 17, 44, 20), P, "Any news on the dishwasher part?")
    wa(local(2022, 11, 2, 8, 15, 3), D, "Backordered. Couple more weeks.")
    wa(local(2022, 11, 20, 19, 30, 58), P, "Still waiting on that part...")
    wa(local(2022, 12, 4, 10, 2, 16), D, "Part arrived, I'll come Tuesday.")
    wa(local(2022, 12, 6, 9, 0, 27), D, "There 9am tomorrow, that work?")
    wa(local(2022, 12, 7, 12, 40, 39), P, "Dishwasher works. Thank you!")

    # Noisy neighbours (2025): complaint rhythm again, nothing to do with mold.
    wa(local(2025, 5, 14, 22, 40, 8), P,
       "The people in 5B are having another 2am party, third night this "
       "week. Can you talk to them?")
    wa(local(2025, 5, 15, 9, 12, 50), D, "I'll mention it.")
    wa(local(2025, 5, 20, 23, 25, 33), P, "Still going on. Please deal with it.")
    wa(local(2025, 5, 21, 8, 30, 14), D, "Sent them a warning.")

    # Water heater (2025): plumbing-adjacent, resolved same day.
    wa(local(2025, 6, 9, 7, 45, 21), P,
       "Water heater pilot went out overnight, no hot water in 4B.")
    wa(local(2025, 6, 9, 8, 5, 47), D, "Relighting it at lunch.")
    wa(local(2025, 6, 9, 13, 10, 2), P, "Hot water is back, thanks.")

    # Family-chat lexical traps.
    fam(local(2024, 7, 8, 21, 15), "Rohan Sharma",
        "Found actual mold growing on the leftovers in my fridge. It has a "
        "whole ecosystem going.")
    fam(local(2024, 7, 8, 21, 17), "Anita Sharma",
        "Rohan clean your fridge. That is how you get sick.")
    fam(local(2023, 4, 30, 12, 5), "Anita Sharma",
        "The basement smells damp after all that rain. Fan is running.")
    fam(local(2024, 9, 14, 10, 40), "Marcus Webb",
        "Bathroom at the gym is out of order AGAIN. Third time this month.")
    fam(local(2022, 10, 2, 14, 20), "Anita Sharma",
        "Thinking about redoing the bathroom wall tile. Send ideas.")

    # SMS lexical traps.
    sms(local(2024, 11, 9, 19, 22, 41), "Dee Alvarez", "sms:dee-alvarez",
        "The cheese plate at this place is basically a mold tasting menu "
        "lol. In a good way.")
    sms(local(2025, 2, 3, 12, 8, 5), "Dee Alvarez", "sms:dee-alvarez",
        "My shower drain is clogged and my super will not answer. Landlords, "
        "man.")
    sms(local(2024, 6, 5, 9, 30, 19), "MediQuick Pharmacy",
        "sms:mediquick-pharmacy",
        "MediQuick: your prescription is ready for pickup at the Elm St "
        "location.")

    return m


# Building notices from the SAME management company domain (hard negatives
# for any sender-based shortcut). Written as scripted emails.
def scripted_building_notices() -> list[Msg]:
    notices = [
        (local(2022, 9, 20, 9, 0, 0), "Notice: water shutoff Thursday",
         "Water will be shut off Thursday 9am-1pm for plumbing work on the\n"
         "risers. Please plan accordingly."),
        (local(2022, 11, 7, 10, 30, 0), "Elevator maintenance next week",
         "The elevator will be out of service Tuesday morning for its annual\n"
         "inspection."),
        (local(2023, 1, 17, 8, 45, 0), "Snow removal reminder",
         "Please move vehicles from the north lot by 6am tomorrow so the\n"
         "plow can get through."),
        (local(2023, 3, 6, 11, 0, 0),
         "Notice: annual dryer vent and bathroom exhaust fan cleaning",
         "Contractors will be in the building Wednesday and Thursday "
         "cleaning\n"
         "dryer vents and bathroom exhaust fans. Access to units is "
         "required."),
        (local(2023, 5, 22, 9, 15, 0), "Roof work starting Monday",
         "Roofing contractors will begin work on the flat roof sections "
         "next\n"
         "week. Expect some noise between 8am and 4pm."),
        (local(2023, 8, 14, 10, 0, 0), "Rent portal maintenance this weekend",
         "The online rent portal will be unavailable Saturday night for\n"
         "scheduled maintenance."),
        (local(2024, 4, 15, 9, 30, 0), "Spring landscaping schedule",
         "Landscapers will be on site Mondays through June. Please keep the\n"
         "walkways clear."),
        (local(2024, 9, 9, 8, 30, 0), "Notice: fire alarm testing",
         "Annual fire alarm testing will take place Wednesday between 10am\n"
         "and 2pm. Alarms will sound intermittently."),
        (local(2025, 1, 6, 9, 0, 0), "Boiler inspection notice",
         "The city boiler inspection is scheduled for Friday. Heat may "
         "cycle\n"
         "off briefly during the inspection."),
        (local(2025, 6, 23, 10, 45, 0), "Summer gym hours",
         "The basement gym will open at 6am starting next week."),
    ]
    out: list[Msg] = []
    for ts, subject, body in notices:
        out.append(Msg("mbox", ts, formataddr(NOTICES), body, is_me=False,
                       subject=subject, from_name=NOTICES[0],
                       from_addr=NOTICES[1], to_addr=SELF_EMAIL,
                       tag="hard_negative"))
    return out


# ---------------------------------------------------------------------------
# Scripted mundane landlord-thread noise (rent, packages, parking, holidays)
# ---------------------------------------------------------------------------


def landlord_mundane(rng: random.Random) -> list[Msg]:
    P = SELF_NAME
    D = "Dale Kowalski"
    out: list[Msg] = []
    out.append(Msg("wa_landlord", local(2022, 9, 6, 8, 3, 11), D,
                   "Messages and calls are end-to-end encrypted. No one "
                   "outside of this chat, not even WhatsApp, can read or "
                   "listen to them."))
    out.append(Msg("wa_landlord", local(2022, 9, 6, 8, 5, 42), P,
                   "Hi Dale, it's Priya from 4B. Saving your number from the "
                   "lease packet.", is_me=True))
    out.append(Msg("wa_landlord", local(2022, 9, 6, 8, 22, 9), D,
                   "Welcome to the building. Trash goes out Sunday nights."))

    month_names = ["January", "February", "March", "April", "May", "June",
                   "July", "August", "September", "October", "November",
                   "December"]
    rent_lines = [
        "{month} rent sent via Zelle.",
        "Rent for {month} just went through.",
        "{month} rent is on its way.",
    ]
    ack_lines = ["Received, thanks.", "Got it.", "Thanks.", "Confirmed."]
    d = date(2022, 10, 1)
    while d <= SPAN_END:
        if not in_gap(d):
            day = d.replace(day=1 + rng.randrange(3))
            if not in_gap(day):
                h, mi, s = 8 + rng.randrange(4), rng.randrange(60), rng.randrange(60)
                ts = local(day.year, day.month, day.day, h, mi, s)
                body = rng.choice(rent_lines).format(
                    month=month_names[day.month - 1])
                out.append(Msg("wa_landlord", ts, P, body, is_me=True))
                if rng.random() < 0.6:
                    ts2 = ts + timedelta(minutes=30 + rng.randrange(180),
                                         seconds=rng.randrange(60))
                    out.append(Msg("wa_landlord", ts2, D, rng.choice(ack_lines)))
        # next month
        d = (d.replace(day=28) + timedelta(days=6)).replace(day=1)

    misc = [
        (local(2022, 12, 24, 10, 5, 30), P, "Merry Christmas Dale!"),
        (local(2022, 12, 24, 11, 40, 12), D, "Same to you all."),
        (local(2023, 4, 3, 9, 18, 25), P,
         "A package for 3A ended up at our door, left it in the lobby."),
        (local(2023, 4, 3, 10, 2, 51), D, "Appreciated."),
        (local(2023, 6, 12, 8, 30, 3), D,
         "Street cleaning moves to Wednesdays this summer, heads up."),
        (local(2023, 7, 10, 9, 45, 37), D,
         "Lease renewal is in your email. Same terms."),
        (local(2023, 7, 10, 12, 15, 20), P, "Signed and sent back. Thanks."),
        (local(2024, 7, 9, 9, 40, 16), D,
         "Lease renewal in your email again. Small increase this year."),
        (local(2024, 7, 10, 8, 55, 48), P, "Saw it. We'll sign this week."),
        (local(2024, 11, 1, 18, 20, 5), P,
         "Diwali sweets on your porch, from us."),
        (local(2024, 11, 1, 19, 2, 33), D, "That is very kind, thank you."),
        (local(2025, 4, 21, 9, 10, 58), P,
         "The lobby door is sticking again by the way."),
        (local(2025, 4, 21, 14, 30, 22), D, "I'll oil it this weekend."),
    ]
    for ts, sender, body in misc:
        out.append(Msg("wa_landlord", ts, sender, body,
                       is_me=(sender == SELF_NAME)))
    return out


# ---------------------------------------------------------------------------
# Generated background noise
# ---------------------------------------------------------------------------

FAMILY_SENDERS = [SELF_NAME, "Anita Sharma", "Rohan Sharma", "Marcus Webb"]

_PLACES = ["Lucia's", "the dumpling place", "Green Bowl", "that thai spot",
           "the diner on 5th", "Casa Verde"]
_DAYS = ["Friday", "Saturday", "Sunday", "tomorrow", "tonight", "next week"]
_DISHES = ["dal", "rajma", "banana bread", "khichdi", "pav bhaji", "lasagna"]
_SHOWS = ["The Long Garden", "Copper Creek", "Night Market", "Second Shift"]
_TEAMS = ["Riverhawks", "United", "the Comets"]
_ERRANDS = ["the dry cleaning", "Maya's backpack", "the library books",
            "mom's prescription", "the charger", "the casserole dish"]
_SHORTS = ["lol", "ok", "same", "on my way", "see you there", "yes please",
           "nooo", "so good", "cannot make it, sorry", "10 min out"]

FAMILY_TEMPLATES = [
    "Dinner at {place} {day}?",
    "{dish} tonight, come over if you want",
    "Did anyone record the {team} game",
    "Mom can you send the {dish} recipe, mine came out sad",
    "Running late, be there in {n} min",
    "Who has {errand}? I cannot find it anywhere",
    "New season of {show} is out!!",
    "Maya lost another tooth, the fairy owes {n} dollars now",
    "Traffic on the bridge is unreal today",
    "Anyone want the extra {dish}? Going fast",
    "Trivia night {day}, we need a fourth",
    "https://recipes.example/{slug} try this one mom",
    "Rohan how did the interview go??",
    "Movie {day}? The new one at the Grand",
    "Aunt Kiran says hi to everyone",
    "Can someone water our plants this weekend, we are away",
    "The {team} actually won for once",
    "Farmers market run {day} morning, orders?",
    "IMG-{img}-WA{n4} (file attached)",
    "Power flickered twice tonight, anyone else?",
]
_SLUGS = ["one-pot-dal", "sunday-roast", "ginger-chai", "quick-idli",
          "lemon-cake", "monsoon-khichdi"]


def gen_family(rng: random.Random) -> list[Msg]:
    out: list[Msg] = []
    out.append(Msg("wa_family", local(2022, 9, 5, 18, 2), "",
                   'Anita Sharma created group "Sharma Fam"'))
    out.append(Msg("wa_family", local(2022, 9, 5, 18, 3), "",
                   "Anita Sharma added you"))
    out.append(Msg("wa_family", local(2022, 9, 5, 18, 3), "",
                   "Anita Sharma added Rohan Sharma"))
    out.append(Msg("wa_family", local(2022, 9, 5, 18, 4), "",
                   "Anita Sharma added Marcus Webb"))
    out.append(Msg("wa_family", local(2024, 3, 22, 10, 15), "",
                   "Rohan Sharma changed the group description"))
    d = SPAN_START
    while d <= SPAN_END:
        if not in_gap(d) and rng.random() < 0.62:
            k = rng.choice([1, 1, 1, 2, 2, 3])
            for _ in range(k):
                h = rng.randrange(7, 23)
                mi = rng.randrange(60)
                sender = rng.choice(FAMILY_SENDERS)
                if rng.random() < 0.35:
                    body = rng.choice(_SHORTS)
                else:
                    tpl = rng.choice(FAMILY_TEMPLATES)
                    body = tpl.format(
                        place=rng.choice(_PLACES), day=rng.choice(_DAYS),
                        dish=rng.choice(_DISHES), show=rng.choice(_SHOWS),
                        team=rng.choice(_TEAMS), errand=rng.choice(_ERRANDS),
                        n=rng.randrange(5, 45), slug=rng.choice(_SLUGS),
                        img="%04d%02d%02d" % (d.year, d.month, d.day),
                        n4="%04d" % rng.randrange(10000),
                    )
                out.append(Msg("wa_family", local(d.year, d.month, d.day, h, mi),
                               sender, body, is_me=(sender == SELF_NAME)))
        d += timedelta(days=1)
    # One scripted multi-line message (tests continuation-line parsing).
    out.append(Msg("wa_family", local(2023, 5, 14, 20, 30), "Anita Sharma",
                   "Grocery list for Sunday:\n- paneer\n- two onions\n"
                   "- coriander\n- the good yogurt"))
    return out


_CSV_MARCUS = [
    "Can you grab Maya at 5 today? Meeting ran over",
    "Got her, we are at the park",
    "We need milk and coffee",
    "Pasta or stir fry tonight?",
    "Leaving work now",
    "Car is making the noise again, taking it in Saturday",
    "Do not forget trash night",
    "Maya wants the blue cup, apparently this is a crisis",
    "Movie after she is down?",
    "Your mom called the landline again. The LANDLINE.",
    "Picking up the dry cleaning on my way",
    "Parent teacher conf moved to Thursday 4pm",
    "We are out of dishwasher pods",
    "Did you pay the water bill or should I",
    "Lunch downtown? I am near your office",
]
_CSV_DEE = [
    "Brunch saturday? New place on Elm",
    "You HAVE to see this show",
    "Book club is at mine this month, bring nothing",
    "https://tickets.example/riverhawks-friday you in?",
    "My sister is in town next weekend, dinner?",
    "That yoga class nearly ended me",
    "Guess who I ran into at the market",
    "Sending you the dress link, tell me it is too much",
]


def gen_csv_noise(rng: random.Random) -> list[Msg]:
    out: list[Msg] = []
    d = SPAN_START
    while d <= SPAN_END:
        if not in_gap(d):
            if rng.random() < 0.34:
                for _ in range(rng.choice([1, 1, 2])):
                    sender_me = rng.random() < 0.5
                    sender = SELF_NAME if sender_me else "Marcus Webb"
                    body = rng.choice(_CSV_MARCUS)
                    if sender_me and rng.random() < 0.3:
                        body = rng.choice(
                            ["ok", "yes", "on it", "home by 6", "love you",
                             "call me when you can", "5 min"])
                    ts = local(d.year, d.month, d.day, rng.randrange(7, 22),
                               rng.randrange(60), rng.randrange(60))
                    out.append(Msg("csv", ts, sender, body, is_me=sender_me,
                                   thread="sms:marcus-webb"))
            if rng.random() < 0.13:
                sender_me = rng.random() < 0.4
                sender = SELF_NAME if sender_me else "Dee Alvarez"
                body = rng.choice(_CSV_DEE) if not sender_me else rng.choice(
                    ["yes!!", "cannot, family thing", "send details",
                     "you are trouble", "ok twist my arm"])
                ts = local(d.year, d.month, d.day, rng.randrange(9, 23),
                           rng.randrange(60), rng.randrange(60))
                out.append(Msg("csv", ts, sender, body, is_me=sender_me,
                               thread="sms:dee-alvarez"))
            if rng.random() < 0.02:
                ts = local(d.year, d.month, d.day, 9, rng.randrange(60),
                           rng.randrange(60))
                out.append(Msg("csv", ts, "MediQuick Pharmacy",
                               "MediQuick: refill reminder for prescription "
                               "ending %04d." % rng.randrange(10000),
                               thread="sms:mediquick-pharmacy"))
        d += timedelta(days=1)
    out.append(Msg("csv", local(2024, 8, 20, 11, 5, 33), "FixIt Maintenance",
                   "FixIt Maintenance: how did we do? Reply 1-5 to rate your "
                   "recent service visit.", thread="sms:fixit-maintenance"))
    # A quoted multi-line CSV body (tests csv quoting).
    out.append(Msg("csv", local(2023, 9, 2, 12, 40, 7), "Marcus Webb",
                   "Shopping list:\nmilk\ncoffee\nthe good bread",
                   thread="sms:marcus-webb"))
    return out


_WORK_SUBJECTS = ["Q3 sprint notes", "Standup summary", "Offsite logistics",
                  "Design review follow-up", "Hiring loop for the data role"]
_WORK_PEERS = [("Jordan Liu", "jordan.liu@planwell.example"),
               ("Sam Okafor", "sam.okafor@planwell.example"),
               ("Renee Park", "renee.park@planwell.example")]
_RECEIPT_SENDERS = [
    ("BookHarbor Orders", "orders@bookharbor.example",
     "Your BookHarbor order #{n} has shipped",
     "Your order #{n} is on its way.\nTrack it any time from your account."),
    ("City Museum", "tickets@citymuseum.example",
     "Your City Museum tickets for {day}",
     "Your {k} tickets are attached to your account.\nDoors open at 10am."),
    ("GreenGrocer", "receipts@greengrocer.example",
     "Your GreenGrocer delivery receipt",
     "Thanks for your order.\nTotal charged: ${amt}.{cents}"),
]


def gen_mbox_noise(rng: random.Random) -> list[Msg]:
    out: list[Msg] = []
    # Weekly newsletter, Mondays 08:30, skipping the coverage gap.
    d = SPAN_START
    while d.weekday() != 0:
        d += timedelta(days=1)
    week = 0
    while d <= SPAN_END:
        if not in_gap(d):
            body = ("This week on the trail:\n"
                    "- Group run %s at 7am, meet at the trailhead\n"
                    "- Trail conditions: %s\n"
                    "Reply to this email to volunteer for water duty."
                    % (rng.choice(["Saturday", "Sunday"]),
                       rng.choice(["dry", "muddy in spots", "excellent",
                                   "icy at the north loop"])))
            out.append(Msg("mbox", local(d.year, d.month, d.day, 8, 30, 0),
                           formataddr(("Rail Trail Runners",
                                       "weekly@railtrailrunners.example")),
                           body, subject="Rail Trail Runners - Week of %s %d, %d"
                           % (d.strftime("%B"), d.day, d.year),
                           from_name="Rail Trail Runners",
                           from_addr="weekly@railtrailrunners.example",
                           to_addr=SELF_EMAIL,
                           html_alt=(week % 8 == 0)))
        week += 1
        d += timedelta(days=7)
    # Receipts.
    d = SPAN_START
    while d <= SPAN_END:
        if not in_gap(d) and rng.random() < 0.035:
            name, addr, subj, body = rng.choice(_RECEIPT_SENDERS)
            n = rng.randrange(10000, 99999)
            out.append(Msg(
                "mbox", local(d.year, d.month, d.day, 10 + rng.randrange(8),
                              rng.randrange(60), 0),
                formataddr((name, addr)),
                body.format(n=n, day=rng.choice(_DAYS), k=rng.randrange(2, 5),
                            amt=rng.randrange(20, 140),
                            cents="%02d" % rng.randrange(100)),
                subject=subj.format(n=n, day=rng.choice(_DAYS)),
                from_name=name, from_addr=addr, to_addr=SELF_EMAIL))
        d += timedelta(days=1)
    # Work threads: short bursts of 2-4 messages, some sent by Priya.
    d = SPAN_START
    while d <= SPAN_END:
        if not in_gap(d) and d.weekday() < 5 and rng.random() < 0.10:
            subject = rng.choice(_WORK_SUBJECTS)
            burst = rng.choice([2, 2, 3, 4])
            t0 = local(d.year, d.month, d.day, 9 + rng.randrange(7),
                       rng.randrange(60), 0)
            for i in range(burst):
                ts = t0 + timedelta(minutes=17 * i + rng.randrange(12))
                if rng.random() < 0.3:
                    frm = PRIYA
                    to = rng.choice(_WORK_PEERS)
                else:
                    frm = rng.choice(_WORK_PEERS)
                    to = PRIYA
                body = rng.choice([
                    "Notes from today attached to the doc. Main risks "
                    "unchanged.",
                    "Can you take the first agenda item? I will cover the "
                    "rest.",
                    "Rescheduling to 2pm, room conflict.",
                    "Draft is ready for a pass when you have twenty minutes.",
                    "Numbers look fine after the fix. Shipping the report.",
                    "Adding this to Thursday's agenda.",
                ])
                out.append(Msg("mbox", ts, formataddr(frm), body,
                               is_me=(frm[1] == SELF_EMAIL),
                               subject=("Re: " + subject) if i else subject,
                               from_name=frm[0], from_addr=frm[1],
                               to_addr=to[1]))
        d += timedelta(days=1)
    # Personal mail from Anita.
    d = SPAN_START
    while d <= SPAN_END:
        if not in_gap(d) and rng.random() < 0.02:
            out.append(Msg(
                "mbox", local(d.year, d.month, d.day, 19, rng.randrange(60), 0),
                formataddr(("Anita Sharma", "anita.sharma@webmail.example")),
                rng.choice([
                    "Forwarding the %s recipe you asked about.\nDo not skip "
                    "the tempering step." % rng.choice(_DISHES),
                    "Photos from the weekend are in the shared album.\nMaya "
                    "is getting so tall.",
                    "Call me when you are free, nothing urgent.",
                ]),
                subject=rng.choice(["Recipe", "Photos from the weekend",
                                    "Call when free"]),
                from_name="Anita Sharma",
                from_addr="anita.sharma@webmail.example",
                to_addr=SELF_EMAIL))
        d += timedelta(days=1)
    return out


def gen_photos() -> list[Msg]:
    return [
        Msg("photo", local(2023, 6, 17, 11, 24, 3), SELF_NAME, "",
            is_me=True, filename="IMG_1247.jpg"),
        Msg("photo", local(2024, 4, 8, 9, 13, 27), SELF_NAME, "",
            is_me=True, filename="IMG_2101.jpg", rel_key=None,
            tag="supporting_photo:I1"),
        Msg("photo", local(2024, 10, 3, 7, 57, 40), SELF_NAME, "",
            is_me=True, filename="IMG_4415.jpg", tag="supporting_photo:I7"),
        Msg("photo", local(2025, 5, 4, 15, 40, 12), SELF_NAME, "",
            is_me=True, filename="IMG_5233.jpg"),
    ]


# ---------------------------------------------------------------------------
# Minimal JPEG with real EXIF (DateTimeOriginal + OffsetTimeOriginal)
# ---------------------------------------------------------------------------


def _exif_tiff(dt_str: str, offset_str: str) -> bytes:
    """Little-endian TIFF blob: IFD0 -> ExifIFD -> the two datetime tags."""
    assert len(dt_str) == 19 and len(offset_str) == 6
    dt_b = dt_str.encode("ascii") + b"\x00"      # 20 bytes
    off_b = offset_str.encode("ascii") + b"\x00"  # 7 bytes
    ifd0_off = 8
    exif_ifd_off = ifd0_off + 2 + 1 * 12 + 4      # 26
    data_off = exif_ifd_off + 2 + 2 * 12 + 4      # 56
    dt_off = data_off
    off_off = data_off + len(dt_b)                # 76
    out = bytearray()
    out += b"II*\x00" + struct.pack("<I", ifd0_off)
    # IFD0: one entry, ExifIFDPointer (0x8769, LONG)
    out += struct.pack("<H", 1)
    out += struct.pack("<HHII", 0x8769, 4, 1, exif_ifd_off)
    out += struct.pack("<I", 0)  # next IFD
    # Exif IFD: DateTimeOriginal (0x9003, ASCII), OffsetTimeOriginal (0x9011)
    out += struct.pack("<H", 2)
    out += struct.pack("<HHII", 0x9003, 2, len(dt_b), dt_off)
    out += struct.pack("<HHII", 0x9011, 2, len(off_b), off_off)
    out += struct.pack("<I", 0)
    out += dt_b + off_b
    return bytes(out)


def build_jpeg_with_exif(ts: datetime, comment: str) -> bytes:
    """A minimal but structurally valid 1x1 grayscale baseline JPEG whose
    APP1 segment carries real EXIF datetime tags. Our EXIF connector reads
    only the APP1 TIFF data; the image payload exists so the file is a real
    JPEG, not a bare EXIF blob."""
    offset = ts.utcoffset()
    assert offset is not None
    total_min = int(offset.total_seconds() // 60)
    sign = "+" if total_min >= 0 else "-"
    offset_str = "%s%02d:%02d" % (sign, abs(total_min) // 60, abs(total_min) % 60)
    tiff = _exif_tiff(ts.strftime("%Y:%m:%d %H:%M:%S"), offset_str)
    app1 = b"Exif\x00\x00" + tiff
    com = comment.encode("ascii")
    dqt = b"\x00" + bytes([16] * 64)
    sof = struct.pack(">BHHB", 8, 1, 1, 1) + bytes([1, 0x11, 0])
    dht_dc = bytes([0x00]) + bytes([1] + [0] * 15) + bytes([0x00])
    dht_ac = bytes([0x10]) + bytes([1] + [0] * 15) + bytes([0x00])
    sos = bytes([1, 1, 0x00, 0, 63, 0])
    parts = [
        b"\xff\xd8",
        b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1,
        b"\xff\xfe" + struct.pack(">H", len(com) + 2) + com,
        b"\xff\xdb" + struct.pack(">H", len(dqt) + 2) + dqt,
        b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof,
        b"\xff\xc4" + struct.pack(">H", len(dht_dc) + 2) + dht_dc,
        b"\xff\xc4" + struct.pack(">H", len(dht_ac) + 2) + dht_ac,
        b"\xff\xda" + struct.pack(">H", len(sos) + 2) + sos,
        bytes([0x3F]),
        b"\xff\xd9",
    ]
    return b"".join(parts)


def read_jpeg_exif_datetime(data: bytes) -> datetime:
    """Normative minimal EXIF reader: APP1 -> TIFF -> Exif IFD ->
    DateTimeOriginal (0x9003) + OffsetTimeOriginal (0x9011)."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG (missing SOI)")
    i = 2
    tiff: bytes | None = None
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        if marker in (0xD8, 0xD9):
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        seg = data[i + 4:i + 2 + seg_len]
        if marker == 0xE1 and seg[:6] == b"Exif\x00\x00":
            tiff = seg[6:]
            break
        i += 2 + seg_len
    if tiff is None:
        raise ValueError("no EXIF APP1 segment found")
    endian = "<" if tiff[:2] == b"II" else ">"
    (ifd0_off,) = struct.unpack(endian + "I", tiff[4:8])

    def read_ifd(off: int) -> dict[int, tuple[int, int, int]]:
        (count,) = struct.unpack(endian + "H", tiff[off:off + 2])
        entries: dict[int, tuple[int, int, int]] = {}
        for k in range(count):
            base = off + 2 + 12 * k
            tag, typ, n, val = struct.unpack(endian + "HHII",
                                             tiff[base:base + 12])
            entries[tag] = (typ, n, val)
        return entries

    def read_ascii(entry: tuple[int, int, int]) -> str:
        _typ, n, val = entry
        raw = tiff[val:val + n] if n > 4 else struct.pack(endian + "I", val)[:n]
        return raw.rstrip(b"\x00").decode("ascii")

    ifd0 = read_ifd(ifd0_off)
    if 0x8769 not in ifd0:
        raise ValueError("no Exif IFD pointer")
    exif = read_ifd(ifd0[0x8769][2])
    if 0x9003 not in exif:
        raise ValueError("no DateTimeOriginal")
    dt = datetime.strptime(read_ascii(exif[0x9003]), "%Y:%m:%d %H:%M:%S")
    if 0x9011 in exif:
        off_s = read_ascii(exif[0x9011])
        sign = 1 if off_s[0] == "+" else -1
        hh, mm = int(off_s[1:3]), int(off_s[4:6])
        return dt.replace(tzinfo=timezone(sign * timedelta(hours=hh, minutes=mm)))
    raise ValueError("no OffsetTimeOriginal; caller must supply a default tz")


# ---------------------------------------------------------------------------
# Serializers (write the actual export files)
# ---------------------------------------------------------------------------


def write_wa_ios(path: Path, msgs: list[Msg]) -> None:
    """iOS WhatsApp _chat.txt: [M/D/YY, H:MM:SS<U+202F>AM] Sender: body,
    with U+200E before the bracket on attachment lines."""
    lines: list[str] = []
    for m in msgs:
        t = m.ts
        h12 = t.hour % 12 or 12
        ampm = "AM" if t.hour < 12 else "PM"
        stamp = "[%d/%d/%02d, %d:%02d:%02d\u202f%s]" % (
            t.month, t.day, t.year % 100, h12, t.minute, t.second, ampm)
        prefix = "\u200e" if m.body.startswith("\u200e") else ""
        lines.append("%s%s %s: %s" % (prefix, stamp, m.sender, m.body))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_wa_android(path: Path, msgs: list[Msg]) -> None:
    """Android WhatsApp export: M/D/YY, HH:MM - Sender: body, 24h clock,
    minute precision; system lines have no 'Sender: ' part."""
    lines: list[str] = []
    for m in msgs:
        t = m.ts
        stamp = "%d/%d/%02d, %02d:%02d" % (t.month, t.day, t.year % 100,
                                           t.hour, t.minute)
        if m.sender:
            lines.append("%s - %s: %s" % (stamp, m.sender, m.body))
        else:
            lines.append("%s - %s" % (stamp, m.body))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_csv_file(path: Path, msgs: list[Msg]) -> None:
    import csv as _csv
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = _csv.writer(f)
        w.writerow(["timestamp", "thread_id", "sender", "is_me", "body"])
        for m in msgs:
            w.writerow([m.ts.isoformat(), m.thread, m.sender,
                        "1" if m.is_me else "0", m.body])


def write_mbox_file(path: Path, msgs: list[Msg],
                    photo_bytes: dict[str, bytes]) -> None:
    import mailbox
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    box = mailbox.mbox(str(path))
    box.lock()
    try:
        for i, m in enumerate(msgs):
            em = EmailMessage()
            em["From"] = formataddr((m.from_name, m.from_addr)) \
                if m.from_name else m.from_addr
            em["To"] = m.to_addr
            em["Subject"] = m.subject
            em["Date"] = format_datetime(m.ts)
            em["Message-ID"] = "<m%05d@corpus.example>" % i
            em.set_content(m.body)
            if m.html_alt:
                em.add_alternative(
                    "<html><body><p>%s</p></body></html>"
                    % m.body.replace("\n", "<br>"), subtype="html")
            for fname in m.attach_photos:
                em.add_attachment(photo_bytes[fname], maintype="image",
                                  subtype="jpeg", filename=fname)
            if em.is_multipart():
                # email would otherwise generate a random MIME boundary,
                # breaking byte-identical regeneration.
                em.set_boundary("=-corpus-boundary-%05d" % i)
            stamp = m.ts.astimezone(UTC).strftime("%a %b %d %H:%M:%S %Y")
            em.set_unixfrom("From %s %s" % (m.from_addr, stamp))
            box.add(em)
        box.flush()
    finally:
        box.unlock()
        box.close()


def write_photo_files(dirpath: Path, msgs: list[Msg]) -> dict[str, bytes]:
    dirpath.mkdir(parents=True, exist_ok=True)
    out: dict[str, bytes] = {}
    for m in msgs:
        data = build_jpeg_with_exif(m.ts, m.filename)
        (dirpath / m.filename).write_bytes(data)
        out[m.filename] = data
    return out


# ---------------------------------------------------------------------------
# Normative reference parsers (M1 connectors must agree with these)
# ---------------------------------------------------------------------------

WA_IOS_RE = re.compile(
    r"^\[(\d{1,2})/(\d{1,2})/(\d{2,4}), "
    "(\\d{1,2}):(\\d{2}):(\\d{2})[\u202f ]?(AM|PM)\\] (.*)$")
WA_ANDROID_RE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{2,4}), (\d{1,2}):(\d{2}) - (.*)$")


@dataclass
class ParsedMsg:
    thread_id: str
    sender: str
    ts: datetime
    body: str
    source_file: str
    source_row_ref: str
    source_kind: SourceKind
    is_me: bool = False


def _wa_year(y: int) -> int:
    return y + 2000 if y < 100 else y


def parse_whatsapp(path: Path, *, default_tz: str, self_name: str,
                   chat_key: str | None = None) -> list[ParsedMsg]:
    """Normative WhatsApp parser: handles the iOS 12h format (with U+200E /
    U+200F line marks and U+202F before AM/PM), the Android 24h format,
    multi-line messages (continuation lines), Android system lines (no
    'Sender: '), and attachment placeholder lines kept verbatim in body."""
    tz = ZoneInfo(default_tz)
    if chat_key is None:
        chat_key = (path.parent.name if path.name == "_chat.txt"
                    else path.stem)
    chat_key = slugify(chat_key)
    thread_id = "whatsapp:" + chat_key
    out: list[ParsedMsg] = []
    current: ParsedMsg | None = None
    with path.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            raw = line.rstrip("\n")
            stripped = raw.lstrip("\u200e\u200f\ufeff")
            m_ios = WA_IOS_RE.match(stripped)
            m_and = WA_ANDROID_RE.match(stripped) if not m_ios else None
            if m_ios:
                mo, d, y, h, mi, s, ampm, rest = m_ios.groups()
                hour = int(h) % 12 + (12 if ampm == "PM" else 0)
                ts = datetime(_wa_year(int(y)), int(mo), int(d), hour,
                              int(mi), int(s), tzinfo=tz)
            elif m_and:
                mo, d, y, h, mi, rest = m_and.groups()
                ts = datetime(_wa_year(int(y)), int(mo), int(d), int(h),
                              int(mi), tzinfo=tz)
            else:
                if current is not None:
                    current.body += "\n" + raw
                continue
            if current is not None:
                out.append(current)
            if ": " in rest:
                sender, body = rest.split(": ", 1)
            else:
                sender, body = "", rest
            current = ParsedMsg(thread_id, sender, ts, body,
                                str(path), "line=%d" % lineno,
                                SourceKind.WHATSAPP,
                                is_me=(sender == self_name))
    if current is not None:
        out.append(current)
    return out


_SUBJECT_PREFIX_RE = re.compile(r"^(re|fwd|fw)(\[\d+\])?:\s*", re.IGNORECASE)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def normalize_subject(subject: str) -> str:
    s = subject.strip()
    while True:
        s2 = _SUBJECT_PREFIX_RE.sub("", s)
        if s2 == s:
            break
        s = s2.strip()
    return s


def email_thread_id(subject: str) -> str:
    return "email:" + (slugify(normalize_subject(subject)) or "no-subject")


def canonical_email_sender(from_header: str) -> str:
    name, addr = parseaddr(from_header)
    return "%s <%s>" % (name, addr) if name else addr


def parse_mbox(path: Path, *, self_addrs: frozenset[str]) -> list[ParsedMsg]:
    """Normative mbox parser: modern email policy, first text/plain body
    part via get_body, subject-slug threading, From-header canonical sender."""
    import email
    import mailbox
    from email import policy

    box = mailbox.mbox(
        str(path),
        factory=lambda f: email.message_from_binary_file(f, policy=policy.default))
    out: list[ParsedMsg] = []
    try:
        for key in sorted(box.keys()):
            msg = box[key]
            from_header = str(msg.get("From", ""))
            sender = canonical_email_sender(from_header)
            _, addr = parseaddr(from_header)
            ts = parsedate_to_datetime(str(msg.get("Date")))
            part = msg.get_body(preferencelist=("plain",))
            body = part.get_content() if part is not None else ""
            msgid = str(msg.get("Message-ID", "")).strip()
            out.append(ParsedMsg(
                email_thread_id(str(msg.get("Subject", ""))), sender, ts,
                body, str(path), "key=%d;message-id=%s" % (key, msgid),
                SourceKind.EMAIL_MBOX, is_me=(addr in self_addrs)))
    finally:
        box.close()
    return out


def parse_csv(path: Path) -> list[ParsedMsg]:
    """Normative CSV parser: header row `timestamp,thread_id,sender,is_me,
    body`; ISO-8601 timestamps with offset; is_me in {0,1}."""
    import csv as _csv
    out: list[ParsedMsg] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        for i, row in enumerate(_csv.DictReader(f), start=1):
            ts = datetime.fromisoformat(row["timestamp"])
            if ts.tzinfo is None:
                raise ValueError("CSV timestamps must carry a UTC offset")
            out.append(ParsedMsg(row["thread_id"], row["sender"], ts,
                                 row["body"], str(path), "row=%d" % i,
                                 SourceKind.GENERIC_CSV,
                                 is_me=(row["is_me"] == "1")))
    return out


def parse_photos(dirpath: Path, *, self_name: str) -> list[ParsedMsg]:
    """Normative photo parser: EXIF DateTimeOriginal + OffsetTimeOriginal,
    empty body, thread photos:camera-roll, row_ref = filename."""
    out: list[ParsedMsg] = []
    for p in sorted(dirpath.glob("*.jpg")):
        ts = read_jpeg_exif_datetime(p.read_bytes())
        out.append(ParsedMsg(THREAD_PHOTOS, self_name, ts, "", str(p),
                             p.name, SourceKind.PHOTO_EXIF, is_me=True))
    return out


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def _plan_thread(m: Msg) -> tuple[SourceKind, str]:
    if m.source == "wa_landlord":
        return SourceKind.WHATSAPP, THREAD_WA_LANDLORD
    if m.source == "wa_family":
        return SourceKind.WHATSAPP, THREAD_WA_FAMILY
    if m.source == "mbox":
        return SourceKind.EMAIL_MBOX, email_thread_id(m.subject)
    if m.source == "csv":
        return SourceKind.GENERIC_CSV, m.thread
    if m.source == "photo":
        return SourceKind.PHOTO_EXIF, THREAD_PHOTOS
    raise ValueError(m.source)


def _plan_key(m: Msg) -> tuple[str, str, str, str]:
    kind, thread = _plan_thread(m)
    return (kind.value, thread, m.sender,
            m.ts.astimezone(UTC).isoformat(timespec="microseconds"))


def _dedup_bump(msgs: list[Msg]) -> None:
    """Ensure no two planned messages share (kind, thread, sender, ts, body):
    identical content hashes would (correctly) dedup in the store, which
    would silently shrink the corpus. Bump timestamps deterministically."""
    seen: set[str] = set()
    for m in msgs:
        while True:
            kind, thread = _plan_thread(m)
            h = compute_content_hash(kind, thread, m.sender, m.ts, m.body)
            if h not in seen:
                seen.add(h)
                break
            step = timedelta(minutes=1) if m.source == "wa_family" \
                else timedelta(seconds=17)
            m.ts = m.ts + step


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build_corpus(out_dir: Path) -> dict:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    rng_land = random.Random(SEED + 1)
    rng_fam = random.Random(SEED + 2)
    rng_csv = random.Random(SEED + 3)
    rng_mbox = random.Random(SEED + 4)

    relevant = scripted_relevant()
    hard_neg = scripted_hard_negatives() + scripted_building_notices()
    photos = gen_photos()

    by_source: dict[str, list[Msg]] = {
        "wa_landlord": [], "wa_family": [], "mbox": [], "csv": [],
        "photo": photos,
    }
    for m in (relevant + hard_neg + landlord_mundane(rng_land)
              + gen_family(rng_fam) + gen_csv_noise(rng_csv)
              + gen_mbox_noise(rng_mbox)):
        by_source[m.source].append(m)

    for msgs in by_source.values():
        msgs.sort(key=lambda m: (m.ts, m.sender, m.body))
    all_msgs = [m for msgs in by_source.values() for m in msgs]
    _dedup_bump(all_msgs)
    for msgs in by_source.values():
        msgs.sort(key=lambda m: (m.ts, m.sender, m.body))

    # Write the files.
    photo_bytes = write_photo_files(out_dir / PHOTOS_REL, by_source["photo"])
    write_wa_ios(out_dir / WA_LANDLORD_REL, by_source["wa_landlord"])
    write_wa_android(out_dir / WA_FAMILY_REL, by_source["wa_family"])
    write_csv_file(out_dir / CSV_REL, by_source["csv"])
    write_mbox_file(out_dir / MBOX_REL, by_source["mbox"], photo_bytes)

    # Re-parse everything with the normative parsers and compute event ids.
    parsed: list[ParsedMsg] = []
    parsed += parse_whatsapp(out_dir / WA_LANDLORD_REL,
                             default_tz=TZ_NAME, self_name=SELF_NAME)
    parsed += parse_whatsapp(out_dir / WA_FAMILY_REL,
                             default_tz=TZ_NAME, self_name=SELF_NAME)
    parsed += parse_mbox(out_dir / MBOX_REL,
                         self_addrs=frozenset({SELF_EMAIL}))
    parsed += parse_csv(out_dir / CSV_REL)
    parsed += parse_photos(out_dir / PHOTOS_REL, self_name=SELF_NAME)

    ids: dict[str, ParsedMsg] = {}
    index: dict[tuple[str, str, str, str], list[tuple[str, ParsedMsg]]] = {}
    for pm in parsed:
        h = compute_content_hash(pm.source_kind, pm.thread_id, pm.sender,
                                 pm.ts, pm.body)
        eid = event_id_from_hash(h)
        if eid in ids:
            raise AssertionError("duplicate event id in corpus: %s (%r / %r)"
                                 % (eid, pm.body[:40], ids[eid].body[:40]))
        ids[eid] = pm
        key = (pm.source_kind.value, pm.thread_id, pm.sender,
               pm.ts.astimezone(UTC).isoformat(timespec="microseconds"))
        index.setdefault(key, []).append((eid, pm))

    def match(m: Msg) -> tuple[str, ParsedMsg]:
        key = _plan_key(m)
        if key not in index:
            raise AssertionError("scripted message not found after parse: "
                                 "%r %s %r" % (key, m.source, m.body[:60]))
        hits = [(eid, pm) for eid, pm in index[key]
                if pm.body in (m.body, m.body + "\n")]
        if len(hits) != 1:
            raise AssertionError("expected exactly one match for %s %r, "
                                 "got %d" % (m.source, m.body[:60], len(hits)))
        return hits[0]

    # Ground truth: relevant ids grouped into incidents.
    incidents: dict[str, list[tuple[str, ParsedMsg]]] = {}
    for m in relevant:
        assert m.rel_key is not None
        incidents.setdefault(m.rel_key, []).append(match(m))
    incident_records = []
    for ordinal, key in enumerate(sorted(incidents,
                                         key=lambda k: int(k[1:])), start=1):
        evs = sorted(incidents[key], key=lambda t: t[1].ts)
        incident_records.append({
            "key": key,
            "ordinal": ordinal,
            "label": INCIDENT_LABELS[key],
            "event_ids": [eid for eid, _ in evs],
            "start": evs[0][1].ts.astimezone(UTC).isoformat(),
            "end": evs[-1][1].ts.astimezone(UTC).isoformat(),
        })
    relevant_ids = sorted(eid for rec in incident_records
                          for eid in rec["event_ids"])

    hard_negative_ids = sorted(match(m)[0] for m in hard_neg)

    def find_relevant(prefix: str) -> str:
        hits = [eid for eid in relevant_ids
                if ids[eid].body.startswith(prefix)]
        assert len(hits) == 1, "seed lookup %r -> %d hits" % (prefix, len(hits))
        return hits[0]

    seed_ids = [
        find_relevant("Dale, there is black mold growing"),
        find_relevant("Dear Harborview Property Management"),
        find_relevant("Your inspector spent ten minutes"),
    ]
    short_relevant = sorted(eid for eid in relevant_ids
                            if len(ids[eid].body) <= 15)

    run_self_checks(parsed, ids, relevant_ids, incident_records,
                    short_relevant)

    supporting = {}
    for m in photos:
        if m.tag and m.tag.startswith("supporting_photo:"):
            supporting.setdefault(m.tag.split(":", 1)[1], []).append(m.filename)

    ground_truth = {
        "generator": {"seed": SEED, "version": GENERATOR_VERSION,
                      "script": "tests/fixtures/make_corpus.py"},
        "identity": {"self_name": SELF_NAME, "self_email": SELF_EMAIL,
                     "default_tz": TZ_NAME},
        "corpus_files": {"wa_landlord": WA_LANDLORD_REL,
                         "wa_family": WA_FAMILY_REL, "mbox": MBOX_REL,
                         "csv": CSV_REL, "photos_dir": PHOTOS_REL},
        "issue": {"name": ISSUE_NAME, "description": ISSUE_DESCRIPTION},
        "suggested_seed_event_ids": seed_ids,
        "relevant_event_ids": relevant_ids,
        "incidents": incident_records,
        "hard_negative_event_ids": hard_negative_ids,
        "short_relevant_event_ids": short_relevant,
        "coverage_gap": {"start_date": GAP_START.isoformat(),
                         "end_date": GAP_END.isoformat()},
        "supporting_photos": supporting,
        "notes": (
            "Relevance ground truth covers text messages and emails only. "
            "The two wall photos are listed under supporting_photos and are "
            "deliberately excluded from relevant_event_ids: they have no "
            "text, so text retrieval cannot be expected to find them; they "
            "exercise the EXIF connector and coverage reporting instead."),
    }

    per_file: dict[str, int] = {}
    for pm in parsed:
        rel = str(Path(pm.source_file).relative_to(out_dir))
        per_file[rel] = per_file.get(rel, 0) + 1
    all_ts = sorted(pm.ts.astimezone(UTC) for pm in parsed)
    manifest = {
        "generator": {"seed": SEED, "version": GENERATOR_VERSION},
        "total_events": len(parsed),
        "events_by_file": dict(sorted(per_file.items())),
        "span_utc": {"first": all_ts[0].isoformat(),
                     "last": all_ts[-1].isoformat()},
        "coverage_gap": {"start_date": GAP_START.isoformat(),
                         "end_date": GAP_END.isoformat()},
        "relevant_count": len(relevant_ids),
        "incident_count": len(incident_records),
        "hard_negative_count": len(hard_negative_ids),
        "file_sha256": {},
    }
    for rel in sorted(per_file):
        manifest["file_sha256"][rel] = _sha256_file(out_dir / rel)

    (out_dir / "ground_truth.json").write_text(
        json.dumps(ground_truth, indent=2, sort_keys=False) + "\n",
        encoding="utf-8")
    (out_dir / "corpus_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=False) + "\n",
        encoding="utf-8")
    return manifest


def run_self_checks(parsed: list[ParsedMsg], ids: dict[str, ParsedMsg],
                    relevant_ids: list[str], incident_records: list[dict],
                    short_relevant: list[str]) -> None:
    n = len(parsed)
    assert 1200 <= n <= 2500, "corpus size %d outside 1200..2500" % n
    assert 25 <= len(relevant_ids) <= 45, len(relevant_ids)
    assert 6 <= len(incident_records) <= 10, len(incident_records)
    assert len(short_relevant) >= 4, (
        "need >= 4 short context-dependent relevant messages, got %d"
        % len(short_relevant))

    # Sources represented.
    kinds = {pm.source_kind for pm in parsed}
    assert {SourceKind.WHATSAPP, SourceKind.EMAIL_MBOX,
            SourceKind.GENERIC_CSV, SourceKind.PHOTO_EXIF} <= kinds
    rel_kinds = {ids[eid].source_kind for eid in relevant_ids}
    assert {SourceKind.WHATSAPP, SourceKind.EMAIL_MBOX,
            SourceKind.GENERIC_CSV} <= rel_kinds, rel_kinds

    # The seeded coverage gap is empty in every source, and is the only
    # global gap longer than 12 days.
    tz = TZ
    for pm in parsed:
        d = pm.ts.astimezone(tz).date()
        assert not in_gap(d), "event inside coverage gap: %r" % pm.body[:50]
    all_ts = sorted(pm.ts for pm in parsed)
    gap_len_days = (GAP_END - GAP_START).days
    assert gap_len_days >= 120, gap_len_days
    for a, b in zip(all_ts, all_ts[1:]):
        delta_days = (b - a).total_seconds() / 86400.0
        if delta_days > 12:
            da, db = a.astimezone(tz).date(), b.astimezone(tz).date()
            assert da < GAP_START and db > GAP_END, (
                "unexpected global gap of %.1f days: %s .. %s"
                % (delta_days, a, b))

    # Incident geometry: intra-incident consecutive spacing < 66h (so a 72h
    # segmentation clusters each incident whole), incidents >= 10 days apart
    # (so no default segmentation merges two incidents).
    prev_end: datetime | None = None
    for rec in incident_records:
        evs = sorted(ids[eid].ts for eid in rec["event_ids"])
        for a, b in zip(evs, evs[1:]):
            hours = (b - a).total_seconds() / 3600.0
            assert hours < 66, "%s intra gap %.1fh" % (rec["key"], hours)
        if prev_end is not None:
            days = (evs[0] - prev_end).total_seconds() / 86400.0
            assert days >= 10, "%s starts %.1fd after previous" % (
                rec["key"], days)
        prev_end = evs[-1]


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=CORPUS_DIR_DEFAULT)
    args = ap.parse_args()
    manifest = build_corpus(args.out)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
