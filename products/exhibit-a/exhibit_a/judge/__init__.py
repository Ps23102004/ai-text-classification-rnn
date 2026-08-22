"""M4 -- relevance judging: the only step where a model decides anything.

The model reads a candidate message together with its thread window and the
user's description of the issue, and returns a number and a sentence. That
is the whole of its authority in this product. It does not write evidence,
it does not correct evidence, and its rationale is barred from exhibits by
:mod:`exhibit_a.provenance`, which rebuilds every quoted character from the
event store.

Two failure modes this package refuses to have:

* A backend error is never a score of zero. It becomes a
  :class:`~exhibit_a.types.JudgeFailure`, which means "a human must look at
  this one", not "this message is irrelevant".
* A judgment never leaves this machine. :class:`OllamaBackend` refuses at
  construction time to be pointed anywhere but a loopback address, and no
  other backend here opens a socket at all.
"""
from exhibit_a.judge.backends import (
    ATTACHMENT_LINE_PREFIX,
    BODY_INDENT,
    DEFAULT_KEY_PREFIXES,
    EMPTY_BODY_PLACEHOLDER,
    EVENT_ID_PREFIX,
    FOCUS_BEGIN,
    FOCUS_END,
    INCIDENT_ID_PREFIX,
    SECTION_CASE,
    SECTION_ISSUE,
    SECTION_RETRY,
    SECTION_TASK,
    SECTION_TRANSCRIPT,
    BackendCapabilityError,
    BackendError,
    DeterministicKeywordBackend,
    NoisyOracle,
    OllamaBackend,
    ParsedPrompt,
    PrivacyError,
    PromptMessage,
    ScoreBands,
    ScriptedBackend,
    ScriptedCall,
    extract_keywords,
    extract_prompt_key,
    parse_judge_prompt,
    require_loopback,
    tokenize,
    validate_json_object,
)
from exhibit_a.judge.judge import (
    JUDGE_SYSTEM_PROMPT,
    JUDGMENT_SCHEMA,
    LABEL_SCHEMA,
    LABEL_SYSTEM_PROMPT,
    MAX_LABEL_CHARS,
    JudgeShapeError,
    build_label_prompt,
    build_prompt,
    judge_candidates,
    judge_with_expansion,
    promote_neighbours,
    selected_event_ids,
)

__all__ = [
    # backends
    "BackendCapabilityError",
    "BackendError",
    "DeterministicKeywordBackend",
    "NoisyOracle",
    "OllamaBackend",
    "ParsedPrompt",
    "PrivacyError",
    "PromptMessage",
    "ScoreBands",
    "ScriptedBackend",
    "ScriptedCall",
    "extract_keywords",
    "extract_prompt_key",
    "parse_judge_prompt",
    "require_loopback",
    "tokenize",
    "validate_json_object",
    # prompt format constants
    "ATTACHMENT_LINE_PREFIX",
    "BODY_INDENT",
    "DEFAULT_KEY_PREFIXES",
    "EMPTY_BODY_PLACEHOLDER",
    "EVENT_ID_PREFIX",
    "FOCUS_BEGIN",
    "FOCUS_END",
    "INCIDENT_ID_PREFIX",
    "SECTION_CASE",
    "SECTION_ISSUE",
    "SECTION_RETRY",
    "SECTION_TASK",
    "SECTION_TRANSCRIPT",
    # judging
    "JUDGE_SYSTEM_PROMPT",
    "JUDGMENT_SCHEMA",
    "LABEL_SCHEMA",
    "LABEL_SYSTEM_PROMPT",
    "MAX_LABEL_CHARS",
    "JudgeShapeError",
    "build_label_prompt",
    "build_prompt",
    "judge_candidates",
    "judge_with_expansion",
    "promote_neighbours",
    "selected_event_ids",
]
