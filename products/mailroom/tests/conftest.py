"""Shared pytest fixtures for the whole test suite.

Owned by the architect phase. Module agents (M1-M7) add their own test files
but do not edit this one; put module-specific fixtures inside your test file.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
# Safety net: make `import mailroom` work even if the editable install is
# missing in someone's environment. Harmless when the install is present.
if str(PRODUCT_ROOT) not in sys.path:
    sys.path.insert(0, str(PRODUCT_ROOT))

FIXTURES_DIR = PRODUCT_ROOT / "tests" / "fixtures"


@pytest.fixture()
def fixtures_dir() -> Path:
    """Absolute path to tests/fixtures."""
    return FIXTURES_DIR


@pytest.fixture()
def registry_path() -> Path:
    """Absolute path to the bundled sender registry."""
    return PRODUCT_ROOT / "data" / "senders.json"
