"""Runtime configuration for Mailroom.

Paths are anchored to the product root (the directory containing pyproject.toml),
which works because the package is installed editable (`pip install -e .`). If
Mailroom is ever packaged as a wheel, ``data/`` must move inside the package;
that is a deliberate non-goal for this local tool.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR: Path = Path(__file__).resolve().parent
PRODUCT_ROOT: Path = PACKAGE_DIR.parent
DATA_DIR: Path = PRODUCT_ROOT / "data"
REGISTRY_PATH: Path = DATA_DIR / "senders.json"
FIXTURES_DIR: Path = PRODUCT_ROOT / "tests" / "fixtures"

DEFAULT_ARCHIVE_PATH: Path = Path.home() / ".mailroom" / "archive.sqlite3"
DEFAULT_OLLAMA_HOST: str = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL: str = "llama3.2:3b"
DEFAULT_LANGUAGE: str = "en"
DEFAULT_WEB_HOST: str = "127.0.0.1"
DEFAULT_WEB_PORT: int = 8899

DISCLAIMER: str = (
    "Mailroom explains what a letter says and what deadline it implies. "
    "It is not legal advice, tax advice, or immigration advice. It can make "
    "mistakes; check the letter itself. For advice about your situation, "
    "contact the sender using a phone number you look up yourself, or talk "
    "to a qualified professional or a legal aid organization."
)


@dataclass(slots=True)
class MailroomConfig:
    """Bag of runtime settings; construct directly or via :meth:`from_env`."""

    registry_path: Path = field(default=REGISTRY_PATH)
    archive_path: Path = field(default=DEFAULT_ARCHIVE_PATH)
    ollama_host: str = DEFAULT_OLLAMA_HOST
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    language: str = DEFAULT_LANGUAGE
    web_host: str = DEFAULT_WEB_HOST
    web_port: int = DEFAULT_WEB_PORT

    @classmethod
    def from_env(cls) -> "MailroomConfig":
        """Build a config from ``MAILROOM_*`` environment variables.

        Recognized variables: MAILROOM_REGISTRY, MAILROOM_ARCHIVE,
        MAILROOM_OLLAMA_HOST, MAILROOM_OLLAMA_MODEL, MAILROOM_LANGUAGE,
        MAILROOM_WEB_HOST, MAILROOM_WEB_PORT. Unset variables keep defaults.
        """
        cfg = cls()
        if v := os.environ.get("MAILROOM_REGISTRY"):
            cfg.registry_path = Path(v)
        if v := os.environ.get("MAILROOM_ARCHIVE"):
            cfg.archive_path = Path(v)
        if v := os.environ.get("MAILROOM_OLLAMA_HOST"):
            cfg.ollama_host = v
        if v := os.environ.get("MAILROOM_OLLAMA_MODEL"):
            cfg.ollama_model = v
        if v := os.environ.get("MAILROOM_LANGUAGE"):
            cfg.language = v
        if v := os.environ.get("MAILROOM_WEB_HOST"):
            cfg.web_host = v
        if v := os.environ.get("MAILROOM_WEB_PORT"):
            cfg.web_port = int(v)
        return cfg
