r"""The end-to-end Mailroom pipeline: one letter file in, one ActionCard out.

This module is the single high-level entry point that wires every adapter
seam together::

    letter file --(M1 ingest + OcrBackend)--> Document (OcrPages)
        --(M4 segment/classify: labels only)--> TextBlocks
        --(M3 extract: pure code)------------> ExtractedFacts + Deadlines
        --(M2 registry lookup: pure code)----> SenderMatch
        --(M2 rules engine: pure code)-------> ScamAssessment
        --(M4 summarize -> VALIDATOR)--------> plain-language sentences
        --(M6 assemble)----------------------> ActionCard

THE MODEL READS. THE CODE DECIDES. The pipeline itself decides nothing; it
resolves which concrete backends to use and hands them to
:func:`mailroom.card.assemble.build_action_card`, which owns the order and
the suppression rules. Choosing backends is exactly the job this module has:

* :meth:`Backends.offline` -- the deterministic stack (scripted LLM, identity
  translation, and fixture OCR only when a ``fixture_dir`` is passed). No
  network, no model weights, no tesseract. Every test uses this.
* :meth:`Backends.real` -- the real stack (tesseract OCR, a local Ollama
  daemon). Constructing it on a machine without those installed raises
  :class:`~mailroom.types.OcrUnavailableError` at construction time (for
  tesseract) or :class:`~mailroom.types.LlmUnavailableError` at first call
  (for Ollama) -- loudly, never silently degrading to invented output. With a
  non-English ``language`` it builds an ``ArgosTranslationBackend`` when one
  can be built, falling back to the identity backend (English cards) when the
  package or its language packs are missing.

Determinism: ``process_document`` takes explicit ``as_of``/``now`` so no
library code path a test exercises reaches for the wall clock.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from mailroom.card import build_action_card
from mailroom.ingest import (
    FixtureOcrBackend,
    TesseractOcrBackend,
    UnavailableOcrBackend,
    load_document,
)
from mailroom.llm import OllamaBackend, ScriptedBackend
from mailroom.outputs import ArgosTranslationBackend, IdentityTranslationBackend
from mailroom.sender import load_registry
from mailroom.types import (
    ActionCard,
    Document,
    LlmBackend,
    OcrBackend,
    Sender,
    TranslationBackend,
    TranslationUnavailableError,
)

__all__ = ["Backends", "process_document"]


@dataclass(slots=True)
class Backends:
    """Every adapter seam the pipeline needs, resolved to concrete objects.

    Build one with :meth:`offline` (deterministic; works everywhere) or
    :meth:`real` (tesseract + Ollama; requires both installed), or construct
    it directly to mix and match -- e.g. real OCR with the scripted LLM.
    """

    ocr: OcrBackend
    llm: LlmBackend
    registry: Sequence[Sender] = field(default_factory=list)
    translator: TranslationBackend | None = None
    language: str = "en"

    @classmethod
    def offline(
        cls,
        *,
        registry_path: Path | None = None,
        language: str = "en",
        fixture_dir: Path | None = None,
    ) -> "Backends":
        """The deterministic stack: no network, no weights, no tesseract.

        This is the configuration the whole test suite runs on. The scripted
        LLM only ever repeats strings that the extractors already produced, so
        its output passes the validator by construction -- and the validator
        still runs on it.

        OCR: with a ``fixture_dir`` this uses :class:`FixtureOcrBackend`, which
        is test scaffolding -- it answers an image by reading a ``.txt`` of the
        same stem. WITHOUT one there is no OCR at all in this stack, and an
        image raises ``OcrUnavailableError`` naming tesseract. It must not
        quietly default to the repository's own test corpus: that made a photo
        named ``ssa_overpayment.jpg`` come back as the bundled SSA letter,
        fabricating a sender, a deadline and an amount on a card that named
        the user's file.
        """
        ocr: OcrBackend
        if fixture_dir is not None:
            ocr = FixtureOcrBackend(Path(fixture_dir))
        else:
            ocr = UnavailableOcrBackend(
                "the offline backend stack has no OCR engine; pass "
                "Backends.offline(fixture_dir=...) for fixture text, or use "
                "Backends.real() with tesseract installed"
            )
        return cls(
            ocr=ocr,
            llm=ScriptedBackend(),
            registry=load_registry(registry_path),
            translator=IdentityTranslationBackend(),
            language=language,
        )

    @classmethod
    def real(
        cls,
        *,
        registry_path: Path | None = None,
        language: str = "en",
        ollama_host: str | None = None,
        ollama_model: str | None = None,
    ) -> "Backends":
        """The real stack: pytesseract OCR and a local Ollama daemon.

        Raises :class:`~mailroom.types.OcrUnavailableError` immediately when
        no tesseract binary is installed (as in this build container). The
        Ollama backend raises :class:`~mailroom.types.LlmUnavailableError` at
        first use when no daemon answers; the summarizer then falls back to
        the deterministic template summary rather than failing the letter.
        """
        kwargs: dict[str, str] = {}
        if ollama_host is not None:
            kwargs["host"] = ollama_host
        if ollama_model is not None:
            kwargs["model"] = ollama_model
        translator: TranslationBackend
        if language == "en":
            translator = IdentityTranslationBackend()
        else:
            # Previously hardcoded to the identity backend, so a user who
            # installed argostranslate and a language pack still could not get
            # a translated card through this API.
            try:
                translator = ArgosTranslationBackend()
            except TranslationUnavailableError:
                translator = IdentityTranslationBackend()
        return cls(
            ocr=TesseractOcrBackend(),
            llm=OllamaBackend(**kwargs),
            registry=load_registry(registry_path),
            translator=translator,
            language=language,
        )


def process_document(
    path: Path | str,
    backends: Backends,
    *,
    as_of: dt.date | None = None,
    now: dt.datetime | None = None,
) -> ActionCard:
    """Run one letter file through the whole pipeline and return its card.

    ``path`` may be a ``.txt`` letter (read directly), a born-digital PDF
    (text extracted with pdfplumber), or an image/scanned PDF (handed to
    ``backends.ocr``). ``as_of`` anchors the "days from now" arithmetic and
    ``now`` the card's ``created_at``; tests always pass both explicitly.
    """
    doc: Document = load_document(Path(path), backends.ocr)
    return build_action_card(
        doc,
        llm=backends.llm,
        registry=backends.registry,
        translator=backends.translator,
        language=backends.language,
        as_of=as_of,
        now=now,
    )
