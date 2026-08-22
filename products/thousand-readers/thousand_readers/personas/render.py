"""System prompt rendering, persona ids and persona seeds.

The rendered prompt is the persona preamble a backend sends as the FIRST
message of every read by that persona, byte-identical across variants -- it
is the cacheable prompt prefix a real Ollama server can reuse across a
persona's whole run. That is only true if rendering is a pure function of
the assignment (never of position, panel size, or run-specific state), so
every function here depends on nothing but ``PROMPT_VERSION`` and the
assignment mapping.
"""
from __future__ import annotations

import hashlib
from typing import Mapping, Sequence

from thousand_readers.types import PersonaAxis, stable_seed

from .axes import DEFAULT_AXES, PROMPT_VERSION

#: Fixed header (NORMATIVE position: always first, always identical). States
#: the persona is ONE specific reader judging only what is on the page, and
#: that it must answer in strict JSON -- both are load-bearing for the
#: backends: Ollama's structured-output contract depends on the model being
#: told to answer only in JSON, and the ablation design depends on the
#: persona never inventing context beyond the page.
_HEADER: str = (
    "You are one specific reader evaluating a single document. You are not a "
    "committee and you do not represent anyone but yourself. Judge only what is "
    "written on the page in front of you -- do not assume context, intentions, or "
    "facts that are not stated there. Respond only with strict JSON matching the "
    "requested schema; do not include any text outside the JSON object."
)


def render_system_prompt(
    assignment: Mapping[str, str], axes: Sequence[PersonaAxis] = DEFAULT_AXES
) -> str:
    """Render the persona preamble: fixed header, then each axis's assigned
    fragment in fixed axis order. Pure function of ``assignment`` (Mapping
    iteration order never matters -- fragments are looked up by axis name in
    the order ``axes`` lists them), so equal assignments render byte-identical
    prompts regardless of panel position or dict insertion order.
    """
    parts = [_HEADER]
    for axis in axes:
        level_name = assignment[axis.name]
        parts.append(axis.level(level_name).prompt_fragment)
    return "\n\n".join(parts)


def _canonical_assignment(assignment: Mapping[str, str]) -> str:
    """Deterministic, order-independent serialization of an assignment: axis
    names sorted, "axis=value" pairs joined with a control character that
    cannot appear in axis/level names."""
    return "\x1f".join(f"{axis}={value}" for axis, value in sorted(assignment.items()))


def persona_id(position: int, assignment: Mapping[str, str]) -> str:
    """``f"p{position:02d}-{sha8}"`` where ``sha8`` is the first 8 hex chars of
    sha256(PROMPT_VERSION + sorted assignment). Position makes ids unique and
    stable-ordered within one panel; the content hash makes two personas with
    the same assignment (even across different panels or a fragment-text
    revision under a new PROMPT_VERSION) resolve to a recognizably related id
    without colliding across prompt versions."""
    digest = hashlib.sha256(
        f"{PROMPT_VERSION}\x1f{_canonical_assignment(assignment)}".encode("utf-8")
    ).hexdigest()
    return f"p{position:02d}-{digest[:8]}"


def persona_seed(panel_seed: int, assignment: Mapping[str, str]) -> int:
    """``stable_seed("persona", panel_seed, *flattened sorted assignment)``.
    Deliberately POSITION-INDEPENDENT: the same assignment gets the same seed
    under a given panel_seed no matter where it lands in the panel, which is
    what lets a cache (or a differently-sized panel containing the same
    assignment) reuse a persona's reads."""
    flattened: list[str] = []
    for axis, value in sorted(assignment.items()):
        flattened.append(axis)
        flattened.append(value)
    return stable_seed("persona", panel_seed, *flattened)
