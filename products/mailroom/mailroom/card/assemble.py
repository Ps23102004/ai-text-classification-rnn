r"""M6 assembly: turn every other module's output into one ActionCard.

This is the integration point named in the SPEC's composition diagram --
``card (M6) -> build_action_card composes all of the above -> ActionCard`` --
and the only module allowed to import M1 through M5 together. It does not
extract, classify, or write a single new fact or sentence itself; it calls
the deterministic extractors (M3), the deterministic sender/scam engine (M2),
the model-assisted-but-validated block labelling and summary (M4), and
decides ORDER and SUPPRESSION: what a reader sees first, and what must never
be shown at all (payment instructions on a scam letter, an SSN, an
unvalidated sentence).

THE MODEL READS. THE CODE DECIDES. Nothing in this file invents a sentence.
:func:`build_next_steps` is fixed strings chosen by a deterministic branch on
the scam verdict and the other computed facts; the only free text on a card
(the ``summary``) already passed :mod:`mailroom.llm.validate` before it
reached here.

Design notes worth stating plainly:

* **Amount suppression on scam letters.** ``select_amount_due`` is always
  run, but its result is discarded (set to ``None``) whenever the scam
  verdict is ``LIKELY_SCAM`` -- never tell a reader "you owe $X" on a letter
  this tool believes is fraudulent, even if the letter itself states a cue
  like "amount due". The full extracted ``AMOUNT`` facts still ride along in
  ``card.facts`` for the archive and for anyone auditing the call.
* **Curating the facts handed to the summarizer.** ``summarize_letter`` (and
  its scripted/template fallback) take "the first AMOUNT fact" in the facts
  sequence at face value -- that contract lives in ``mailroom.llm``, by
  design, so the summarizer never has to decide which of several dollar
  figures on a page is the one that matters. This module is what makes that
  safe: it reorders the amount actually due to the front when there is one,
  and drops AMOUNT facts from the summarizer's view entirely when there is
  not (a suppressed scam figure, or refund bait with no "amount due" cue).
  A model or the template summarizer can then never say "you owe $1,980" on
  the gift-card scam fixture or "refund of $1,483.00" as if it were owed on
  the look-alike fixture -- both letters keep their full, unfiltered facts in
  ``card.facts``, only the summarizer's view is narrowed.
* **The summarizer is told which deadline the card will show.** The computed
  primary ``Deadline`` and the scam verdict are both passed into
  ``summarize_letter``. Without them the summarizer picked the first
  deadline-ish FACT in character order, so a letter that mentions a later
  date first ("your coverage ends October 31", then "return the form within
  30 days") produced a card whose plain-language paragraph named a different
  date from its own deadline box -- with no model involved, on the default
  configuration. The deadlines are also what the validator needs before it
  will accept a sentence stating a date the letter never printed.
* **``as_of`` is always resolved**, from the explicit argument, else from
  ``now``, else from the clock. Every deadline therefore carries a
  ``days_from_now``, and ``build_next_steps`` can tell an expired deadline
  from a future one -- finding mail late is a core scenario here, and telling
  somebody to "reply before September 14" four months later is not help.
  (That countdown is refreshed again by ``Archive.get_card`` whenever an
  archived card is read: it is a fact about today, not about the card.)
* **Block segmentation runs over every page**, not just page 0 (the SPEC
  says "page 0 at minimum"); every fixture in this build is one page, so this
  is untested beyond page 0 here, but it costs nothing and multi-page letters
  are the common case in the wild (a CP2000 with a response form, a two-page
  RFE).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from mailroom.extract import (
    compute_deadlines,
    extract_all,
    primary_deadline,
    select_amount_due,
    uncomputable_windows,
)
from mailroom.llm import classify_blocks, segment_page, summarize_letter
from mailroom.outputs import translate_card_fields
from mailroom.sender import assess_scam, identify_sender
from mailroom.types import (
    ActionCard,
    BlockLabel,
    Deadline,
    Document,
    ExtractedFact,
    FactKind,
    LlmBackend,
    OcrLine,
    OcrPage,
    ScamAssessment,
    ScamVerdict,
    Sender,
    SenderMatch,
    TextBlock,
    TranslationBackend,
    format_long_date,
)

__all__ = ["extract_evidence_checklist", "build_next_steps", "build_action_card"]

_BULLET_PREFIX = "- "
_FALLBACK_CUE_WORDS = ("evidence", "need from you", "send with your")


def _is_bullet(line_text: str) -> str | None:
    """The item text with the bullet marker stripped, or None if not a bullet."""
    if line_text.startswith(_BULLET_PREFIX):
        return line_text[len(_BULLET_PREFIX):]
    return None


def _collect_bullet_group(lines: Sequence[OcrLine]) -> list[str]:
    """Bullet items (SPEC rule): a line starting ``'- '`` opens an item;
    a following non-blank line that does NOT start with ``'- '`` is a
    wrapped continuation, joined onto the previous item with a space.

    Lines before the first bullet (a header inside the same run, in the
    fallback path) are skipped rather than treated as a continuation of
    nothing; a blank line ends the group.
    """
    items: list[str] = []
    for line in lines:
        text = line.text
        if text.strip() == "":
            break
        bullet_text = _is_bullet(text)
        if bullet_text is not None:
            items.append(bullet_text)
        elif items:
            items[-1] = f"{items[-1]} {text.strip()}"
        # else: header/preamble line before any bullet has appeared -- skip.
    return items


def extract_evidence_checklist(page: OcrPage, blocks: Sequence[TextBlock]) -> list[str]:
    """Verbatim checklist items from an EVIDENCE_REQUEST block, or a fallback.

    Primary path: concatenate the bullet groups of every block labelled
    ``EVIDENCE_REQUEST`` on this page, in block order.

    Fallback (only when NO block on the page carries that label): find a line
    matching ``(?i)(evidence|need from you|send with your)`` and collect the
    bullet group starting at the next line -- the header line itself is not
    an item.
    """
    evidence_blocks = [b for b in blocks if b.label is BlockLabel.EVIDENCE_REQUEST]
    if evidence_blocks:
        items: list[str] = []
        for block in evidence_blocks:
            items.extend(_collect_bullet_group(block.lines))
        return items

    for index, line in enumerate(page.lines):
        lowered = line.text.lower()
        if any(cue in lowered for cue in _FALLBACK_CUE_WORDS):
            group = _collect_bullet_group(page.lines[index + 1:])
            if group:
                return group
    return []


def build_next_steps(
    scam: ScamAssessment,
    deadline: Deadline | None,
    amount_due: ExtractedFact | None,
    evidence_checklist: Sequence[str],
    sender: SenderMatch | None,
    *,
    as_of: dt.date | None = None,
    notes: Sequence[str] = (),
) -> list[str]:
    """Fixed strings only, in the normative order from SPEC M6.

    Nothing here is generated -- every string is a literal, chosen by a
    deterministic branch on the verdict and on what else was computed. A
    ``LIKELY_SCAM`` verdict short-circuits everything else: it is the only
    branch that returns before reaching the "keep this letter" line, because
    telling a reader to add a scam's deadline to their calendar or pay it
    "if you agree" would be actively harmful.

    Three shapes for the deadline lines, not two: no deadline at all gets an
    explicit warning (a card that simply omits the section reads as "there is
    no deadline", which is not what "we could not find one" means); a deadline
    already in the past, given an ``as_of``, pivots to calling the sender
    instead of telling somebody to reply before a date that is gone -- finding
    mail late is a core scenario for this product's readers.

    ``notes`` are the deterministic sentences
    :func:`mailroom.extract.uncomputable_windows` produces for a window this
    product recognizes but will not date (``within 30 business days``). They
    are literals from M3, not generated here.
    """
    if scam.verdict is ScamVerdict.LIKELY_SCAM:
        return [
            "Do not pay, call, or share information using this letter.",
            "If you are worried, look up the sender's official phone number "
            "yourself and call to ask about it.",
            "You can report the letter at reportfraud.ftc.gov.",
        ]

    steps: list[str] = []
    expired = (
        deadline is not None and as_of is not None and deadline.due_date < as_of
    )
    if deadline is not None and expired:
        steps.append(
            f"The deadline on this letter ({format_long_date(deadline.due_date)}) "
            "has already passed."
        )
        steps.append(
            "Call the sender today, using a phone number you look up yourself, "
            "and ask what your options are."
        )
    elif deadline is not None:
        steps.append(f"Reply or act before {format_long_date(deadline.due_date)}.")
        steps.append("Add the deadline to your calendar.")
    else:
        steps.append(
            "We did not find a deadline in this letter. Read it yourself and "
            "check for one; a missing deadline here does not mean there is none."
        )
    # Windows M3 recognized but refuses to turn into a date (business days).
    steps.extend(notes)
    if evidence_checklist:
        steps.append("Gather the documents in the checklist below.")
    if amount_due is not None and scam.verdict is ScamVerdict.LIKELY_LEGITIMATE:
        steps.append(
            "If you agree you owe this amount, pay in a way the sender officially accepts."
        )
        steps.append("If you do not agree, contact the sender before the deadline.")
    if scam.verdict is ScamVerdict.UNVERIFIED:
        steps.append(
            "Confirm this letter is real: look up the sender's official phone "
            "number yourself and ask about it."
        )
    steps.append("Keep this letter in a safe place.")
    return steps


def _facts_for_summary(
    facts: Sequence[ExtractedFact], amount_due: ExtractedFact | None
) -> list[ExtractedFact]:
    """Curate the view the summarizer sees (see module docstring).

    When there IS an amount actually due, it is moved to the front so "the
    first AMOUNT fact" (the contract ``mailroom.llm.summarize`` and its
    scripted backend both use) is the right one. When there is not -- no cue
    matched, or the amount was suppressed because the letter is a likely
    scam -- every AMOUNT fact is dropped from this view entirely, so neither
    a model nor the template fallback can echo a bait or suppressed figure as
    if it were owed.
    """
    if amount_due is not None:
        rest = [f for f in facts if f is not amount_due]
        return [amount_due, *rest]
    return [f for f in facts if f.kind is not FactKind.AMOUNT]


def _classify_all_pages(llm: LlmBackend, doc: Document) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    for page in doc.pages:
        raw_blocks = segment_page(page)
        if not raw_blocks:
            continue
        blocks.extend(classify_blocks(llm, page, raw_blocks))
    return blocks


def build_action_card(
    doc: Document,
    *,
    llm: LlmBackend,
    registry: Sequence[Sender],
    translator: TranslationBackend | None = None,
    language: str = "en",
    as_of: dt.date | None = None,
    now: dt.datetime | None = None,
) -> ActionCard:
    """The integration point. See the module docstring for the design notes.

    Order (SPEC M6, normative): extract facts -> compute deadlines -> pick
    primary/secondary -> identify the sender -> assess scam risk -> segment
    and classify blocks -> build the evidence checklist -> pick the amount
    due (suppressed on a scam verdict) -> summarize (validated) -> next
    steps -> optional translation.
    """
    created_at = now or dt.datetime.now()
    effective_as_of = as_of if as_of is not None else created_at.date()

    facts = extract_all(doc)
    deadlines = compute_deadlines(doc, facts, as_of=effective_as_of)
    primary = primary_deadline(deadlines)
    secondary = [d for d in deadlines if d is not primary]

    match = identify_sender(doc, registry)
    scam = assess_scam(doc, facts, match, registry)

    blocks = _classify_all_pages(llm, doc)
    evidence_checklist: list[str] = []
    for page in doc.pages:
        page_blocks = [b for b in blocks if b.page_index == page.page_index]
        evidence_checklist.extend(extract_evidence_checklist(page, page_blocks))

    amount_due: ExtractedFact | None = None
    if doc.pages:
        amount_due = select_amount_due(facts, doc.pages[0])
    if scam.verdict is ScamVerdict.LIKELY_SCAM:
        amount_due = None  # never instruct payment on a likely-scam card

    summary_facts = _facts_for_summary(facts, amount_due)
    summary, used_fallback = summarize_letter(
        llm,
        doc,
        summary_facts,
        match,
        language="en",
        max_sentences=4,
        deadline=primary,
        secondary_deadlines=secondary,
        verdict=scam.verdict,
    )

    next_steps = build_next_steps(
        scam,
        primary,
        amount_due,
        evidence_checklist,
        match,
        as_of=effective_as_of,
        notes=uncomputable_windows(doc, facts),
    )

    card = ActionCard(
        doc_id=doc.doc_id,
        source_path=str(doc.source_path),
        created_at=created_at,
        language="en",
        sender=match,
        summary=summary,
        summary_is_fallback=used_fallback,
        deadline=primary,
        secondary_deadlines=secondary,
        amount_due=amount_due,
        next_steps=next_steps,
        evidence_checklist=evidence_checklist,
        scam=scam,
        facts=facts,
    )

    if translator is not None and language != "en":
        card = translate_card_fields(card, translator, target=language)

    return card
