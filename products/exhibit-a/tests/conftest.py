"""Shared test configuration: import path bootstrap and the corpus fixture."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
if str(PRODUCT_ROOT) not in sys.path:
    sys.path.insert(0, str(PRODUCT_ROOT))

from tests.corpus_fixture import CorpusFixture, load_corpus  # noqa: E402


@pytest.fixture(scope="session")
def corpus() -> CorpusFixture:
    """The shared synthetic archive plus its ground truth. Session-scoped:
    the corpus is read-only for tests."""
    return load_corpus()
