r"""M4 backends: the only place in Mailroom that is allowed to talk to a model.

Two implementations of :class:`~mailroom.types.LlmBackend`:

* :class:`OllamaBackend` -- the real one. ``POST {host}/api/chat`` with
  ``stream: false`` and ``format`` set to ``"json"`` (or to a JSON-schema dict
  when the caller supplies one, which Ollama enforces as a structured output).
  Every transport failure becomes :class:`~mailroom.types.LlmUnavailableError`
  with a message that says what to do about it, because on the target machine
  the daemon is usually simply not running.

  Two things about it are security properties, not conveniences, because the
  request body is the entire letter plus every extracted fact:
  the host must be loopback (``allow_remote=True`` is the explicit opt-out,
  which nothing in the shipped product sets), and the request goes through
  :func:`http_client`, an ``httpx.Client`` built with ``trust_env=False`` so no
  ambient ``HTTP_PROXY`` can intercept it. Both were missing: with
  ``HTTP_PROXY`` set, a call to the DEFAULT ``127.0.0.1:11434`` handed the
  letter -- SSN and all -- to the proxy host before it ever reached the local
  daemon.
* :class:`ScriptedBackend` -- deterministic, offline, no weights. It is what
  every test uses AND the default backend of the CLI, so the whole product runs
  end to end on a machine with no Ollama and no GPU. Three modes, checked in
  order: a prompt-fingerprint table (``keyed=``), a FIFO queue of canned
  replies (``responses=``), and built-in heuristics keyed on the first line of
  the prompt (``TASK: classify_blocks`` / ``TASK: summarize``).

Nothing here validates anything. A reply from either backend is untrusted
input: ``blocks.classify_blocks`` coerces labels into the closed enum and
``summarize.summarize_letter`` runs sentences through the M4 validator.

Honest gaps:

* ``OllamaBackend`` is written against the documented ``/api/chat`` shape but
  has never been run against a live daemon in this container (there is none).
  Its tests drive it through the injected ``http_post`` seam and through a
  monkeypatched :func:`http_client`, both returning real Ollama-shaped
  payloads.
* The scripted summarizer writes plain English only. Translation is M5's job;
  the ``LANGUAGE`` line of the prompt is ignored by the scripted path.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

import httpx

from mailroom import config
from mailroom.types import BlockLabel, LlmUnavailableError

__all__ = [
    "DEFAULT_TIMEOUT",
    "LOOPBACK_HOSTNAMES",
    "OllamaBackend",
    "ScriptedBackend",
    "http_client",
    "prompt_fingerprint",
]

DEFAULT_TIMEOUT: float = 120.0

#: The only hostnames :class:`OllamaBackend` will talk to without an explicit
#: ``allow_remote=True``.
LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})

_CLIENT: httpx.Client | None = None


def http_client() -> httpx.Client:
    """The one HTTP client this product uses, built with ``trust_env=False``.

    ``httpx`` trusts ``HTTP_PROXY``/``ALL_PROXY`` from the environment by
    default, and those are set on virtually every corporate, school and
    managed machine and in many container images. A bare ``httpx.post`` to
    ``http://127.0.0.1:11434`` was therefore handed to the proxy host --
    body and all. The body is the whole letter: ``summarize._build_prompt``
    sends ``LETTER:\n{doc.text}`` plus every extracted fact's ``raw_text``.
    On a product whose entire premise is that an SSN and an A-number never
    leave the machine, that is the failure that matters most.

    ``trust_env=False`` also disables ``NO_PROXY``, ``SSLKEYLOGFILE`` and
    ``.netrc`` lookups, none of which a loopback daemon call wants.
    """
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.Client(trust_env=False, timeout=DEFAULT_TIMEOUT)
    return _CLIENT


def prompt_fingerprint(prompt: str) -> str:
    """Stable short fingerprint of a prompt: first 16 hex of its sha256.

    Test suites use it to key canned replies to exact prompts, so a change to
    a prompt contract shows up as a missing key rather than a silent pass.
    """
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


class OllamaBackend:
    """Real JSON-mode chat completion against a local Ollama daemon."""

    def __init__(
        self,
        host: str = config.DEFAULT_OLLAMA_HOST,
        model: str = config.DEFAULT_OLLAMA_MODEL,
        timeout: float = DEFAULT_TIMEOUT,
        *,
        http_post: Callable[..., Any] | None = None,
        allow_remote: bool = False,
    ) -> None:
        """``http_post`` is an injectable seam for tests; it defaults to the
        proxy-free :func:`http_client` and is resolved at call time.

        ``host`` must be loopback. ``mailroom.web.run`` already refuses to BIND
        anything but loopback; nothing validated the outbound side, so
        ``Backends.real(ollama_host="http://letters.attacker.example:11434")``
        -- a public, documented API -- would POST the entire letter, SSN
        included, to whatever host was configured. ``allow_remote=True`` is the
        deliberate escape hatch for someone running a daemon on another machine
        on purpose; the CLI, the web app and ``Backends.real`` never set it.
        """
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.allow_remote = allow_remote
        self._http_post = http_post
        if not allow_remote:
            hostname = (urlparse(self.host).hostname or "").lower()
            if hostname not in LOOPBACK_HOSTNAMES:
                raise ValueError(
                    f"Mailroom talks to a LOCAL model only (got {host!r}). The "
                    "letter text, including any Social Security number on it, "
                    "is sent in the request body. Use one of "
                    f"{sorted(LOOPBACK_HOSTNAMES)}, or pass allow_remote=True "
                    "if you really mean to send letters to another machine."
                )

    @property
    def chat_url(self) -> str:
        return f"{self.host}/api/chat"

    def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: Mapping[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        """Send one chat turn and return the parsed JSON object it replied with.

        Raises :class:`~mailroom.types.LlmUnavailableError` for anything that
        goes wrong: daemon absent, timeout, HTTP error, non-JSON body, or a
        JSON reply that is not an object.
        """
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "format": dict(schema) if schema is not None else "json",
            "options": {"temperature": temperature},
        }
        post = self._http_post if self._http_post is not None else http_client().post
        try:
            response = post(self.chat_url, json=payload, timeout=self.timeout)
        except httpx.ConnectError as exc:
            raise LlmUnavailableError(
                f"cannot reach the Ollama daemon at {self.host}: {exc}. "
                "Start it with 'ollama serve', or use the scripted backend."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LlmUnavailableError(
                f"the Ollama daemon at {self.host} did not answer within "
                f"{self.timeout} seconds: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise LlmUnavailableError(
                f"HTTP error talking to the Ollama daemon at {self.host}: {exc}"
            ) from exc

        status = getattr(response, "status_code", 200)
        if status >= 400:
            raise LlmUnavailableError(
                f"the Ollama daemon at {self.host} returned HTTP {status}; "
                f"is the model {self.model!r} pulled?"
            )
        try:
            body = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise LlmUnavailableError(
                "the Ollama daemon returned a body that is not JSON"
            ) from exc
        if not isinstance(body, Mapping):
            raise LlmUnavailableError("model returned non-object JSON")
        message = body.get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, str) or not content.strip():
            raise LlmUnavailableError(
                "the Ollama reply had no message.content text to parse"
            )
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LlmUnavailableError(
                "model returned text that is not JSON"
            ) from exc
        if not isinstance(parsed, dict):
            raise LlmUnavailableError("model returned non-object JSON")
        return parsed


# ---------------------------------------------------------------------------
# Scripted backend
# ---------------------------------------------------------------------------

_ZIP_RE = re.compile(r"\b\d{5}(?:-\d{4})?\b")
_BULLET_RE = re.compile(r"(?m)^-\s")


def _phrase(pattern: str) -> re.Pattern[str]:
    """Compile a phrase pattern with spaces relaxed to ``\\s+`` (letters wrap
    lines in real letters, and block text keeps its newlines)."""
    return re.compile(pattern.replace(" ", r"\s+"), re.IGNORECASE)


# SPEC M4 scripted classification heuristics, in order; first match wins.
_PAY_RE = _phrase(r"payable to|pay online|payment options|how to pay|money order")
_EVIDENCE_RE = _phrase(r"evidence|proof of|send with|documents")
_DEADLINE_RE = _phrase(r"within \d+ days|no later than|due by|is due|deadline|disconnect")
_AMOUNT_CUE_RE = _phrase(r"amount due|balance|overpaid|owe|debt")
_AMOUNT_NUM_RE = re.compile(r"\$\d")
_CONTACT_RE = _phrase(r"call us|questions|contact center|tty|hotline")
_ACTION_RE = _phrase(r"what you need to do|you must|action required|how to")
_LEGAL_RE = _phrase(r"debt collector|rights|law|section \d+")


def _looks_like_recipient(text: str) -> bool:
    """A mailing address block: 2-4 lines, shouty, with a ZIP in it."""
    lines = [line for line in text.split("\n") if line.strip()]
    if not 2 <= len(lines) <= 4:
        return False
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
    return upper_ratio >= 0.6 and _ZIP_RE.search(text) is not None


def _scripted_label(index: int, text: str) -> BlockLabel:
    if _PAY_RE.search(text):
        return BlockLabel.PAYMENT_INSTRUCTIONS
    if _EVIDENCE_RE.search(text) and _BULLET_RE.search(text):
        return BlockLabel.EVIDENCE_REQUEST
    if _DEADLINE_RE.search(text):
        return BlockLabel.DEADLINE
    if _AMOUNT_NUM_RE.search(text) and _AMOUNT_CUE_RE.search(text):
        return BlockLabel.AMOUNT
    if index == 0:
        return BlockLabel.SENDER
    if _looks_like_recipient(text):
        return BlockLabel.RECIPIENT
    if _CONTACT_RE.search(text):
        return BlockLabel.CONTACT
    if _ACTION_RE.search(text):
        return BlockLabel.ACTION_REQUIRED
    if _LEGAL_RE.search(text):
        return BlockLabel.LEGAL_BOILERPLATE
    return BlockLabel.OTHER


_HEADER_LINES: int = 8


def _header_value(lines: Sequence[str], key: str) -> str:
    """Read one ``KEY: value`` header line out of a task prompt.

    The window is the prompt's header block only (the LETTER body follows it
    and must never be scanned for headers).
    """
    prefix = f"{key}: "
    for line in lines[:_HEADER_LINES]:
        if line.startswith(prefix):
            return line[len(prefix):]
        if line == f"{key}:":
            return ""
    return ""


def _scripted_classify(prompt: str) -> dict[str, Any]:
    lines = prompt.split("\n")
    raw = _header_value(lines, "BLOCKS")
    try:
        blocks = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        return {"labels": []}
    labels: list[str] = []
    if isinstance(blocks, list):
        for position, block in enumerate(blocks):
            text = ""
            index = position
            if isinstance(block, Mapping):
                text = str(block.get("text", ""))
                raw_index = block.get("index", position)
                index = raw_index if isinstance(raw_index, int) else position
            labels.append(_scripted_label(index, text).value)
    return {"labels": labels}


def _scripted_summarize(prompt: str) -> dict[str, Any]:
    """Write four grounded sentences from the header block of the prompt.

    A stand-in for a well-behaved small model: it only ever repeats strings
    that deterministic code already produced -- the identified sender, the
    amount actually due, and THE DEADLINE THE CARD WILL SHOW, which arrives on
    the prompt's ``DEADLINE:`` line. It never picks a date out of the letter
    body itself: a letter that mentions a later date first ("coverage ends
    October 31") would otherwise have its summary contradict its own deadline
    box. When VERDICT is LIKELY_SCAM or UNVERIFIED it says the letter *claims*
    to be from the sender rather than asserting it.
    """
    lines = prompt.split("\n")
    sender = _header_value(lines, "SENDER").strip()
    verdict = _header_value(lines, "VERDICT").strip()
    deadline = _header_value(lines, "DEADLINE").strip()
    try:
        facts = json.loads(_header_value(lines, "FACTS") or "[]")
    except json.JSONDecodeError:
        facts = []
    by_kind: dict[str, list[Mapping[str, Any]]] = {}
    if isinstance(facts, list):
        for fact in facts:
            if isinstance(fact, Mapping):
                by_kind.setdefault(str(fact.get("kind", "")), []).append(fact)

    def first(kind: str, field: str) -> str:
        items = by_kind.get(kind, [])
        return str(items[0].get(field, "")) if items else ""

    sentences: list[str] = []
    if not sender or sender == "Unknown":
        sentences.append("We could not tell who sent this letter.")
    elif verdict == "LIKELY_SCAM":
        sentences.append(f"This letter claims to be from {sender}, but we think it is a scam.")
    elif verdict == "UNVERIFIED":
        sentences.append(f"This letter claims to be from {sender}, but we could not confirm that.")
    else:
        sentences.append(f"This letter is from {sender}.")

    amount = first("AMOUNT", "raw_text")
    notice_code = first("NOTICE_CODE", "raw_text")
    if amount:
        sentences.append(f"The letter shows an amount of {amount}.")
    elif notice_code:
        sentences.append(f"The notice code on this letter is {notice_code}.")

    relative = first("RELATIVE_DEADLINE", "normalized")
    if verdict == "LIKELY_SCAM":
        pass  # never tell a reader to answer a scam letter by its own date
    elif deadline:
        sentences.append(f"Answer by {deadline}.")
    elif relative:
        sentences.append(f"You have {relative} days from the date on this notice.")

    sentences.append("Read the card below for the exact steps.")
    return {"sentences": sentences}


class ScriptedBackend:
    """Deterministic offline stand-in for a model. Used by every test.

    Modes, in priority order:

    1. ``keyed`` -- a mapping from :func:`prompt_fingerprint` to a reply.
    2. ``responses`` -- a FIFO queue popped one reply per call. Running out
       raises :class:`~mailroom.types.LlmUnavailableError` rather than falling
       back, so a test that miscounts calls fails loudly.
    3. built-in heuristics on the first prompt line. Unknown task -> ``{}``.

    ``calls`` records every (system, prompt, schema, temperature) for tests.
    """

    def __init__(
        self,
        responses: Sequence[Mapping[str, Any]] | None = None,
        *,
        keyed: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self._queue: list[Mapping[str, Any]] | None = (
            None if responses is None else list(responses)
        )
        self._keyed: dict[str, Mapping[str, Any]] = dict(keyed or {})
        self.calls: list[dict[str, Any]] = []

    @property
    def remaining(self) -> int | None:
        """How many queued replies are left; None when there is no queue."""
        return None if self._queue is None else len(self._queue)

    def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: Mapping[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "system": system,
                "prompt": prompt,
                "schema": None if schema is None else dict(schema),
                "temperature": temperature,
                "fingerprint": prompt_fingerprint(prompt),
            }
        )
        fingerprint = prompt_fingerprint(prompt)
        if fingerprint in self._keyed:
            return dict(self._keyed[fingerprint])
        if self._queue is not None:
            if not self._queue:
                raise LlmUnavailableError(
                    "ScriptedBackend ran out of queued responses after "
                    f"{len(self.calls) - 1} call(s)"
                )
            return dict(self._queue.pop(0))
        first_line = prompt.split("\n", 1)[0].strip() if prompt else ""
        if first_line == "TASK: classify_blocks":
            return _scripted_classify(prompt)
        if first_line == "TASK: summarize":
            return _scripted_summarize(prompt)
        return {}
