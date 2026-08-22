"""Embedding backends for objection clustering (M6).

``HashingEmbedder`` is the default and the one the whole test suite runs on. It
is a deterministic character n-gram TF-IDF vectorizer in pure numpy -- NOT a
random projection of text. That distinction is the point: if objection vectors
were random, every clustering test would be measuring nothing, and "the panel's
objections form k coherent groups" would be an unfalsifiable claim. Character
n-grams (n = 3..5) put "the salary demands put me off" near "asking about
salary and vacation upfront" because they literally share the substrings
"sala", "alar", "lary", " sal" and so on, while keeping the vectorizer free of
model weights, downloads and network access.

Why character n-grams rather than word tokens: objections are one short
sentence each, written in the same register, and the signal that separates them
is a handful of content words that appear in several inflections ("desperate",
"desperation"). Character n-grams share substrings across those inflections
without a stemmer, and they degrade gracefully on typos and punctuation. The
cost is a larger nominal feature space, which the hashing trick bounds at
``dim`` columns.

Vector geometry
---------------
For one ``embed`` call over N texts:

* n-grams are taken over ``" " + text.lower() + " "`` (the padding makes word
  boundaries first-class features), for every n in [ngram_min, ngram_max];
* term frequency is ``1 + log(count)`` (sublinear: a word repeated five times
  is not five times the evidence);
* inverse document frequency is ``log((1 + N) / (1 + df)) + 1``, fitted on THIS
  batch only;
* the feature is hashed to a column with ``blake2b(ngram, digest_size=8)``:
  ``bucket = h % dim`` and the sign is taken from the next unused bit,
  ``(h // dim) & 1``. Signed hashing makes collisions cancel in expectation
  instead of always inflating a bucket;
* rows are L2-normalized, so a dot product between two rows is a cosine.
  Empty or whitespace-only texts get an exact zero row.

Vectors are comparable ONLY within a single ``embed`` call, because the IDF is
fitted on that batch. That is fine for the product: M6 embeds one batch of
objection texts per run and clusters inside it. No state is kept between calls,
which also means no train/serve skew to reason about.
"""
from __future__ import annotations

import hashlib
import json
import math
import urllib.error
import urllib.request
from collections import Counter
from typing import Any, Callable, Sequence

import numpy as np
import numpy.typing as npt

from thousand_readers.backends.base import BackendError

__all__ = ["HashingEmbedder", "OllamaEmbedder"]


def _char_ngrams(text: str, ngram_min: int, ngram_max: int) -> Counter[str]:
    """Counter of character n-grams over the space-padded, lowercased text."""
    padded = " " + text.lower() + " "
    counts: Counter[str] = Counter()
    length = len(padded)
    for n in range(ngram_min, ngram_max + 1):
        if length < n:
            continue
        for i in range(length - n + 1):
            counts[padded[i : i + n]] += 1
    return counts


def _hash_feature(ngram: str, dim: int) -> tuple[int, float]:
    """(bucket, sign) for one n-gram. Deterministic across processes."""
    digest = hashlib.blake2b(ngram.encode("utf-8"), digest_size=8).digest()
    h = int.from_bytes(digest, "big")
    bucket = h % dim
    # The next bit above the ones consumed by the modulo, so bucket and sign do
    # not covary.
    sign = 1.0 if ((h // dim) & 1) == 0 else -1.0
    return bucket, sign


class HashingEmbedder:
    """Deterministic offline char-n-gram TF-IDF vectorizer. Implements
    ``types.EmbeddingBackend``."""

    def __init__(self, dim: int = 512, ngram_min: int = 3, ngram_max: int = 5) -> None:
        if dim < 8:
            raise ValueError(f"dim must be >= 8, got {dim}")
        if ngram_min < 1 or ngram_max < ngram_min:
            raise ValueError(f"invalid n-gram range [{ngram_min}, {ngram_max}]")
        self.dim = int(dim)
        self.ngram_min = int(ngram_min)
        self.ngram_max = int(ngram_max)
        self._name = f"hashing-tfidf-char{self.ngram_min}{self.ngram_max}-d{self.dim}"

    @property
    def name(self) -> str:
        return self._name

    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float64]:
        """(n_texts, dim) float64 with L2-normalized rows; zero rows for blanks."""
        n = len(texts)
        out = np.zeros((n, self.dim), dtype=np.float64)
        if n == 0:
            return out

        per_text: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for t in texts:
            if not t or not t.strip():
                per_text.append(Counter())
                continue
            counts = _char_ngrams(t, self.ngram_min, self.ngram_max)
            per_text.append(counts)
            df.update(counts.keys())

        # IDF fitted on this batch; +1 smoothing on both sides keeps it positive
        # for a term present in every text.
        idf = {g: math.log((1.0 + n) / (1.0 + d)) + 1.0 for g, d in df.items()}

        feature_cache: dict[str, tuple[int, float]] = {}
        for i, counts in enumerate(per_text):
            if not counts:
                continue
            row = out[i]
            for gram, c in counts.items():
                bucket_sign = feature_cache.get(gram)
                if bucket_sign is None:
                    bucket_sign = _hash_feature(gram, self.dim)
                    feature_cache[gram] = bucket_sign
                bucket, sign = bucket_sign
                row[bucket] += sign * (1.0 + math.log(c)) * idf[gram]

        norms = np.linalg.norm(out, axis=1)
        nz = norms > 0.0
        out[nz] /= norms[nz, None]
        return out


def _default_transport(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 (fixed scheme)
        raw = response.read().decode("utf-8")
    return dict(json.loads(raw))


class OllamaEmbedder:
    """Optional real embedding backend (``/api/embed``). Implements
    ``types.EmbeddingBackend``.

    Not used by any test: the suite runs offline on ``HashingEmbedder``. The
    transport is injectable for the same reason it is on ``OllamaBackend`` --
    so that a shape test never needs a server.
    """

    def __init__(
        self,
        model: str = "nomic-embed-text",
        host: str = "http://localhost:11434",
        timeout_s: float = 60.0,
        transport: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        if not model:
            raise ValueError("model must be non-empty")
        self.model = model
        self.host = host.rstrip("/")
        self.timeout_s = float(timeout_s)
        self._transport = transport
        self._name = f"ollama-embed:{model}"

    @property
    def name(self) -> str:
        return self._name

    @property
    def url(self) -> str:
        return f"{self.host}/api/embed"

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._transport is not None:
            return self._transport(self.url, payload)
        try:
            return _default_transport(self.url, payload, self.timeout_s)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError) as exc:
            raise BackendError(
                f"embedding request to {self.url} failed ({type(exc).__name__}: {exc}). "
                "Is Ollama running and is the embedding model pulled?"
            ) from exc
        except json.JSONDecodeError as exc:
            raise BackendError(f"embedding response from {self.url} was not JSON: {exc}") from exc

    def embed(self, texts: Sequence[str]) -> npt.NDArray[np.float64]:
        n = len(texts)
        if n == 0:
            return np.zeros((0, 1), dtype=np.float64)

        # Blank texts are contractually zero rows; sending them to a server is
        # both wasteful and, for some models, an error.
        keep = [i for i, t in enumerate(texts) if t and t.strip()]
        if not keep:
            return np.zeros((n, 1), dtype=np.float64)

        payload = {"model": self.model, "input": [texts[i] for i in keep]}
        response = self._call(payload)
        vectors = response.get("embeddings")
        if vectors is None and "embedding" in response:
            vectors = [response["embedding"]]
        if not isinstance(vectors, list) or len(vectors) != len(keep):
            raise BackendError(
                f"embedding response from {self.url} had "
                f"{0 if not isinstance(vectors, list) else len(vectors)} vectors for {len(keep)} texts"
            )

        arr = np.asarray(vectors, dtype=np.float64)
        if arr.ndim != 2:
            raise BackendError(f"embedding response from {self.url} was not a 2-d array (shape {arr.shape})")

        out = np.zeros((n, arr.shape[1]), dtype=np.float64)
        out[keep] = arr
        norms = np.linalg.norm(out, axis=1)
        nz = norms > 0.0
        out[nz] /= norms[nz, None]
        return out
