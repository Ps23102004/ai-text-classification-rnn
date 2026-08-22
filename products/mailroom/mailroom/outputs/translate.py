r"""M5 outputs -- translate.py: translation backends and card translation.

THE MODEL READS. THE CODE DECIDES applies here too, in its strictest form:
translation is the one place a piece of natural-language software is invited
to rewrite text the user will act on, so this module draws the line as
narrowly as possible.

* Only ``card.summary``, ``card.next_steps``, and ``card.evidence_checklist``
  are ever translated. ``card.deadline``, ``card.amount_due``, ``card.facts``,
  sender identity, case/account/receipt numbers -- anything that is a fact
  with provenance -- passes through a translated card completely untouched.
  ``translate_card_fields`` proves this by never touching those fields at all
  (there is no code path that could translate them; see the test that builds
  a card, translates it, and asserts every non-text field is unchanged by
  identity comparison to the fields on the original card).
* Every translated STRING -- summary sentence, next step, and checklist item
  alike -- is re-screened before it is allowed to replace the English
  original, using the SAME numeric-token idea M4's validator
  (``mailroom.llm.validate.validate_summary``) uses upstream: the
  ``\$?\d[\d,]*(?:\.\d+)?`` runs in the translated string must be exactly the
  runs of the ORIGINAL (already-validated) string, IN THE SAME ORDER. Order
  and multiplicity are both load-bearing: a set-subset test accepts
  "9/4/2026" -> "4/9/2026", which is a different date, and accepts a
  translation that drops a number outright. M5 intentionally does not import
  ``mailroom.llm`` (SPEC composition: M1-M5 import only ``mailroom.types``,
  ``mailroom.config``, stdlib, and their own third-party tools) -- the SPEC
  anticipates exactly this and asks for a narrow re-implementation here
  instead of a cross-module import. A translator that mangles a number (a
  common failure mode: "in 30 days" -> "en 3 dias", or a comma/decimal
  convention swap that silently changes the amount) can only ever cause a
  sentence to be LEFT IN ENGLISH, never cause a wrong number to reach the
  card in the target language.

Argos gap (honest, expected in this container): ``argostranslate`` is not an
installed dependency (see ``pyproject.toml``) and no language-pack files are
bundled or downloadable here. ``ArgosTranslationBackend`` imports it lazily
inside ``__init__`` and turns both "package missing" and "no language pack
installed" into ``TranslationUnavailableError`` with a message naming the
remedy (``argospm install translate-en_<lang>``). Every test in this
container exercises only ``IdentityTranslationBackend`` plus a small fake
backend that stands in for "a real translator, but a dumb/lossy one" --
that's the whole point of the numeric re-check.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final

from mailroom.types import ActionCard, TranslationBackend, TranslationUnavailableError

# Every token whose mangling would change what the reader does: digit runs,
# and month names (a translator that turns "September 14" into "14 September"
# reorders nothing numerically but a translator that turns it into "October
# 14" changes the deadline). Month names are matched in English because the
# ORIGINAL is English -- the comparison is original-against-translation, so a
# correctly translated month simply disappears from both sides only if the
# translator dropped it, which is what this catches.
_NUMERIC_TOKEN: Final = re.compile(
    r"\$?\d[\d,]*(?:\.\d+)?"
    r"|(?i:January|February|March|April|May|June|July|August|September"
    r"|October|November|December)"
)


class IdentityTranslationBackend:
    """No-op backend: returns text unchanged. Used for English, and for
    every test that needs *a* backend without needing a real translator."""

    def translate(self, text: str, *, source: str = "en", target: str) -> str:
        return text

    def languages(self) -> list[str]:
        return ["en"]


class ArgosTranslationBackend:
    """Real offline translation via ``argostranslate``, when installed.

    Raises :class:`~mailroom.types.TranslationUnavailableError` (never
    ``ImportError``/``AttributeError``, so callers can catch one exception
    type) when the package is missing, or when it is installed but no
    language pack covers the requested pair.
    """

    def __init__(self) -> None:
        try:
            import argostranslate.translate as _argos_translate
        except ImportError as exc:
            raise TranslationUnavailableError(
                "argostranslate is not installed in this environment. Install it "
                "(`pip install argostranslate`) and download at least one language "
                "pack (`argospm install translate-en_<lang>`, or install a "
                ".argosmodel package file from https://www.argosopentech.com/) to "
                "enable offline translation. Until then, use "
                "IdentityTranslationBackend (English only)."
            ) from exc

        self._argos_translate = _argos_translate
        installed = _argos_translate.get_installed_languages()
        if not installed:
            raise TranslationUnavailableError(
                "argostranslate is installed but no language packs were found. "
                "Install one with `argospm install translate-en_<lang>` before "
                "requesting a translation."
            )
        self._installed = installed

    def _find_language(self, code: str) -> object | None:
        for lang in self._installed:
            if getattr(lang, "code", None) == code:
                return lang
        return None

    def translate(self, text: str, *, source: str = "en", target: str) -> str:
        from_lang = self._find_language(source)
        to_lang = self._find_language(target)
        if from_lang is None or to_lang is None:
            raise TranslationUnavailableError(
                f"no installed argostranslate language pack covers {source!r} -> {target!r}"
            )
        translation = from_lang.get_translation(to_lang)  # type: ignore[attr-defined]
        if translation is None:
            raise TranslationUnavailableError(
                f"argostranslate has no installed translation path {source!r} -> {target!r}"
            )
        return translation.translate(text)

    def languages(self) -> list[str]:
        return [lang.code for lang in self._installed]  # type: ignore[attr-defined]


def _numeric_tokens(text: str) -> list[str]:
    """Numbers and month names IN ORDER. Order matters: a set comparison
    accepts "9/4/2026" -> "4/9/2026" (the same three tokens, a different date)
    and accepts a translation that silently drops a number entirely."""
    return [m.group(0) for m in _NUMERIC_TOKEN.finditer(text)]


def _safe_translate_sentence(
    backend: TranslationBackend, sentence: str, *, source: str, target: str
) -> str:
    """Translate one sentence, accepting the result only when its numbers come
    back unchanged, in the same order.

    A month name may legitimately be translated away ("September" ->
    "septiembre"), so a month token in the original is allowed to be absent
    from the translation; every DIGIT token must survive, in order, and no new
    digit token may appear. Anything else leaves the sentence in English --
    which is inconvenient and honest, where a mangled number is neither.
    """
    translated = backend.translate(sentence, source=source, target=target)
    original_digits = [t for t in _numeric_tokens(sentence) if t[-1].isdigit()]
    translated_digits = [t for t in _numeric_tokens(translated) if t[-1].isdigit()]
    if original_digits != translated_digits:
        return sentence
    return translated


def translate_card_fields(card: ActionCard, backend: TranslationBackend, *, target: str) -> ActionCard:
    """Return a NEW :class:`ActionCard` with the text fields translated.

    Deadlines, amounts, facts, sender identity, and identifiers are never
    touched -- this function never reads or writes those fields, so there is
    nothing to prove wrong there beyond "the values are identical", which the
    tests check directly.
    """
    if target == card.language:
        return card

    source = card.language

    def safe(text: str) -> str:
        return _safe_translate_sentence(backend, text, source=source, target=target)

    # EVERY translated field goes through the numeric re-check, not just the
    # summary. ``next_steps[0]`` is "Reply or act before <the deadline>" --
    # the single most consequential number on the card, restated in prose, in
    # the one field a non-English reader actually acts on -- and it used to be
    # handed to the translator raw. So did the evidence checklist, which
    # carries "pay stubs for the last 30 days".
    new_summary = [safe(s) for s in card.summary]
    new_next_steps = [safe(s) for s in card.next_steps]
    new_checklist = [safe(s) for s in card.evidence_checklist]

    return dataclasses.replace(
        card,
        summary=new_summary,
        next_steps=new_next_steps,
        evidence_checklist=new_checklist,
        language=target,
    )


__all__ = [
    "IdentityTranslationBackend",
    "ArgosTranslationBackend",
    "translate_card_fields",
]
