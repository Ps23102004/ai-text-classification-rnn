r"""M4 block segmentation and classification.

Deterministic segmentation, model-assisted labelling. ``segment_page`` is pure
code: it splits a page into maximal runs of non-blank lines. Only the LABEL
attached to each resulting block may come from a model, and it is drawn from
the closed :class:`~mailroom.types.BlockLabel` set -- the model chooses which
bucket a block goes in, never any text that reaches the reader.

Prompt contract (SPEC M4, normative, matched exactly so
``mailroom.llm.backend.ScriptedBackend``'s built-in heuristic and any future
Ollama prompt stay interchangeable)::

    system = SYSTEM_CLASSIFY
    prompt = 'TASK: classify_blocks\nLABELS: ' + ','.join(BlockLabel values) +
             '\nBLOCKS: ' + json.dumps([{'index': i, 'text': b.text} for ...])
    expected reply: {'labels': [str, ...]}   # same length as BLOCKS

Coercion is unconditional and happens in exactly one place
(:func:`classify_blocks`): an unrecognized label string becomes ``OTHER``; a
reply that is the wrong length, missing the ``labels`` key, or not a list at
all discards the whole reply and labels every block ``OTHER``. A backend that
cannot be reached at all (``LlmUnavailableError`` -- with ``--llm ollama`` and
no daemon running, the normal case on the target machine) takes the same path:
every block is labelled ``OTHER`` and the card is still built. There is no
retry loop in v1 -- a block mislabelled ``OTHER`` still renders (it just will
not show up in a labelled section), so failing safe here costs legibility, not
correctness, which is the right trade for this module.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from mailroom.types import BlockLabel, LlmBackend, LlmUnavailableError, OcrPage, TextBlock

__all__ = ["SYSTEM_CLASSIFY", "segment_page", "classify_blocks"]

SYSTEM_CLASSIFY = (
    "You are labelling blocks of text from an official letter (government "
    "agency, utility, or debt collector). For each block, choose exactly one "
    "label from the given closed list of labels. Never invent a label that is "
    "not in the list. Reply with JSON only: "
    '{"labels": [<label>, ...]} with exactly one label per block, in the same '
    "order the blocks were given."
)


def segment_page(page: OcrPage) -> list[TextBlock]:
    """Split ``page.lines`` into maximal runs of non-blank lines.

    A line is blank when ``line.text.strip() == ''``. Every non-blank line
    belongs to exactly one block; consecutive non-blank lines form one block,
    and a blank line always ends the current run. Labels default to
    :attr:`BlockLabel.OTHER` until (optionally) reassigned by
    :func:`classify_blocks`.
    """
    blocks: list[TextBlock] = []
    run_start: int | None = None
    for index, line in enumerate(page.lines):
        if line.text.strip() == "":
            if run_start is not None:
                blocks.append(_block(page, run_start, index))
                run_start = None
        elif run_start is None:
            run_start = index
    if run_start is not None:
        blocks.append(_block(page, run_start, len(page.lines)))
    return blocks


def _block(page: OcrPage, start: int, end: int) -> TextBlock:
    return TextBlock(
        page_index=page.page_index,
        line_start=start,
        line_end=end,
        lines=list(page.lines[start:end]),
    )


def _blocks_prompt(blocks: Sequence[TextBlock]) -> str:
    payload = [{"index": i, "text": b.text} for i, b in enumerate(blocks)]
    return (
        "TASK: classify_blocks\n"
        "LABELS: " + ",".join(label.value for label in BlockLabel) + "\n"
        "BLOCKS: " + json.dumps(payload)
    )


def classify_blocks(
    backend: LlmBackend, page: OcrPage, blocks: Sequence[TextBlock]
) -> list[TextBlock]:
    """Ask ``backend`` for one label per block; coerce and return NEW blocks.

    Never mutates ``blocks``. A reply is trusted only as far as an enum
    constructor: any label string outside :class:`BlockLabel` becomes
    ``OTHER``, and a malformed reply (wrong length, missing/non-list
    ``labels``) discards itself entirely rather than partially labelling.
    """
    prompt = _blocks_prompt(blocks)
    try:
        reply = backend.complete_json(system=SYSTEM_CLASSIFY, prompt=prompt)
    except LlmUnavailableError:
        # The daemon being down is the ordinary condition on the target
        # machine, not an exception. Labelling only decides which SECTION a
        # block lands in -- every number on the card is deterministic -- so an
        # unreachable backend costs legibility, exactly like a malformed
        # reply, and is handled the same way.
        reply = {}
    labels = _coerce_labels(reply, len(blocks))
    return [
        TextBlock(
            page_index=block.page_index,
            line_start=block.line_start,
            line_end=block.line_end,
            lines=list(block.lines),
            label=label,
        )
        for block, label in zip(blocks, labels)
    ]


def _coerce_labels(reply: Mapping[str, object], expected_len: int) -> list[BlockLabel]:
    raw = reply.get("labels") if isinstance(reply, Mapping) else None
    if not isinstance(raw, list) or len(raw) != expected_len:
        return [BlockLabel.OTHER] * expected_len
    coerced: list[BlockLabel] = []
    for value in raw:
        try:
            coerced.append(BlockLabel(value))
        except ValueError:
            coerced.append(BlockLabel.OTHER)
    return coerced
