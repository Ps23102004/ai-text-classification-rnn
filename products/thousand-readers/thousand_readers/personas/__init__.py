"""M1: persona axis definitions, stratified sampling across the axis product, and system-prompt rendering. See SPEC.md section M1."""
from __future__ import annotations

from .axes import DEFAULT_AXES, PROMPT_VERSION
from .render import persona_id, persona_seed, render_system_prompt
from .sampling import axis_marginals, sample_personas

__all__ = [
    "DEFAULT_AXES",
    "PROMPT_VERSION",
    "render_system_prompt",
    "persona_id",
    "persona_seed",
    "sample_personas",
    "axis_marginals",
]
