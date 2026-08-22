"""Shared test helpers. FIXTURES points at the ground-truthed fixture documents."""
from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES: Path = Path(__file__).parent / "fixtures"
FIXTURE_IDS: tuple[str, ...] = ("cover_letter", "grant_abstract", "cold_pitch")


def fixture_text(doc_id: str) -> str:
    return (FIXTURES / f"{doc_id}.txt").read_text(encoding="utf-8")


def fixture_effects_path(doc_id: str) -> Path:
    return FIXTURES / f"{doc_id}.effects.json"


@pytest.fixture(params=FIXTURE_IDS)
def fixture_doc_id(request: pytest.FixtureRequest) -> str:
    return request.param
