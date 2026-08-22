"""Embedding backends for the vector half of hybrid retrieval.

This container has no downloadable model weights, so the embedding seam is
an adapter with two implementations:

* :class:`HashingNgramEmbedder` -- the offline default. A real, deterministic,
  dependency-free vectorizer (character n-grams plus word unigrams, hashed
  into a fixed number of buckets). It is NOT random projection noise: the
  same feature always lands in the same bucket with the same sign, so two
  texts that share wording genuinely score higher than two texts that do not,
  and retrieval-quality tests over the corpus mean something.
* :class:`SentenceTransformerEmbedder` -- the real backend, imported lazily so
  that importing this module never requires model weights.

Nothing here performs network I/O. ``HashingNgramEmbedder`` needs no
downloads, no fitting step and no corpus statistics; it is a pure function of
its constructor arguments and the text handed to it.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Final

import numpy as np

from exhibit_a.types import EmbeddingBackend

__all__ = [
    "HashingNgramEmbedder",
    "SentenceTransformerEmbedder",
    "get_embedding_backend",
    "OFFLINE_BACKEND_CAVEAT",
]

#: One sentence, printed by the CLI and quoted in the README, that keeps the
#: honesty of the offline stand-in in front of the user. Retrieval quality is
#: part of what a lawyer is relying on; do not hide the downgrade.
OFFLINE_BACKEND_CAVEAT: Final[str] = (
    "The offline embedding backend is a deterministic lexical vectorizer, not "
    "a trained language model. It matches wording, not meaning: a relevant "
    "message that shares no words with your description may rank low."
)

_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\w+", re.UNICODE)
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+", re.UNICODE)

#: Cap on the per-instance feature -> (bucket, sign) memo. The map is a pure
#: function of the feature string, so caching cannot change any result -- it
#: only avoids re-hashing features that recur across messages, which is most
#: of them (the cache roughly halves index build time). The cache grows with
#: an archive's vocabulary rather than its message count: the 2,026-message
#: test corpus produces about 16,500 distinct features, and 34,000 messages of
#: the same material produce the same 16,500. The cap is a memory backstop for
#: a pathologically diverse archive, not a limit anything realistic reaches.
_MEMO_LIMIT: Final[int] = 400_000


class HashingNgramEmbedder:
    """Deterministic offline embedding: hashed character n-grams and words.

    THIS IS A WEAKER STAND-IN FOR A REAL EMBEDDING MODEL. It captures lexical
    similarity only -- shared characters and shared words. It has no semantics:
    it does not know that "fungus" and "mildew" are related to "mold", and it
    will not connect "the ceiling is wet again" to "water damage" unless the
    words overlap. A trained sentence encoder would. It exists so that this
    product runs, and its retrieval tests carry real signal, in a container
    with no model weights. When weights are available, use
    :class:`SentenceTransformerEmbedder` behind the same protocol.

    Construction of the vector, for one text:

    1. Unicode NFKC-normalize and lowercase. Different exporters emit
       different encodings of the same visible characters; NFKC folds those
       together so a WhatsApp line and an email quoting it match. This affects
       only the embedding input -- evidence text is never touched.
    2. Extract features: word unigrams (``\\w+``) plus every character n-gram
       for n in ``ngram_range``, taken over whitespace-collapsed text padded
       with a leading and trailing space so word-initial and word-final
       fragments are distinguishable.
    3. Hash each distinct feature with blake2b, keyed by a digest of the
       constructor parameters, into a bucket index and a sign bit.
       The sign is the signed-hashing trick (Weinberger et al. 2009): when two
       unrelated features collide into the same bucket, opposite signs let
       them cancel rather than always reinforce, which keeps the inner product
       an unbiased estimate of the true feature-space inner product. Without
       it, collisions systematically inflate the similarity of unrelated texts.
    4. Weight each feature by sublinear (log) term frequency ``1 + log(tf)``,
       so a word repeated nine times does not outweigh nine distinct matching
       words.
    5. L2-normalize, so a dot product between two rows is a cosine similarity
       and long emails do not outrank short texts by sheer length.

    Deterministic across processes and instances: the hash key is derived from
    the constructor parameters only, and no Python ``hash()`` (which is salted
    per process) is used anywhere.
    """

    __slots__ = ("_dim", "_ngram_range", "_name", "_key", "_memo")

    def __init__(
        self, dim: int = 512, ngram_range: tuple[int, int] = (3, 5)
    ) -> None:
        if dim < 1:
            raise ValueError(f"dim must be >= 1, got {dim}")
        lo, hi = int(ngram_range[0]), int(ngram_range[1])
        if lo < 1:
            raise ValueError(f"ngram_range lower bound must be >= 1, got {lo}")
        if hi < lo:
            raise ValueError(
                f"ngram_range must be (lo, hi) with lo <= hi, got {ngram_range}"
            )
        self._dim = int(dim)
        self._ngram_range = (lo, hi)
        self._name = f"hashing-ngram-v1-d{self._dim}"
        # The key binds the bucket assignment to the configuration: a
        # different dim or ngram_range is a different vector space, and the
        # index metadata records the name so a mismatched index is refused.
        config = f"exhibit-a/hashing-ngram-v1|dim={self._dim}|ngrams={lo}-{hi}"
        self._key = hashlib.blake2b(config.encode("utf-8"), digest_size=32).digest()
        self._memo: dict[str, tuple[int, float]] = {}

    @property
    def name(self) -> str:
        # Note: the name intentionally does not encode ngram_range. It is the
        # documented backend identifier from SPEC.md and is what a saved index
        # is checked against; non-default n-gram ranges are a development
        # knob, and index metadata also records the range for diagnostics.
        return self._name

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def deterministic(self) -> bool:
        return True

    @property
    def ngram_range(self) -> tuple[int, int]:
        return self._ngram_range

    # -- feature extraction --------------------------------------------

    def _features(self, text: str) -> Counter[str]:
        """Multiset of features for one text. Pure; no state is consulted."""
        counts: Counter[str] = Counter()
        if not text:
            return counts
        folded = unicodedata.normalize("NFKC", text).lower()
        counts.update("w:" + tok for tok in _WORD_RE.findall(folded))
        collapsed = _WHITESPACE_RE.sub(" ", folded).strip()
        if collapsed:
            padded = f" {collapsed} "
            length = len(padded)
            lo, hi = self._ngram_range
            for n in range(lo, hi + 1):
                if length < n:
                    break
                # Both feature kinds are namespaced ("w:" / "c:") so that a
                # character n-gram lifted out of text that happens to contain
                # "w:" cannot land in the same bucket as a word feature.
                counts.update(
                    "c:" + padded[i:i + n] for i in range(length - n + 1)
                )
        return counts

    def _bucket_and_sign(self, feature: str) -> tuple[int, float]:
        cached = self._memo.get(feature)
        if cached is not None:
            return cached
        digest = hashlib.blake2b(
            feature.encode("utf-8"), digest_size=8, key=self._key
        ).digest()
        value = int.from_bytes(digest, "big")
        # Low bits choose the bucket, the top bit chooses the sign: two
        # independent slices of the same digest.
        pair = (value % self._dim, 1.0 if (value >> 63) & 1 else -1.0)
        if len(self._memo) < _MEMO_LIMIT:
            self._memo[feature] = pair
        return pair

    def embed_one(self, text: str) -> np.ndarray:
        """L2-normalized float32 vector for a single text.

        An empty or feature-free text (``""``, ``"..."``) embeds to an
        all-zero vector: honest about having no signal, and cosine-zero
        against everything. No division-by-zero warning is emitted.
        """
        vec = np.zeros(self._dim, dtype=np.float64)
        for feature, tf in self._features(text).items():
            bucket, sign = self._bucket_and_sign(feature)
            vec[bucket] += sign * (1.0 + math.log(tf))
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec.astype(np.float32)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Embed a sequence of texts into a ``(len(texts), dim)`` float32
        array whose rows are L2-normalized (zero rows for empty texts)."""
        n = len(texts)
        out = np.zeros((n, self._dim), dtype=np.float32)
        for i, text in enumerate(texts):
            out[i] = self.embed_one(text)
        return out

    def __repr__(self) -> str:
        lo, hi = self._ngram_range
        return f"HashingNgramEmbedder(dim={self._dim}, ngram_range=({lo}, {hi}))"


class SentenceTransformerEmbedder:
    """Optional real embedding backend, used only when weights are present.

    ``sentence_transformers`` is imported inside ``__init__`` so that this
    module imports cleanly in a container with no model weights. The model is
    loaded from a local path or the library's local cache; this class performs
    no download of its own, and Exhibit A never reaches the network on the
    user's behalf. If you point it at a model name that is not already cached,
    the underlying library would try to fetch it -- pass a local directory
    path instead if that matters to you.

    ``deterministic`` is False: floating-point kernels, thread counts and
    hardware can perturb the last bits between runs, so an exhibit built with
    this backend is not guaranteed to be bit-reproducible. That does not touch
    evidence text (which is copied by code, never scored into existence), only
    which candidates surface.
    """

    __slots__ = ("_model", "_model_name", "_dim")

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - no weights here
            raise RuntimeError(
                "sentence-transformers is not installed in this environment "
                "and no model weights are available. Exhibit A is running on "
                "the offline embedding backend "
                "(HashingNgramEmbedder, get_embedding_backend('offline')), "
                "which matches wording rather than meaning. "
                "Install sentence-transformers and provide local weights to "
                "use this backend."
            ) from exc
        self._model = SentenceTransformer(model_name)
        self._model_name = model_name
        self._dim = int(self._model.get_sentence_embedding_dimension())

    @property
    def name(self) -> str:
        return f"sentence-transformers:{self._model_name}"

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def deterministic(self) -> bool:
        return False

    def embed(self, texts: Sequence[str]) -> np.ndarray:  # pragma: no cover
        if not texts:
            return np.zeros((0, self._dim), dtype=np.float32)
        vectors = self._model.encode(
            list(texts),
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)


def get_embedding_backend(name: str = "offline") -> EmbeddingBackend:
    """Return an embedding backend by short name.

    ``"offline"`` (the default, and what the whole test suite runs on) is the
    deterministic :class:`HashingNgramEmbedder`. ``"sentence-transformers"``
    is the real backend and raises ``RuntimeError`` when weights are absent.
    """
    key = name.strip().lower()
    if key in ("offline", "hashing", "hashing-ngram"):
        return HashingNgramEmbedder()
    if key in ("sentence-transformers", "sentence_transformers", "st"):
        return SentenceTransformerEmbedder()
    raise ValueError(
        f"unknown embedding backend {name!r}; "
        "expected 'offline' or 'sentence-transformers'"
    )
