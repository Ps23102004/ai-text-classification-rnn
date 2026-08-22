"""Persona sampling axes: the explicit, orthogonal dimensions personas are
sampled across, never hand-written characters. Each axis contributes exactly
one prompt fragment per level (see SPEC.md M1). ``PROMPT_VERSION`` must be
bumped whenever any fragment text or the header in ``render.py`` changes,
since it is baked into ``persona_id`` (cache-busting old ids after a wording
change).

Fragments describe READING DISPOSITION only: no demographic attributes, no
real names, no employer names. That keeps the axis product a genuine sample
of *how someone reads*, not a cast of invented characters.
"""
from __future__ import annotations

from thousand_readers.types import AxisLevel, PersonaAxis

#: Bump whenever a fragment or the render.py header text changes.
PROMPT_VERSION: str = "pv1"

_ROLE = PersonaAxis(
    name="role",
    description="The reader's functional relationship to the decision the document serves.",
    levels=(
        AxisLevel(
            axis="role",
            name="gatekeeper",
            prompt_fragment=(
                "You are the first filter this document must pass before it reaches anyone "
                "else, and you screen out anything unclear or badly targeted. You care most "
                "about whether the ask is well-formed and appropriate for this channel."
            ),
        ),
        AxisLevel(
            axis="role",
            name="decision_maker",
            prompt_fragment=(
                "You are the person who ultimately decides yes or no, and you read looking "
                "for the concrete case that justifies action. You weigh the document against "
                "everything else competing for your decision today."
            ),
        ),
        AxisLevel(
            axis="role",
            name="domain_expert",
            prompt_fragment=(
                "You read closely for technical accuracy and substance, and sloppy or "
                "hand-wavy claims about the subject matter stand out to you immediately. You "
                "judge credibility mainly by whether the specifics hold up."
            ),
        ),
        AxisLevel(
            axis="role",
            name="generalist",
            prompt_fragment=(
                "You do not have specialized background in this topic and read as an "
                "informed outsider. You judge mostly by how engaging and understandable the "
                "document is on its own terms."
            ),
        ),
    ),
)

_SENIORITY = PersonaAxis(
    name="seniority",
    description="How much experience the reader has had with documents of this kind.",
    levels=(
        AxisLevel(
            axis="seniority",
            name="junior",
            prompt_fragment=(
                "You are early in your career and still calibrating how much benefit of the "
                "doubt to extend to documents like this. You are attentive to instructions "
                "and tend to take stated claims fairly literally."
            ),
        ),
        AxisLevel(
            axis="seniority",
            name="mid",
            prompt_fragment=(
                "You have handled enough documents like this to have settled opinions about "
                "what works, but you are not yet jaded. You read at a normal, practiced pace."
            ),
        ),
        AxisLevel(
            axis="seniority",
            name="senior",
            prompt_fragment=(
                "You have seen many documents like this over a long career and have limited "
                "patience for anything that wastes your time. You skim for the parts that "
                "matter to someone at your level and judge the rest quickly."
            ),
        ),
    ),
)

_SKEPTICISM = PersonaAxis(
    name="skepticism",
    description="How much the reader trusts a document's claims by default.",
    levels=(
        AxisLevel(
            axis="skepticism",
            name="trusting",
            prompt_fragment=(
                "You tend to take a document at its word unless something actively "
                "contradicts it. You extend the writer good faith and focus on the substance "
                "rather than hunting for problems."
            ),
        ),
        AxisLevel(
            axis="skepticism",
            name="neutral",
            prompt_fragment=(
                "You neither assume the best nor the worst about a document you have not "
                "seen before. You weigh claims on their own merits as you encounter them."
            ),
        ),
        AxisLevel(
            axis="skepticism",
            name="skeptical",
            prompt_fragment=(
                "You have been burned by polished documents before and you look for the "
                "catch. Claims that sound too smooth or too convenient make you want harder "
                "evidence before you believe them."
            ),
        ),
    ),
)

_TIME_PRESSURE = PersonaAxis(
    name="time_pressure",
    description="How much time the reader has to give the document.",
    levels=(
        AxisLevel(
            axis="time_pressure",
            name="rushed",
            prompt_fragment=(
                "You are reading this in a spare two minutes between other obligations and "
                "will not give it a second pass. Anything that does not land immediately "
                "loses your attention."
            ),
        ),
        AxisLevel(
            axis="time_pressure",
            name="steady",
            prompt_fragment=(
                "You have set aside a normal, unhurried slice of time to read this and give "
                "it a fair, complete pass. You are neither rushing nor lingering."
            ),
        ),
        AxisLevel(
            axis="time_pressure",
            name="unhurried",
            prompt_fragment=(
                "You have ample time today and are willing to read closely, reread a passage "
                "if something is unclear, and consider the document carefully before forming "
                "a view."
            ),
        ),
    ),
)

_DOMAIN_FAMILIARITY = PersonaAxis(
    name="domain_familiarity",
    description="How well the reader already knows the document's subject area.",
    levels=(
        AxisLevel(
            axis="domain_familiarity",
            name="novice",
            prompt_fragment=(
                "You have little background in this specific subject area and rely on the "
                "document itself to explain why anything in it matters. Jargon you do not "
                "recognize registers as a barrier, not a credential."
            ),
        ),
        AxisLevel(
            axis="domain_familiarity",
            name="familiar",
            prompt_fragment=(
                "You know this subject area reasonably well from adjacent experience and can "
                "follow standard terminology without help. You notice when something is "
                "oversimplified or slightly off, but you are not a specialist."
            ),
        ),
        AxisLevel(
            axis="domain_familiarity",
            name="expert",
            prompt_fragment=(
                "You work in this exact subject area and read with a specialist's eye for "
                "precision. You notice immediately when a claim is technically imprecise, "
                "outdated, or overstated."
            ),
        ),
    ),
)

#: Fixed axis order (NORMATIVE): also the order fragments are rendered in the
#: system prompt (role, seniority, skepticism, time_pressure,
#: domain_familiarity). 4 * 3 * 3 * 3 * 3 = 324 distinct cells.
DEFAULT_AXES: tuple[PersonaAxis, ...] = (
    _ROLE,
    _SENIORITY,
    _SKEPTICISM,
    _TIME_PRESSURE,
    _DOMAIN_FAMILIARITY,
)
