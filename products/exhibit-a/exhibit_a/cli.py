"""Command-line entry point.

Skeleton note (phase 1): the full command set (ingest, issue, search, judge,
calibrate, incidents, exhibit, verify, coverage, demo) is specified in
SPEC.md section M8 and is implemented by that module. This file currently
provides the argparse scaffold those commands register into, so that the
console script is importable and testable from day one.
"""
from __future__ import annotations

import argparse
import sys

from exhibit_a.types import TOOL_NAME, TOOL_VERSION

PLANNED_COMMANDS = ("ingest", "issue", "search", "judge", "calibrate",
                    "incidents", "exhibit", "verify", "coverage", "demo")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="exhibit-a",
        description=(f"{TOOL_NAME}: issue-scoped evidence selection over "
                     "your own message archive. Offline. The model selects; "
                     "the code copies."))
    parser.add_argument("--version", action="version",
                        version=f"{TOOL_NAME} {TOOL_VERSION}")
    parser.add_subparsers(dest="command", metavar="COMMAND")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        print()
        print("Commands are provided by module M8 (see SPEC.md): "
              + ", ".join(PLANNED_COMMANDS))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
