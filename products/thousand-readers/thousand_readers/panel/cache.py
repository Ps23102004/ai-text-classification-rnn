"""M4: run identity and the on-disk, resumable read cache.

WHY A RUN NEEDS A STABLE ID
============================
``run_id_for`` hashes exactly the things that determine what a run's reads
MEAN: the document text, which backend/model produced them, and the grid that
was scheduled. Change any of those and the reads from the old run are not
comparable to the reads a new run would produce, so they must not be reused
silently -- they must land in a different cache directory. The schema version
is folded in too, so a change to ``Read``'s on-disk shape (SPEC.md
``SCHEMA_VERSION``) never gets misread against an old cache written by an
earlier version of this code.

WHY THE CACHE IS APPEND-ONLY AND LINE-KEYED
=============================================
``reads.jsonl`` is written one JSON object per line, appended and flushed
immediately after each read completes (``ReadCache.append``). That makes an
interrupted run (killed process, network blip, Ctrl-C) lose at most the one
read in flight when it died -- never anything already written -- because a
resumed run reloads the file, keeps everything it can parse, and only
re-schedules the ``ReadKey``s that are missing. The only failure mode this
format has is a torn final line (the process died mid ``write``); ``load``
tolerates exactly that one case and nothing else, because a torn line
anywhere but the end is not something an interrupted append can produce -- it
would mean the file was corrupted some other way, and silently discarding
that would hide a real bug.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from pathlib import Path
from typing import Any

from thousand_readers.types import (
    SCHEMA_VERSION,
    Document,
    GridConfig,
    Read,
    ReadKey,
    RunManifest,
)

logger = logging.getLogger("thousand_readers.panel")

__all__ = ["run_id_for", "ReadCache"]

_READS_FILENAME = "reads.jsonl"
_MANIFEST_FILENAME = "manifest.json"


def run_id_for(document: Document, backend_name: str, grid: GridConfig) -> str:
    """First 12 hex chars of sha256(document.text_sha256, backend_name,
    canonical grid json, SCHEMA_VERSION). Any change to the document text, the
    backend/model, or any grid field yields a different id."""
    canonical_grid = json.dumps(grid.to_dict(), sort_keys=True, separators=(",", ":"))
    joined = "\x1f".join((document.text_sha256, backend_name, canonical_grid, SCHEMA_VERSION))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


class ReadCache:
    """On-disk cache for one run's reads, rooted at ``root / run_id``.

    The directory is created lazily -- constructing a ``ReadCache`` touches no
    filesystem state, only the first ``append`` or ``write_manifest`` call
    creates it, so calling code can freely construct one to check ``load()``
    before deciding whether a run is needed at all.
    """

    def __init__(self, root: Path, run_id: str) -> None:
        self._root = Path(root)
        self._run_id = run_id
        self._lock = threading.Lock()

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def dir(self) -> Path:
        return self._root / self._run_id

    @property
    def _reads_path(self) -> Path:
        return self.dir / _READS_FILENAME

    @property
    def _manifest_path(self) -> Path:
        return self.dir / _MANIFEST_FILENAME

    def load(self) -> dict[ReadKey, Read]:
        """Every ``Read`` currently on disk, keyed by ``ReadKey``.

        Tolerates a torn final line (the signature of a process that died
        mid-append): that one line is dropped with a WARNING log and parsing
        continues. Any other malformed line is a genuine corruption bug and
        raises loudly -- a cache that silently drops arbitrary reads would
        make ``n_reads`` counts and z-scores downstream simply wrong, with no
        trace of why.
        """
        path = self._reads_path
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        reads: dict[ReadKey, Read] = {}
        n_lines = len(lines)
        for i, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line:
                continue
            try:
                parsed: Any = json.loads(line)
                read = Read.from_dict(parsed)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                if i == n_lines - 1:
                    logger.warning(
                        "cache %s: dropping torn final line of %s (%s: %s); this is the "
                        "expected signature of a run interrupted mid-write, and the read "
                        "will simply be re-executed by 'resume'",
                        self.dir,
                        _READS_FILENAME,
                        type(exc).__name__,
                        exc,
                    )
                    continue
                raise ValueError(
                    f"cache {self.dir}: {_READS_FILENAME} line {i + 1} of {n_lines} is "
                    f"malformed and is not the final line, so it cannot be an interrupted "
                    f"write; refusing to silently drop it: {exc}"
                ) from exc
            reads[read.key] = read
        return reads

    def append(self, read: Read) -> None:
        """Append one read and flush immediately. Safe to call from multiple
        threads (internally locked); callers running a shared
        ``ThreadPoolExecutor`` still need their own lock only if they mutate
        other state alongside the append."""
        self.dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(read.to_dict(), ensure_ascii=False)
        with self._lock:
            with open(self._reads_path, "a", encoding="utf-8") as f:
                f.write(line)
                f.write("\n")
                f.flush()

    def write_manifest(self, manifest: RunManifest) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self._manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest.to_dict(), f, indent=2, ensure_ascii=False)

    def read_manifest(self) -> RunManifest | None:
        if not self._manifest_path.exists():
            return None
        with open(self._manifest_path, "r", encoding="utf-8") as f:
            return RunManifest.from_dict(json.load(f))
