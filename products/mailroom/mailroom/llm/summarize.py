r"""M4 letter summarization: the model writes, the validator gates.

THE MODEL READS. THE CODE DECIDES. :func:`summarize_letter` is the one place a
model is allowed to write prose a reader sees. Its output NEVER reaches the
caller unvalidated: every sentence is screened by
:func:`mailroom.llm.validate.validate_summary` (numbers, dates, SSN shapes),
by :func:`mailroom.llm.validate.unsanctioned_proper_nouns` (invented names),
and by :func:`mailroom.llm.validate.deadline_contradictions` (a date attached
to an instruction that is not the card's own deadline) before it can be
returned as the "real" summary. A bad reply gets exactly one retry with the
violations appended to the prompt; a second failure -- or the backend being
unreachable at all -- falls back to :func:`template_summary`, which is built
entirely out of fact renderings and the code-computed deadline and therefore
always passes every screen.

The deadline the summary states is the deadline the card shows
--------------------------------------------------------------
Both this module and the scripted backend used to pick the deadline they
narrated by taking the first deadline-ish FACT in character order. On a letter
that mentions a later date before the operative one -- "your coverage ends
October 31" in paragraph one, "return the form within 30 days" in paragraph
four -- that produced a card whose plain-language paragraph named a different
date from its own deadline box. So the computed
:class:`~mailroom.types.Deadline` is now an INPUT here: it is stated on its own
``DEADLINE:`` line of the prompt, it is what :func:`template_summary` renders,
and any other date a model attaches to an instruction is a validation
violation. The summary and the deadline box cannot disagree.

Prompt contract (extends SPEC M4; the two added header lines are read by
``mailroom.llm.backend.ScriptedBackend`` and stated to a real model)::

    system = SYSTEM_SUMMARIZE.format(max_sentences=max_sentences)
    prompt = 'TASK: summarize\nLANGUAGE: {language}\nSENDER: {display_name or
              Unknown}\nVERDICT: {LIKELY_LEGITIMATE|UNVERIFIED|LIKELY_SCAM|
              UNKNOWN}\nDEADLINE: {long date or empty}\nFACTS: {json.dumps(
              [fact summary dicts])}\nLETTER:\n{doc.text}'
    fact summary dict: {'kind': ..., 'raw_text': ..., 'normalized': str(...)}
    expected reply: {'sentences': [str, ...]}

SSN facts are dropped from the FACTS block before the prompt is built. The
model has no legitimate use for the digits, and on the ``--llm ollama`` path
the prompt leaves this process.

Deviation from the SPEC text, documented because it is a real product
decision and not a typo: the SPEC's one-paragraph summary of the pipeline
names only ``validate_summary``. The already-written
``mailroom.llm.validate`` module's own docstring is explicit that
``summarize_letter`` "applies both" screens to model text, and gives the
"Wells Fargo" example precisely for this function. This module follows
``validate.py`` -- the more detailed and more conservative of the two -- and
folds :func:`~mailroom.llm.validate.unsanctioned_proper_nouns` into the same
retry-then-fallback pipeline as :func:`~mailroom.llm.validate.validate_summary`.
A model sentence must pass all three screens to be shipped.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from mailroom.types import (
    Deadline,
    Document,
    ExtractedFact,
    FactKind,
    LlmBackend,
    LlmUnavailableError,
    ScamVerdict,
    SenderMatch,
    format_amount,
    format_long_date,
)

from .validate import (
    SummaryValidation,
    deadline_contradictions,
    unsanctioned_proper_nouns,
    validate_summary,
)

__all__ = ["SYSTEM_SUMMARIZE", "summarize_letter", "template_summary"]

SYSTEM_SUMMARIZE = (
    "You explain official mail (government notices, utility bills, debt "
    "collection letters) to someone reading at a 5th-grade level. Write at "
    "most {max_sentences} short, plain sentences. Use ONLY numbers, dates, "
    "and names that appear in FACTS or in the LETTER text below -- never "
    "invent a number, date, amount, or organization name, and never write a "
    "number out in words that is not in the letter. If a DEADLINE line is "
    "given, that date -- and no other date -- is the date to tell the reader "
    "to act by. If VERDICT is LIKELY_SCAM, say the letter claims to be from "
    "the sender and that it looks like a scam; never state as fact that a "
    "scam letter is from the sender it names. Never write out a Social "
    'Security number. Reply with JSON only: {{"sentences": [str, ...]}}.'
)


def _fact_summary(fact: ExtractedFact) -> dict[str, str]:
    return {
        "kind": fact.kind.value,
        "raw_text": fact.raw_text,
        "normalized": str(fact.normalized),
    }


def _prompt_facts(facts: Sequence[ExtractedFact]) -> list[ExtractedFact]:
    """Facts a model may see. SSN facts are withheld: ``raw_text`` is the
    verbatim number, and the model has no use for it."""
    return [f for f in facts if f.kind is not FactKind.SSN]


def _verdict_word(verdict: ScamVerdict | None) -> str:
    return verdict.value if verdict is not None else "UNKNOWN"


def _build_prompt(
    doc: Document,
    facts: Sequence[ExtractedFact],
    sender_name: str,
    language: str,
    verdict: ScamVerdict | None,
    deadline: Deadline | None,
) -> str:
    fact_dicts = [_fact_summary(f) for f in _prompt_facts(facts)]
    # A scam card gets no DEADLINE line: the model must not be told to tell
    # the reader to act by a date a scammer invented.
    if deadline is None or verdict is ScamVerdict.LIKELY_SCAM:
        due = ""
    else:
        due = format_long_date(deadline.due_date)
    return (
        f"TASK: summarize\n"
        f"LANGUAGE: {language}\n"
        f"SENDER: {sender_name}\n"
        f"VERDICT: {_verdict_word(verdict)}\n"
        f"DEADLINE: {due}\n"
        f"FACTS: {json.dumps(fact_dicts)}\n"
        f"LETTER:\n{doc.text}"
    )


def _coerce_sentences(reply: Mapping[str, object]) -> list[str]:
    raw = reply.get("sentences") if isinstance(reply, Mapping) else None
    if not isinstance(raw, list):
        return []
    return [s for s in raw if isinstance(s, str)]


def _validate_all(
    sentences: Sequence[str],
    doc: Document,
    facts: Sequence[ExtractedFact],
    sender: SenderMatch | None,
    deadlines: Sequence[Deadline],
    primary: Deadline | None,
) -> SummaryValidation:
    """All three M4 screens combined: fact grounding, invented names, and a
    deadline that matches the one the card will print."""
    base = validate_summary(sentences, doc, facts, deadlines=deadlines)
    allowed = [sender.sender.display_name] if sender is not None else []
    name_violations = unsanctioned_proper_nouns(sentences, doc, facts, allowed=allowed)
    date_violations = deadline_contradictions(
        sentences, primary.due_date if primary is not None else None
    )
    violations = [*base.violations, *name_violations, *date_violations]
    return SummaryValidation(ok=not violations, violations=violations)


def summarize_letter(
    backend: LlmBackend,
    doc: Document,
    facts: Sequence[ExtractedFact],
    sender: SenderMatch | None,
    *,
    language: str = "en",
    max_sentences: int = 4,
    deadline: Deadline | None = None,
    secondary_deadlines: Sequence[Deadline] = (),
    verdict: ScamVerdict | None = None,
) -> tuple[list[str], bool]:
    """Get a validated, at-most-``max_sentences``-sentence summary.

    ``deadline`` is the primary deadline the card will show; it is what the
    summary is required to name, and what :func:`template_summary` renders.
    ``secondary_deadlines`` are the other computed deadlines -- they are
    sanctioned (a sentence may mention one) but never narrated as "the" date.

    Returns ``(sentences, used_fallback)``. ``used_fallback`` is True exactly
    when the model's output (after one retry) did not pass validation, or the
    backend could not be reached at all -- in both cases the deterministic
    :func:`template_summary` is returned instead, which always validates.
    """
    sender_name = sender.sender.display_name if sender is not None else "Unknown"
    system = SYSTEM_SUMMARIZE.format(max_sentences=max_sentences)
    prompt = _build_prompt(doc, facts, sender_name, language, verdict, deadline)
    deadlines = [d for d in (deadline, *secondary_deadlines) if d is not None]

    def fallback() -> tuple[list[str], bool]:
        return template_summary(doc, facts, sender, deadline, verdict=verdict), True

    try:
        reply = backend.complete_json(system=system, prompt=prompt)
    except LlmUnavailableError:
        return fallback()

    sentences = _coerce_sentences(reply)[:max_sentences]
    validation = _validate_all(sentences, doc, facts, sender, deadlines, deadline)
    if validation.ok:
        return sentences, False

    retry_prompt = prompt + "\nVIOLATIONS: " + "; ".join(validation.violations)
    try:
        reply = backend.complete_json(system=system, prompt=retry_prompt)
    except LlmUnavailableError:
        return fallback()

    sentences = _coerce_sentences(reply)[:max_sentences]
    validation = _validate_all(sentences, doc, facts, sender, deadlines, deadline)
    if validation.ok:
        return sentences, False

    return fallback()


def _opening_sentence(sender: SenderMatch | None, verdict: ScamVerdict | None) -> str:
    """Who the letter is from -- stated as strongly as the evidence allows.

    A LIKELY_SCAM card must never open "This letter is from the Internal
    Revenue Service": a scam verdict means the letterhead is exactly what was
    forged, and this sentence is the one an ESL or elderly reader relies on
    most.
    """
    if sender is None:
        return "Mailroom could not verify who sent this letter."
    name = sender.sender.display_name
    if verdict is ScamVerdict.LIKELY_SCAM:
        return f"This letter claims to be from {name}, but we think it is a scam."
    if verdict is ScamVerdict.UNVERIFIED:
        return f"This letter claims to be from {name}, but we could not confirm that."
    return f"This letter is from {name}."


def template_summary(
    doc: Document,
    facts: Sequence[ExtractedFact],
    sender: SenderMatch | None,
    deadline: Deadline | None = None,
    *,
    verdict: ScamVerdict | None = None,
) -> list[str]:
    """Deterministic English fallback. Always passes every M4 screen.

    Built entirely out of verbatim ``raw_text``/``str(normalized)`` fact
    renderings and the code-computed ``deadline``, so nothing it writes can
    fail grounding. Sentences whose supporting value is absent are skipped
    (never padded with a guess).

    ``facts`` drives sentence 2 (the amount) by position: "the first AMOUNT
    fact" in ``facts``. The caller
    (``mailroom.card.assemble.build_action_card``) is responsible for the
    order and membership of ``facts`` here -- in particular, putting the
    letter's actual owed amount first when there is one, and leaving AMOUNT
    facts out entirely when there is none (a suppressed scam amount, or bait
    figures with no "amount due" cue), so this function never has to guess
    which of several dollar figures on the page is the one that matters.

    Sentence 3 is the DEADLINE the card shows, not "the first deadline-ish
    fact in the text" -- see the module docstring.
    """
    sentences: list[str] = [_opening_sentence(sender, verdict)]

    amount_fact = next((f for f in facts if f.kind is FactKind.AMOUNT), None)
    notice_code_fact = next((f for f in facts if f.kind is FactKind.NOTICE_CODE), None)
    if amount_fact is not None:
        sentences.append(f"It says you owe {format_amount(amount_fact.as_amount())}.")
    elif notice_code_fact is not None:
        sentences.append(f"The notice code on this letter is {notice_code_fact.raw_text}.")
    else:
        sentences.append("It is about your account or case.")

    if verdict is ScamVerdict.LIKELY_SCAM:
        # Never narrate a scam letter's deadline as something to act on: the
        # card's own next steps say "do not pay, call, or share information
        # using this letter", and the short window is the pressure tactic. The
        # deadline box still shows the date, labelled as the letter's demand.
        pass
    elif deadline is not None:
        sentences.append(f"Act by {format_long_date(deadline.due_date)}.")
    else:
        relative = next(
            (f for f in facts if f.kind is FactKind.RELATIVE_DEADLINE), None
        )
        if relative is not None:
            sentences.append(f"You have {relative.as_int()} days from the notice date.")

    sentences.append("Read the card below for exact steps.")
    return sentences
