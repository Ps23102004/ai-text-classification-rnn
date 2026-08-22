"""Thousand Readers CLI (M8).

The argparse tree below is the NORMATIVE command surface (commands, flags,
defaults, exit codes) fixed by SPEC.md; this module implements it against the
public APIs of M1-M7.

Exit codes (normative):
  0  success
  1  runtime error (backend failure, bad input file, invalid ground truth, ...)
  2  refused: planned calls exceed --max-calls and --yes was not given
  3  command not yet implemented (should never be reached once M8 lands)

Design notes worth stating once, here, rather than at every call site:

* Every command that touches a document computes and prints a ``CostEstimate``
  before it does anything else that could cost money or time. ``estimate``
  never runs a backend at all. ``run``/``resume`` print the estimate, then
  check it against ``--max-calls`` BEFORE constructing a ``ReadCache`` on disk
  (the budget refusal path must never create a run directory -- a refused run
  should leave no trace).
* The "planned NEW calls" a budget check reasons about already accounts for
  whatever this exact run (same document text, same backend/model, same grid
  -- see ``panel.cache.run_id_for``) has already cached on disk, so re-running
  ``run`` on a partially-completed run and running ``resume`` on it cost the
  same and are budgeted the same way.
* ``--json`` always means "stdout is machine-readable output and nothing
  else": estimates, progress and the terminal report move to stderr, and
  exactly one JSON document goes to stdout. This is what lets a caller do
  ``thousand-readers run doc.txt --json > result.json`` and get a clean file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from thousand_readers.backends import (
    BackendError,
    HashingEmbedder,
    OllamaBackend,
    SimulatedBackend,
    synthetic_ground_truth,
)
from thousand_readers.document import load_document
from thousand_readers.panel.cache import ReadCache, run_id_for
from thousand_readers.panel.cost import estimate_cost
from thousand_readers.panel.grid import GridTooLargeError
from thousand_readers.panel.runner import run_panel
from thousand_readers.personas import axis_marginals, sample_personas
from thousand_readers.report import render_terminal, write_html
from thousand_readers.types import (
    Document,
    GridConfig,
    GroundTruth,
    LlmBackend,
    PanelResult,
    Persona,
    StatsConfig,
    VALIDITY_DISCLAIMER,
)

DEFAULT_MAX_CALLS = 3000

#: Every human-readable block this CLI prints leads with the honesty rule --
#: not only ``run``/``report`` (which also get it from ``PanelResult`` /
#: ``render_terminal``), but ``estimate`` and ``personas`` too, since a user
#: skimming just those must not come away thinking a bare panel-sampling or
#: cost-arithmetic command implies anything about real readers.
_CLI_DISCLAIMER_NOTE = f"Note: {VALIDITY_DISCLAIMER}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="thousand-readers",
        description=(
            "Measures which sentence is costing you, by deleting it and re-running a "
            "simulated persona panel. Reports what the model believes readers do; it does "
            "not predict real human behaviour."
        ),
    )
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_grid_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--personas", type=int, default=32, help="panel size (default 32)")
        p.add_argument("--ablated-repeats", type=int, default=2, help="reads per persona per ablated variant (default 2)")
        p.add_argument("--baseline-repeats", type=int, default=6, help="reads per persona of the unablated document (default 6)")
        p.add_argument("--max-sentences", type=int, default=25, help="hard cap on sentences (default 25); exceeding it requires --allow-truncate")
        p.add_argument("--seed", type=int, default=1234, help="panel seed (default 1234)")
        p.add_argument("--latency", type=float, default=2.5, help="assumed seconds per call for the wall-clock estimate (default 2.5)")
        p.add_argument("--concurrency", type=int, default=2, help="parallel calls assumed/used (default 2)")

    def add_backend_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--backend", choices=["simulated", "ollama"], default="simulated")
        p.add_argument("--model", default="llama3.1:8b", help="model name for the ollama backend")
        p.add_argument("--ollama-host", default="http://localhost:11434")
        p.add_argument("--ground-truth", default=None, help="effects JSON for the simulated backend (default: synthesize from seed)")
        p.add_argument("--cache-dir", default="data/runs", help="read cache root (default data/runs)")
        p.add_argument("--out", default=None, help="output directory (default: the run's cache dir)")
        p.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help=f"refuse to start past this many new calls without --yes (default {DEFAULT_MAX_CALLS})")
        p.add_argument("--yes", action="store_true", help="confirm a run whose planned calls exceed --max-calls")
        p.add_argument("--allow-truncate", action="store_true", help="permit dropping sentences past --max-sentences (dropped indices are logged and recorded in the manifest)")

    p_est = sub.add_parser("estimate", help="print real call count, token and wall-clock estimate; makes no calls")
    p_est.add_argument("document", help="path to a plain-text document")
    add_grid_flags(p_est)
    p_est.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="estimate, confirm, run the panel, write result + report")
    p_run.add_argument("document")
    add_grid_flags(p_run)
    add_backend_flags(p_run)
    p_run.add_argument("--json", action="store_true")

    p_res = sub.add_parser("resume", help="resume an interrupted run from its on-disk read cache")
    p_res.add_argument("document")
    add_grid_flags(p_res)
    add_backend_flags(p_res)
    p_res.add_argument("--json", action="store_true")

    p_rep = sub.add_parser("report", help="re-render a saved result.json to HTML/terminal")
    p_rep.add_argument("result", help="path to a result.json produced by run")
    p_rep.add_argument("--html", default=None, help="write the HTML report here")
    p_rep.add_argument("--json", action="store_true")

    p_per = sub.add_parser("personas", help="show the sampled panel for a seed")
    p_per.add_argument("--n", type=int, default=32)
    p_per.add_argument("--seed", type=int, default=1234)
    p_per.add_argument("--json", action="store_true")

    p_demo = sub.add_parser("demo", help="full run on a bundled fixture with the simulator; prints headline numbers")
    p_demo.add_argument(
        "--fixture",
        choices=["cover_letter", "grant_abstract", "cold_pitch"],
        default="cold_pitch",
        help="which bundled fixture to run (default cold_pitch)",
    )
    p_demo.add_argument("--personas", type=int, default=24, help="panel size (default 24, small enough to run in seconds)")
    p_demo.add_argument("--seed", type=int, default=1234, help="panel seed (default 1234)")
    p_demo.add_argument("--cache-dir", default="data/runs", help="read cache root (default data/runs)")
    p_demo.add_argument("--json", action="store_true")

    return parser


# ---------------------------------------------------------------------------
# small formatting helpers -- every human-readable block goes through these,
# so a change to layout is a one-place edit (SPEC.md M8: "All human output
# goes through one small formatting helper").
# ---------------------------------------------------------------------------


def _fmt_duration_hms(seconds: float) -> str:
    """h:mm:ss, always -- the CLI's own duration format (report.common's
    ``fmt_duration`` switches to bare seconds under a minute, which reads
    oddly for a cost estimate the user is deciding whether to run)."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _wrap(text: str, width: int = 96) -> str:
    import textwrap

    return "\n".join(
        textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False) or [""]
    )


def _format_estimate_text(document: Document, grid: GridConfig, estimate) -> str:
    lines = [
        f"Cost estimate for {document.id!r} ({document.n_sentences} sentences, "
        f"{grid.n_personas} personas, panel_seed={grid.panel_seed}):",
        f"  calls:              {estimate.n_calls}",
        f"  prompt tokens:      {estimate.est_prompt_tokens}",
        f"  completion tokens:  {estimate.est_completion_tokens}",
        f"  total tokens:       {estimate.est_total_tokens}",
        f"  wall clock:         {_fmt_duration_hms(estimate.est_wall_clock_s)} "
        f"({estimate.est_wall_clock_s:.0f}s)",
        "",
        _wrap(estimate.assumptions),
    ]
    if document.n_sentences > grid.max_sentences:
        dropped_n = document.n_sentences - grid.max_sentences
        lines += [
            "",
            _wrap(
                f"NOTE: this document has {document.n_sentences} sentences but "
                f"--max-sentences={grid.max_sentences}; the last {dropped_n} sentence(s) "
                "would be dropped from measurement. 'run'/'resume' will refuse to proceed "
                "unless --allow-truncate is given."
            ),
        ]
    return "\n".join(lines)


def _avg_persona_prompt_chars(personas: Sequence[Persona]) -> int:
    """Mean rendered persona-preamble length, rounded to whole characters --
    ``estimate_cost`` takes (and its assumptions string prints) whole chars."""
    if not personas:
        return 700
    return round(sum(len(p.system_prompt) for p in personas) / len(personas))


def _build_grid(args: argparse.Namespace) -> GridConfig:
    return GridConfig(
        n_personas=args.personas,
        ablated_repeats=args.ablated_repeats,
        baseline_repeats=args.baseline_repeats,
        max_sentences=args.max_sentences,
        panel_seed=args.seed,
    )


def _build_backend(args: argparse.Namespace, document: Document) -> LlmBackend:
    if args.backend == "simulated":
        if args.ground_truth:
            gt = GroundTruth.from_json_file(args.ground_truth)
            if gt.text_sha256 != document.text_sha256:
                raise ValueError(
                    f"--ground-truth {args.ground_truth!r} was generated for different "
                    f"document text (sha256 {gt.text_sha256[:12]}... != document's "
                    f"{document.text_sha256[:12]}...); it does not describe {document.id!r} "
                    "as loaded from disk."
                )
        else:
            gt = synthetic_ground_truth(document, args.seed)
        return SimulatedBackend(gt)
    return OllamaBackend(model=args.model, host=args.ollama_host)


def _print(stream, text: str) -> None:
    stream.write(text)
    if not text.endswith("\n"):
        stream.write("\n")
    stream.flush()


# ---------------------------------------------------------------------------
# estimate
# ---------------------------------------------------------------------------


def _cmd_estimate(args: argparse.Namespace) -> int:
    document = load_document(args.document)
    grid = _build_grid(args)
    personas = sample_personas(grid.n_personas, grid.panel_seed)
    estimate = estimate_cost(
        document,
        grid,
        persona_prompt_chars=_avg_persona_prompt_chars(personas),
        latency_s_per_call=args.latency,
        concurrency=args.concurrency,
    )
    if args.json:
        print(json.dumps(estimate.to_dict(), indent=2, ensure_ascii=False))
    else:
        _print(sys.stdout, _format_estimate_text(document, grid, estimate))
    return 0


# ---------------------------------------------------------------------------
# run / resume (share almost everything; resume additionally requires the
# run's cache directory to already exist)
# ---------------------------------------------------------------------------


def _run_or_resume(args: argparse.Namespace, *, require_existing_cache: bool) -> int:
    command = "resume" if require_existing_cache else "run"
    document = load_document(args.document)
    grid = _build_grid(args)
    personas = sample_personas(grid.n_personas, grid.panel_seed)

    try:
        backend = _build_backend(args, document)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"thousand-readers {command}: {exc}\n")
        return 1

    estimate = estimate_cost(
        document,
        grid,
        persona_prompt_chars=_avg_persona_prompt_chars(personas),
        latency_s_per_call=args.latency,
        concurrency=args.concurrency,
    )
    estimate_text = _format_estimate_text(document, grid, estimate)
    _print(sys.stderr if args.json else sys.stdout, estimate_text)

    cache_root = Path(args.cache_dir)
    run_id = run_id_for(document, backend.name, grid)
    cache = ReadCache(cache_root, run_id)

    if require_existing_cache and not cache.dir.exists():
        sys.stderr.write(
            f"thousand-readers resume: no existing run at {cache.dir} for this document, "
            "backend and grid. Nothing to resume -- use 'run' to start it, or check that "
            "--cache-dir/--personas/--seed/--backend/--model and the grid flags match the "
            "original run exactly (they determine the run id).\n"
        )
        return 1

    cached_reads = cache.load()
    n_read_reads_total = grid.total_reads(document.n_sentences)
    cache_hits = min(len(cached_reads), n_read_reads_total)
    planned_new_calls = (n_read_reads_total - cache_hits) + 1  # +1: the labeling call is
    # never cached (it has no ReadKey) and run_panel makes it on every invocation, even a
    # pure resume of an already-complete cache -- see runner.py's module docstring.
    planned_new_reads = n_read_reads_total - cache_hits

    sys.stderr.write(
        f"{planned_new_reads} new reads ({cache_hits} cache hits of {n_read_reads_total} "
        f"planned reads) plus 1 objection-labeling call = {planned_new_calls} new model "
        f"call(s) for this invocation.\n"
    )

    if planned_new_calls > args.max_calls and not args.yes:
        sys.stderr.write(
            f"thousand-readers {command}: refusing to proceed -- this invocation would make "
            f"{planned_new_calls} new model calls, which exceeds --max-calls={args.max_calls}. "
            "Pass --yes to confirm, raise --max-calls, or shrink the grid "
            "(--personas/--max-sentences/--baseline-repeats/--ablated-repeats).\n"
        )
        return 2

    embedder = HashingEmbedder()

    def _progress(done: int, total: int, hits: int) -> None:
        if done == hits or done % 25 == 0 or done == total:
            sys.stderr.write(f"progress: {done}/{total} reads done ({hits} were cache hits)\n")
            sys.stderr.flush()

    try:
        result = run_panel(
            document,
            personas,
            backend,
            embedder,
            grid,
            StatsConfig(),
            cache_root,
            max_workers=max(1, args.concurrency),
            progress=_progress,
            allow_truncate=args.allow_truncate,
        )
    except GridTooLargeError as exc:
        sys.stderr.write(f"thousand-readers {command}: {exc}\n")
        return 1
    except BackendError as exc:
        sys.stderr.write(
            f"thousand-readers {command}: {exc}\nCompleted reads are cached in {cache.dir}; "
            "run 'thousand-readers resume' with the same flags to continue.\n"
        )
        return 1

    out_dir = Path(args.out) if args.out else cache.dir
    out_dir.mkdir(parents=True, exist_ok=True)
    if out_dir != cache.dir:
        (out_dir / "result.json").write_text(result.to_json(), encoding="utf-8")
    write_html(result, out_dir / "report.html")

    terminal_report = render_terminal(result)
    if args.json:
        _print(sys.stderr, terminal_report)
        print(result.to_json())
    else:
        _print(sys.stdout, terminal_report)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    return _run_or_resume(args, require_existing_cache=False)


def _cmd_resume(args: argparse.Namespace) -> int:
    return _run_or_resume(args, require_existing_cache=True)


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def _cmd_report(args: argparse.Namespace) -> int:
    try:
        result = PanelResult.from_json_file(args.result)
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        sys.stderr.write(f"thousand-readers report: could not load {args.result!r}: {exc}\n")
        return 1

    if args.html:
        write_html(result, args.html)

    if args.json:
        print(result.to_json())
    else:
        _print(sys.stdout, render_terminal(result))
    return 0


# ---------------------------------------------------------------------------
# personas
# ---------------------------------------------------------------------------


def _cmd_personas(args: argparse.Namespace) -> int:
    try:
        personas = sample_personas(args.n, args.seed)
    except ValueError as exc:
        sys.stderr.write(f"thousand-readers personas: {exc}\n")
        return 1

    if args.json:
        print(json.dumps([p.to_dict() for p in personas], indent=2, ensure_ascii=False))
        return 0

    _print(sys.stdout, _CLI_DISCLAIMER_NOTE)
    _print(sys.stdout, "")
    for p in personas:
        levels = " ".join(f"{axis}={level}" for axis, level in p.assignment)
        _print(sys.stdout, f"{p.id}  {levels}")
    marginals = axis_marginals(personas)
    _print(sys.stdout, "")
    _print(sys.stdout, f"axis marginals over {len(personas)} personas:")
    for axis, counts in marginals.items():
        counts_str = ", ".join(f"{level}={n}" for level, n in counts.items())
        _print(sys.stdout, f"  {axis}: {counts_str}")
    return 0


# ---------------------------------------------------------------------------
# demo -- the pitch: a full run on a bundled fixture, headline numbers first
# ---------------------------------------------------------------------------


def _fixture_path(fixture: str) -> Path:
    # tests/fixtures/<name>.txt, resolved relative to the installed package so
    # the demo works from any cwd once installed (SPEC.md: "full run on a
    # bundled fixture").
    root = Path(__file__).resolve().parent.parent
    return root / "tests" / "fixtures" / f"{fixture}.txt"


def _cmd_demo(args: argparse.Namespace) -> int:
    doc_path = _fixture_path(args.fixture)
    effects_path = doc_path.with_suffix("").with_suffix(".effects.json")
    if not doc_path.exists() or not effects_path.exists():
        sys.stderr.write(
            f"thousand-readers demo: bundled fixture {args.fixture!r} not found at "
            f"{doc_path} -- this build is missing tests/fixtures.\n"
        )
        return 1

    document = load_document(doc_path, document_id=args.fixture)
    grid = GridConfig(
        n_personas=args.personas,
        ablated_repeats=2,
        baseline_repeats=6,
        max_sentences=25,
        panel_seed=args.seed,
    )
    personas = sample_personas(grid.n_personas, grid.panel_seed)
    gt = GroundTruth.from_json_file(effects_path)
    if gt.text_sha256 != document.text_sha256:
        sys.stderr.write(
            "thousand-readers demo: bundled fixture text and ground truth are out of sync "
            f"(sha256 mismatch) for {args.fixture!r}; this is a build bug, not a user error.\n"
        )
        return 1
    backend = SimulatedBackend(gt)
    embedder = HashingEmbedder()
    estimate = estimate_cost(document, grid, persona_prompt_chars=_avg_persona_prompt_chars(personas))

    if not args.json:
        _print(sys.stderr, f"Running the demo panel on the bundled {args.fixture!r} fixture.")
        _print(sys.stderr, _format_estimate_text(document, grid, estimate))
        _print(sys.stderr, "This uses the offline seeded simulator -- no network, no model weights.")

    def _progress(done: int, total: int, hits: int) -> None:
        if done % 25 == 0 or done == total:
            sys.stderr.write(f"progress: {done}/{total} reads done\n")
            sys.stderr.flush()

    result = run_panel(
        document,
        personas,
        backend,
        embedder,
        grid,
        StatsConfig(),
        Path(args.cache_dir),
        max_workers=2,
        progress=_progress,
    )

    if args.json:
        print(result.to_json())
        return 0

    n_significant = sum(1 for e in result.effects if e.significant)
    worst = max(result.effects, key=lambda e: e.mean_z_delta)
    headline = [
        "",
        "=" * 72,
        "THOUSAND READERS -- DEMO RESULT",
        "=" * 72,
        _wrap(VALIDITY_DISCLAIMER),
        "",
        f"Reliability (Spearman-Brown split-half): {result.reliability.spearman_brown:.2f} "
        f"over {result.reliability.n_splits} splits.",
        f"Sentences measured: {len(result.effects)}. Flagged significant after "
        f"Benjamini-Hochberg FDR correction (q <= {StatsConfig().alpha}): {n_significant}.",
        "",
        f"Single costliest sentence (score change when removed, z={worst.mean_z_delta:+.2f}, "
        f"95% CI [{worst.ci_low:+.2f}, {worst.ci_high:+.2f}], q={worst.q_value:.4f}):",
        f"  \"{worst.sentence_text}\"",
        "",
        "Full ablation map, reliability detail and objection clusters below.",
        "=" * 72,
        "",
    ]
    _print(sys.stdout, "\n".join(headline))
    _print(sys.stdout, render_terminal(result))
    return 0


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------

_HANDLERS = {
    "estimate": _cmd_estimate,
    "run": _cmd_run,
    "resume": _cmd_resume,
    "report": _cmd_report,
    "personas": _cmd_personas,
    "demo": _cmd_demo,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _HANDLERS.get(args.command)
    if handler is None:  # pragma: no cover -- unreachable while argparse's choices match _HANDLERS
        sys.stderr.write(f"thousand-readers: unknown command {args.command!r}\n")
        return 3
    try:
        return handler(args)
    except (OSError, ValueError, BackendError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"thousand-readers {args.command}: unexpected error: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
