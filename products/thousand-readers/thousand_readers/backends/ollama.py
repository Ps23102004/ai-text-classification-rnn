"""The real model seam: Ollama ``/api/chat`` with structured JSON output.

This is the only place in the product that talks to a language model about a
document. Three things about it are deliberate.

PERSONA PREAMBLE FIRST, DOCUMENT LAST
-------------------------------------
Every request for a given persona sends byte-identical content up to the
variant text: ``messages[0]`` is the persona's rendered ``system_prompt``
unchanged, then the user message opens with the fixed rubric instructions
(identical across every read in the entire run) and closes with
``"DOCUMENT:\\n" + variant.text``. The shared prefix is therefore as long as it
can possibly be, and a server with prefix caching re-uses it for all
``6 + 25 * 2`` reads a persona performs. That ordering is what makes the honest
grid affordable: ~1,800 reads where only the last few hundred tokens differ.
M4's scheduler cooperates by keeping each persona's reads contiguous.

STRUCTURED OUTPUT, NOT PARSING PROSE
------------------------------------
``format`` carries a JSON schema for the rubric object, so Ollama constrains
decoding to valid JSON with the right keys and integer ranges. A reply that is
still unparseable or schema-violating is retried with the SAME seed (a
different sample of the same distribution), and after ``max_retries`` retries
it raises ``BackendError``. It never falls back to a default score. A read that
did not happen must not enter the panel looking like a read that happened --
that single rule is the difference between a measurement and a decoration.

NO NETWORK IN TESTS
-------------------
``transport`` is injectable: ``transport(url, payload_dict) -> response_dict``.
The default implementation is ``urllib.request`` with the configured timeout.
The test suite passes a fake and asserts on the captured payloads, so the shape
of the real request is verified without a server, and the suite stays offline
and deterministic.
"""
from __future__ import annotations

import json
import time
import urllib.request
from typing import Any, Callable, Sequence, TypeVar

from thousand_readers.backends.base import BackendError
from thousand_readers.types import (
    DocumentVariant,
    Persona,
    Read,
    ReadKey,
    Rubric,
)

__all__ = ["OllamaBackend", "build_rubric_instructions", "rubric_json_schema"]

#: Field the model writes its single biggest objection into.
OBJECTION_KEY: str = "objection"

_T = TypeVar("_T")


def rubric_json_schema(rubric: Rubric) -> dict[str, Any]:
    """JSON schema for one rubric response, for Ollama's ``format`` field."""
    properties: dict[str, Any] = {}
    for item in rubric.items:
        properties[item.key] = {
            "type": "integer",
            "minimum": item.scale_min,
            "maximum": item.scale_max,
        }
    properties[OBJECTION_KEY] = {"type": "string"}
    return {
        "type": "object",
        "properties": properties,
        "required": [*rubric.item_keys, OBJECTION_KEY],
    }


def build_rubric_instructions(rubric: Rubric) -> str:
    """The fixed instruction block, identical for every read in a run.

    Identical is the operative word: it sits between the persona preamble and
    the document, so any per-read variation here would break the shared prefix
    for the whole panel, not just for one persona.
    """
    lines = [
        "You have just finished reading the document below, once, at your normal pace.",
        "Rate it on each item using the whole scale. Answer as the reader described above,",
        "judging only what is on the page.",
        "",
        "ITEMS:",
    ]
    for item in rubric.items:
        anchors = "; ".join(f"{point} = {text}" for point, text in item.anchors)
        lines.append(
            f"- {item.key} ({item.scale_min}-{item.scale_max}): {item.question} Anchors: {anchors}."
        )
    keys = ", ".join(f'"{k}": <integer>' for k in rubric.item_keys)
    lines.extend(
        [
            "",
            "Then state the single biggest objection you had, in ONE sentence, in your own",
            'words. If nothing much bothered you, say so plainly.',
            "",
            "Reply with strict JSON and nothing else:",
            f'{{{keys}, "{OBJECTION_KEY}": "<one sentence>"}}',
            "",
        ]
    )
    return "\n".join(lines)


def build_user_block(rubric: Rubric, variant: DocumentVariant) -> str:
    """Rubric instructions first, document LAST -- maximal shared prefix."""
    return f"{build_rubric_instructions(rubric)}\nDOCUMENT:\n{variant.text}"


def _default_transport(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 (fixed scheme)
        raw = response.read().decode("utf-8")
    return dict(json.loads(raw))


class OllamaBackend:
    """``types.LlmBackend`` backed by a local Ollama server."""

    def __init__(
        self,
        model: str,
        host: str = "http://localhost:11434",
        timeout_s: float = 120.0,
        temperature: float = 0.7,
        max_retries: int = 2,
        transport: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        if not model:
            raise ValueError("model must be non-empty")
        if max_retries < 0:
            raise ValueError(f"max_retries must be >= 0, got {max_retries}")
        if timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0, got {timeout_s}")
        self.model = model
        self.host = host.rstrip("/")
        self.timeout_s = float(timeout_s)
        self.temperature = float(temperature)
        self.max_retries = int(max_retries)
        self._transport = transport
        self._name = f"ollama:{model}"

    @property
    def name(self) -> str:
        return self._name

    @property
    def chat_url(self) -> str:
        return f"{self.host}/api/chat"

    # -- transport ---------------------------------------------------------

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._transport is not None:
            return self._transport(self.chat_url, payload)
        return _default_transport(self.chat_url, payload, self.timeout_s)

    def _chat_with_retries(
        self, payload: dict[str, Any], parse: Callable[[str, float], _T], what: str
    ) -> _T:
        """POST, parse, retry the whole thing on any failure, then raise.

        Transport failures and protocol failures are retried identically: both
        mean "the server did not give us a usable answer". The seed is held
        fixed across retries, so a retry is a fresh sample of the same
        distribution rather than a different measurement. After
        ``max_retries`` retries this raises ``BackendError`` -- it never
        substitutes a default, because a read that did not happen must not
        enter the panel looking like one that did.
        """
        attempts = self.max_retries + 1
        last_error: Exception | None = None
        for _attempt in range(attempts):
            started = time.perf_counter()
            try:
                response = self._post(payload)
                latency = time.perf_counter() - started
                if not isinstance(response, dict):
                    raise BackendError(
                        f"transport returned {type(response).__name__}, not a dict"
                    )
                return parse(self._content(response), latency)
            except Exception as exc:  # transport or protocol; both are retryable
                last_error = exc
        raise BackendError(
            f"{what}: {self.chat_url} failed after {attempts} attempt(s) "
            f"({type(last_error).__name__}: {last_error}). "
            "Is Ollama running (`ollama serve`) and is the model pulled "
            f"(`ollama pull {self.model}`)?"
        ) from last_error

    @staticmethod
    def _content(response: dict[str, Any]) -> str:
        message = response.get("message")
        if not isinstance(message, dict):
            raise BackendError(f"ollama response had no message object: {sorted(response)}")
        content = message.get("content")
        if not isinstance(content, str):
            raise BackendError("ollama response message had no string content")
        return content

    # -- reads -------------------------------------------------------------

    def build_payload(
        self, persona: Persona, variant: DocumentVariant, rubric: Rubric, seed: int
    ) -> dict[str, Any]:
        """The exact request body. Public so tests can assert on prompt order."""
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": persona.system_prompt},
                {"role": "user", "content": build_user_block(rubric, variant)},
            ],
            "stream": False,
            "format": rubric_json_schema(rubric),
            "options": {
                "temperature": self.temperature,
                "seed": seed,
                "num_predict": 220,
            },
        }

    def _parse_read(
        self, content: str, rubric: Rubric, key: ReadKey, seed: int, latency_s: float
    ) -> Read:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise BackendError(f"read {key.as_string()}: reply was not JSON ({exc})") from exc
        if not isinstance(parsed, dict):
            raise BackendError(
                f"read {key.as_string()}: reply JSON was {type(parsed).__name__}, expected an object"
            )
        scores: dict[str, int] = {}
        for item in rubric.items:
            if item.key not in parsed:
                raise BackendError(f"read {key.as_string()}: reply is missing rubric item {item.key!r}")
            raw = parsed[item.key]
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise BackendError(
                    f"read {key.as_string()}: rubric item {item.key!r} was {raw!r}, not a number"
                )
            scores[item.key] = item.clamp(float(raw))
        objection = parsed.get(OBJECTION_KEY, "")
        if not isinstance(objection, str):
            raise BackendError(
                f"read {key.as_string()}: {OBJECTION_KEY!r} was {type(objection).__name__}, not a string"
            )
        return Read(
            key=key,
            scores=scores,
            objection=objection.strip(),
            seed=seed,
            model=self.name,
            latency_s=latency_s,
        )

    def read(
        self,
        persona: Persona,
        variant: DocumentVariant,
        rubric: Rubric,
        key: ReadKey,
        seed: int,
    ) -> Read:
        payload = self.build_payload(persona, variant, rubric, seed)
        return self._chat_with_retries(
            payload,
            lambda content, latency: self._parse_read(content, rubric, key, seed, latency),
            f"read {key.as_string()}",
        )

    # -- cluster labeling --------------------------------------------------

    def label_objection_clusters(
        self, exemplar_groups: Sequence[Sequence[str]], seed: int
    ) -> list[str]:
        """ONE call for ALL clusters -- the run's only auxiliary model call.

        Labels are model-proposed and are marked as such wherever they surface;
        nothing downstream treats them as measurements.
        """
        groups = [list(g) for g in exemplar_groups]
        if not groups:
            return []

        lines = [
            "Below are groups of objections that readers raised about one document.",
            "Each group has already been clustered; you are only naming the groups.",
            "Give each group a label of at most six words describing what the objection is about.",
            "Reply with strict JSON: an array of labels, one per group, in order.",
            "",
        ]
        for i, group in enumerate(groups, start=1):
            lines.append(f"GROUP {i}:")
            for text in group:
                lines.append(f"- {text}")
            lines.append("")
        prompt = "\n".join(lines)

        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": {"type": "array", "items": {"type": "string"}},
            "options": {"temperature": self.temperature, "seed": seed, "num_predict": 200},
        }

        return self._chat_with_retries(
            payload,
            lambda content, _latency: self._parse_labels(content, len(groups)),
            "cluster labeling",
        )

    @staticmethod
    def _parse_labels(content: str, n_groups: int) -> list[str]:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise BackendError(f"cluster labeling: reply was not JSON ({exc})") from exc
        if isinstance(parsed, dict):
            for candidate in ("labels", "clusters", "names"):
                if candidate in parsed:
                    parsed = parsed[candidate]
                    break
        if not isinstance(parsed, list):
            raise BackendError(
                f"cluster labeling: reply JSON was {type(parsed).__name__}, expected an array"
            )
        if len(parsed) != n_groups:
            raise BackendError(
                f"cluster labeling: reply had {len(parsed)} labels for {n_groups} groups"
            )
        labels: list[str] = []
        for raw in parsed:
            if not isinstance(raw, str) or not raw.strip():
                raise BackendError(f"cluster labeling: label {raw!r} is not a non-empty string")
            # Six words is the instruction; enforcing it keeps one chatty reply
            # from blowing up the report layout.
            labels.append(" ".join(raw.strip().split()[:6]))
        return labels
