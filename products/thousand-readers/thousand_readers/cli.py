"""Thousand Readers CLI (M8).

Architecture-phase scaffolding: the argparse tree below is the normative command surface
(commands, flags, defaults, exit codes) that M8 implements. Each handler currently exits
with code 3 and a pointer to SPEC.md; M8 replaces the ``_not_built`` dispatch with real
implementations and MUST keep the flag surface and exit-code contract:

  0  success
  1  runtime error (backend failure, bad input file, ...)
  2  refused: planned calls exceed --max-calls and --yes was not given, or user aborted
  3  command not yet implemented (removed once M8 lands)
"""
from __future__ import annotations

import argparse
import sys
from typing import Sequence

DEFAULT_MAX_CALLS = 3000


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

    return parser


def _not_built(command: str) -> int:
    sys.stderr.write(
        f"thousand-readers {command}: scheduled for module M8; see SPEC.md at the product root.\n"
    )
    return 3


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return _not_built(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
