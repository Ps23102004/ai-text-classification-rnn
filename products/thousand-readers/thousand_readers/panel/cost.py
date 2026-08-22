"""M4: an honest cost estimate, computed by arithmetic before any backend call.

THE COMPUTE-REALISM PROMISE
============================
The shipped default grid (32 personas x (6 + 25 x 2) reads) is already sized to
be affordable -- ~1,800 short reads, not the naive 100,000-read grid a 2k-token
document times 400 personas times 3 repeats would demand. But "affordable"
still means real minutes of wall clock and real tokens, and a user who is
about to trigger that should see the number BEFORE it happens, not discover it
by watching a progress bar. ``estimate_cost`` makes zero backend calls and
zero network requests: every number it returns is arithmetic the user can
re-derive from ``CostEstimate.assumptions``, which states every constant this
function used.
"""
from __future__ import annotations

import math

from thousand_readers.document.variants import all_variants
from thousand_readers.types import CostEstimate, Document, GridConfig

__all__ = ["estimate_cost"]

#: Fixed rubric-instructions block sent in every read's user message (SPEC.md
#: M3 OllamaBackend behavior): the four questions, scales and anchors, plus
#: the strict-JSON instruction. Measured on the rendered instructions text;
#: kept as one named constant here so a change to the real prompt template
#: is a one-line update to the estimator, not a silent drift.
RUBRIC_BLOCK_CHARS: int = 620

#: Rubric answer: four integers plus a one-sentence objection, as compact JSON.
COMPLETION_TOKENS_PER_READ: int = 90

#: Message framing / JSON-schema scaffolding that is neither the persona
#: preamble, the rubric block, nor the document text.
PROMPT_OVERHEAD_TOKENS: int = 40


def _tokens(chars: float) -> int:
    """chars -> tokens, the estimator's one and only conversion rule."""
    return math.ceil(chars / 4.0)


def estimate_cost(
    document: Document,
    grid: GridConfig,
    persona_prompt_chars: int = 700,
    latency_s_per_call: float = 2.5,
    concurrency: int = 2,
) -> CostEstimate:
    """The real number of calls this run would make, and a wall-clock estimate.

    ``n_calls = grid.total_reads(document.n_sentences) + 1`` (the single
    objection-cluster labeling call). Token counts use ``ceil(chars / 4)``;
    per-read prompt tokens are the persona preamble, the fixed rubric block,
    the mean variant text length actually scheduled (weighted by how many
    reads use the baseline vs. each ablation), plus a fixed overhead; per-read
    completion is a fixed 90 tokens. ``est_wall_clock_s = ceil(n_calls /
    concurrency) * latency_s_per_call``.

    Makes no backend or network call: the variant texts are reconstructed by
    M2's pure-code ``all_variants``, exactly the text a real run would send,
    so the token estimate is not a guess about length -- only about tokens per
    character.
    """
    if concurrency < 1:
        raise ValueError(f"concurrency must be >= 1, got {concurrency}")
    if latency_s_per_call < 0:
        raise ValueError(f"latency_s_per_call must be >= 0, got {latency_s_per_call}")
    if persona_prompt_chars < 1:
        raise ValueError(f"persona_prompt_chars must be >= 1, got {persona_prompt_chars}")

    n_measured = min(document.n_sentences, grid.max_sentences)
    variants, _dropped = all_variants(document, grid.max_sentences)
    baseline_len = len(variants[0].text)
    ablation_lens = [len(v.text) for v in variants[1:]]

    total_reads = grid.total_reads(document.n_sentences)
    n_calls = total_reads + 1

    weight_baseline = grid.n_personas * grid.baseline_repeats
    weight_per_ablated_sentence = grid.n_personas * grid.ablated_repeats
    total_chars = weight_baseline * baseline_len + weight_per_ablated_sentence * sum(ablation_lens)
    mean_variant_chars = total_chars / total_reads

    rubric_tokens = _tokens(RUBRIC_BLOCK_CHARS)
    persona_tokens = _tokens(persona_prompt_chars)
    variant_tokens = _tokens(mean_variant_chars)
    per_read_prompt_tokens = persona_tokens + rubric_tokens + variant_tokens + PROMPT_OVERHEAD_TOKENS

    est_prompt_tokens = per_read_prompt_tokens * total_reads
    est_completion_tokens = COMPLETION_TOKENS_PER_READ * total_reads

    est_wall_clock_s = float(math.ceil(n_calls / concurrency) * latency_s_per_call)

    cacheable_tokens = persona_tokens + rubric_tokens
    assumptions = (
        f"{n_calls} model calls total: {total_reads} persona reads "
        f"({grid.n_personas} personas x ({grid.baseline_repeats} baseline repeats + "
        f"{n_measured} measured sentences x {grid.ablated_repeats} ablated repeats)) "
        f"plus 1 objection-cluster labeling call. Tokens are estimated as "
        f"ceil(chars / 4): each read's prompt is {persona_tokens} tokens (persona "
        f"preamble, ~{persona_prompt_chars:.0f} chars) + {rubric_tokens} tokens (fixed rubric "
        f"instructions, ~{RUBRIC_BLOCK_CHARS} chars) + ~{variant_tokens} tokens (mean "
        f"document-variant text actually scheduled, ~{mean_variant_chars:.0f} chars) + "
        f"{PROMPT_OVERHEAD_TOKENS} tokens (JSON-schema/formatting overhead); completion is "
        f"a fixed {COMPLETION_TOKENS_PER_READ} tokens per read (four rubric integers plus "
        f"a one-sentence objection, as JSON). Of each read's prompt, the "
        f"{cacheable_tokens}-token persona preamble and rubric block are byte-identical "
        f"across every read by that persona (SPEC.md M3) and are expected to be "
        f"prefix-cache hits after that persona's first read; only the ~{variant_tokens}-token "
        f"variant text changes per read. Wall clock assumes concurrency={concurrency} "
        f"(that many reads in flight at once) and {latency_s_per_call:.1f}s latency per "
        f"call: ceil({n_calls} / {concurrency}) * {latency_s_per_call:.1f}s = "
        f"{est_wall_clock_s:.0f}s (~{est_wall_clock_s / 60.0:.1f} min)."
    )

    return CostEstimate(
        n_calls=n_calls,
        est_prompt_tokens=est_prompt_tokens,
        est_completion_tokens=est_completion_tokens,
        est_wall_clock_s=est_wall_clock_s,
        grid=grid,
        assumptions=assumptions,
    )
