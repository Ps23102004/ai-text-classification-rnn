"""Loader for the shared corpus fixture.

Every module's tests load the corpus through this helper (usually via the
``corpus`` pytest fixture in conftest.py) so that all modules test against
the exact same archive and ground truth.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Any

CORPUS_ROOT = Path(__file__).resolve().parent / "fixtures" / "corpus"


@dataclass(frozen=True)
class CorpusFixture:
    root: Path
    ground_truth: dict[str, Any]
    manifest: dict[str, Any]

    # --- file locations -------------------------------------------------
    @property
    def wa_landlord_path(self) -> Path:
        return self.root / self.ground_truth["corpus_files"]["wa_landlord"]

    @property
    def wa_family_path(self) -> Path:
        return self.root / self.ground_truth["corpus_files"]["wa_family"]

    @property
    def mbox_path(self) -> Path:
        return self.root / self.ground_truth["corpus_files"]["mbox"]

    @property
    def csv_path(self) -> Path:
        return self.root / self.ground_truth["corpus_files"]["csv"]

    @property
    def photos_dir(self) -> Path:
        return self.root / self.ground_truth["corpus_files"]["photos_dir"]

    # --- identity and issue ---------------------------------------------
    @property
    def self_name(self) -> str:
        return self.ground_truth["identity"]["self_name"]

    @property
    def self_email(self) -> str:
        return self.ground_truth["identity"]["self_email"]

    @property
    def default_tz(self) -> str:
        return self.ground_truth["identity"]["default_tz"]

    @property
    def issue_description(self) -> str:
        return self.ground_truth["issue"]["description"]

    # --- ground truth ---------------------------------------------------
    @cached_property
    def relevant_ids(self) -> frozenset[str]:
        return frozenset(self.ground_truth["relevant_event_ids"])

    @cached_property
    def hard_negative_ids(self) -> frozenset[str]:
        return frozenset(self.ground_truth["hard_negative_event_ids"])

    @cached_property
    def short_relevant_ids(self) -> frozenset[str]:
        return frozenset(self.ground_truth["short_relevant_event_ids"])

    @property
    def seed_ids(self) -> tuple[str, ...]:
        return tuple(self.ground_truth["suggested_seed_event_ids"])

    @property
    def incidents(self) -> list[dict[str, Any]]:
        return self.ground_truth["incidents"]

    @cached_property
    def incident_by_event(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for rec in self.incidents:
            for eid in rec["event_ids"]:
                out[eid] = rec["key"]
        return out

    @property
    def gap(self) -> tuple[date, date]:
        g = self.ground_truth["coverage_gap"]
        return (date.fromisoformat(g["start_date"]),
                date.fromisoformat(g["end_date"]))

    @property
    def total_events(self) -> int:
        return int(self.manifest["total_events"])


def load_corpus(root: Path = CORPUS_ROOT) -> CorpusFixture:
    if not root.exists():
        raise FileNotFoundError(
            f"corpus fixture missing at {root}; run "
            "python tests/fixtures/make_corpus.py to regenerate")
    return CorpusFixture(
        root=root,
        ground_truth=json.loads((root / "ground_truth.json").read_text()),
        manifest=json.loads((root / "corpus_manifest.json").read_text()),
    )
