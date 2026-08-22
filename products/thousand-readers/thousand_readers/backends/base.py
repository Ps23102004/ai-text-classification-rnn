"""Shared backend errors.

Every backend failure that a caller can act on -- a missing Ollama server, a
model that will not produce parseable JSON, a transport timeout -- surfaces as
``BackendError``. M4's runner catches it, keeps the cache it has already
written, and tells the user that ``resume`` will continue. Nothing here
swallows an error or substitutes a fallback score: a read that did not happen
must never look like a read that happened.
"""
from __future__ import annotations


class BackendError(RuntimeError):
    """A backend could not produce a valid result.

    Raised for transport failures (connection refused, timeout), protocol
    failures (non-JSON or schema-violating replies after all retries) and
    configuration mismatches (a variant whose ablated sentence does not exist
    in the simulator's ground truth). The message always names enough context
    to act on: the url and attempt count for network failures, the offending
    index or key otherwise.
    """
