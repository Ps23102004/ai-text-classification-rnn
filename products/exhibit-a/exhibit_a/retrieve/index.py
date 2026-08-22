"""The vector half of hybrid retrieval: a flat cosine index over event bodies.

Flat, not approximate. A personal archive is tens of thousands of messages,
not billions; a single dense matrix multiply answers a query in milliseconds
and gives exact cosine ranking with no index-structure heuristics to explain
to opposing counsel. Nothing here decides what is evidence -- it only decides
what a human and the judge model get to look at.

The index stores vectors and event ids. It stores no message text: bodies are
read from the event store when they are needed, so the store stays the single
source of evidence text (rule 1 -- the code copies, and it copies from one
place).
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Final

import numpy as np

from exhibit_a.types import EmbeddingBackend, Event

__all__ = ["VectorIndex", "INDEX_FORMAT_VERSION"]

#: Bumped when the on-disk layout changes in a way that old files cannot be
#: read as. Loading a newer format than this build understands is an error,
#: never a best-effort guess.
INDEX_FORMAT_VERSION: Final[int] = 1

#: Cosine scores at or below this are not returned. With signed hashing an
#: unrelated pair scores near zero from either side; a non-positive score is
#: evidence of nothing, and letting such rows into a ranking would hand them
#: reciprocal-rank credit in fusion purely by arriving in some order.
_MIN_COSINE: Final[float] = 0.0


def _normalize_index_path(path: Path | str) -> Path:
    """Apply numpy's ``.npz`` suffix rule up front, so save and load agree.

    ``numpy.savez`` silently appends ``.npz`` to a filename that lacks it. If
    we did not do the same, ``save("idx")`` would write ``idx.npz`` while the
    metadata sidecar and the later ``load("idx")`` looked for ``idx`` -- an
    index that appears to save successfully and then cannot be found.
    """
    text = str(path)
    if not text.endswith(".npz"):
        text += ".npz"
    return Path(text)


def _meta_path(path: Path) -> Path:
    """Sidecar metadata path for an index file: ``idx.npz`` -> ``idx.meta.json``."""
    return path.with_name(path.stem + ".meta.json")


def _chmod_600(path: Path) -> None:
    """Best-effort owner-only permissions. A vector index is derived from the
    most sensitive data a person owns; it should not be world-readable even
    though it holds no plaintext."""
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - platform dependent
        pass


class VectorIndex:
    """A flat cosine index over event bodies, built by an embedding backend.

    Rows are held in ascending ``event_id`` order. That is not cosmetic: a
    stable sort over descending scores then breaks ties by event id, so two
    events with identical cosine always come back in the same order, on every
    machine, forever. Determinism is a property this product has to be able to
    claim out loud.
    """

    __slots__ = ("_backend", "_ids", "_matrix")

    def __init__(self, backend: EmbeddingBackend) -> None:
        self._backend = backend
        self._ids: tuple[str, ...] = ()
        self._matrix: np.ndarray = np.zeros((0, backend.dim), dtype=np.float32)

    # -- properties ----------------------------------------------------

    @property
    def backend(self) -> EmbeddingBackend:
        return self._backend

    @property
    def event_ids(self) -> tuple[str, ...]:
        return self._ids

    @property
    def matrix(self) -> np.ndarray:
        """The (n, dim) float32 matrix of L2-normalized row vectors."""
        return self._matrix

    def __len__(self) -> int:
        return len(self._ids)

    def __repr__(self) -> str:
        return (
            f"VectorIndex(backend={self._backend.name!r}, "
            f"events={len(self._ids)}, dim={self._matrix.shape[1]})"
        )

    # -- build ---------------------------------------------------------

    def build(self, events: Iterable[Event]) -> None:
        """Embed every event body and replace the index contents.

        Only ``Event.body`` is embedded. Sender names and thread names are
        deliberately excluded: they would let a thread whose title happens to
        echo the issue description pull in every message it contains, which is
        precisely the over-collection this product exists to avoid.
        """
        ids: list[str] = []
        bodies: list[str] = []
        seen: set[str] = set()
        for event in events:
            if event.id in seen:
                raise ValueError(
                    f"duplicate event id in index build: {event.id!r}"
                )
            seen.add(event.id)
            ids.append(event.id)
            bodies.append(event.body)
        order = sorted(range(len(ids)), key=lambda i: ids[i])
        self._ids = tuple(ids[i] for i in order)
        if not self._ids:
            self._matrix = np.zeros((0, self._backend.dim), dtype=np.float32)
            return
        matrix = self._backend.embed([bodies[i] for i in order])
        matrix = np.asarray(matrix, dtype=np.float32)
        if matrix.shape != (len(self._ids), self._backend.dim):
            raise ValueError(
                f"backend {self._backend.name!r} returned shape "
                f"{matrix.shape}, expected "
                f"{(len(self._ids), self._backend.dim)}"
            )
        self._matrix = matrix

    # -- search --------------------------------------------------------

    def search(
        self, query_text: str, *, limit: int = 200
    ) -> list[tuple[str, float]]:
        """Top ``limit`` events by cosine similarity, best first.

        Returns ``(event_id, cosine)`` pairs. Rows are L2-normalized at build
        time and the query is normalized on the way in, so the dot product is
        the cosine directly. An empty index, an empty query, or a query with
        no extractable features returns an empty list rather than raising:
        a user typing punctuation into a search box is not an error condition.
        """
        if limit < 0:
            raise ValueError(f"limit must be >= 0, got {limit}")
        if limit == 0 or len(self._ids) == 0:
            return []
        query_vec = np.asarray(
            self._backend.embed([query_text]), dtype=np.float32
        ).reshape(-1)
        if query_vec.shape[0] != self._matrix.shape[1]:
            raise ValueError(
                f"query vector dim {query_vec.shape[0]} does not match index "
                f"dim {self._matrix.shape[1]}"
            )
        if not query_vec.any():
            return []
        scores = self._matrix @ query_vec
        # Stable sort over negated scores: descending by score, and because
        # rows are held in ascending id order, ties resolve by event id.
        order = np.argsort(-scores, kind="stable")
        out: list[tuple[str, float]] = []
        for i in order:
            score = float(scores[i])
            if score <= _MIN_COSINE:
                break  # scores are descending; nothing later can qualify
            out.append((self._ids[i], score))
            if len(out) >= limit:
                break
        return out

    # -- persistence ---------------------------------------------------

    def save(self, path: Path | str) -> None:
        """Write the index to ``path`` (.npz) plus a ``.meta.json`` sidecar."""
        path = _normalize_index_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Event ids go in as a fixed-width unicode array, never dtype=object.
        # An object array can only be read back with allow_pickle=True, which
        # would make loading an index file equivalent to executing it. A tool
        # that holds someone's entire private archive does not get to have an
        # arbitrary-code-execution path in its file loader.
        np.savez(
            path,
            matrix=self._matrix,
            ids=np.array(self._ids, dtype=np.str_),
            format_version=np.array(INDEX_FORMAT_VERSION, dtype=np.int64),
        )
        meta = {
            "format_version": INDEX_FORMAT_VERSION,
            "backend_name": self._backend.name,
            "backend_dim": int(self._backend.dim),
            "backend_deterministic": bool(self._backend.deterministic),
            "event_count": len(self._ids),
        }
        ngram_range = getattr(self._backend, "ngram_range", None)
        if ngram_range is not None:
            meta["backend_ngram_range"] = [int(ngram_range[0]), int(ngram_range[1])]
        meta_file = _meta_path(path)
        meta_file.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        _chmod_600(path)
        _chmod_600(meta_file)

    @classmethod
    def load(cls, path: Path | str, backend: EmbeddingBackend) -> "VectorIndex":
        """Load an index, refusing a backend that did not write it.

        Silently searching an index built by a different embedder would return
        plausible-looking nonsense -- vectors from two different spaces
        compared as if they were the same. That must be an error, not a
        degraded mode.
        """
        path = _normalize_index_path(path)
        meta_file = _meta_path(path)
        if not path.exists():
            raise FileNotFoundError(f"vector index not found: {path}")
        if not meta_file.exists():
            raise FileNotFoundError(
                f"vector index metadata not found: {meta_file} "
                f"(expected alongside {path.name})"
            )
        meta = json.loads(meta_file.read_text())
        stored_version = int(meta.get("format_version", -1))
        if stored_version != INDEX_FORMAT_VERSION:
            raise ValueError(
                f"vector index at {path} has format version {stored_version}; "
                f"this build reads version {INDEX_FORMAT_VERSION}. Rebuild it."
            )
        stored_name = str(meta.get("backend_name", ""))
        if stored_name != backend.name:
            raise ValueError(
                f"vector index at {path} was built by embedding backend "
                f"{stored_name!r}, but {backend.name!r} was supplied. Vectors "
                "from different backends are not comparable; rebuild the "
                "index with the backend you intend to search with."
            )
        stored_dim = int(meta.get("backend_dim", -1))
        if stored_dim != int(backend.dim):
            raise ValueError(
                f"vector index at {path} has dim {stored_dim}, backend "
                f"{backend.name!r} has dim {backend.dim}"
            )
        with np.load(path, allow_pickle=False) as data:
            stored_npz_version = int(data["format_version"])
            if stored_npz_version != INDEX_FORMAT_VERSION:
                raise ValueError(
                    f"vector index at {path} records format version "
                    f"{stored_npz_version} internally but "
                    f"{stored_version} in {meta_file.name}; the pair does not "
                    "belong together. Rebuild the index."
                )
            matrix = np.asarray(data["matrix"], dtype=np.float32)
            ids = tuple(str(x) for x in data["ids"].tolist())
        if matrix.shape[0] != len(ids):
            raise ValueError(
                f"vector index at {path} is corrupt: {matrix.shape[0]} rows "
                f"for {len(ids)} event ids"
            )
        if matrix.shape[0] and matrix.shape[1] != stored_dim:
            raise ValueError(
                f"vector index at {path} is corrupt: row width "
                f"{matrix.shape[1]} does not match recorded dim {stored_dim}"
            )
        index = cls(backend)
        index._ids = ids
        index._matrix = (
            matrix if matrix.shape[0] else
            np.zeros((0, backend.dim), dtype=np.float32)
        )
        return index


def build_index(
    backend: EmbeddingBackend, events: Iterable[Event]
) -> VectorIndex:
    """Convenience: construct and build in one call."""
    index = VectorIndex(backend)
    index.build(events)
    return index
