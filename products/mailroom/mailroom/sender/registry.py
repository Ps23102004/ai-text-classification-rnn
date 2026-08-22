"""Loading and querying the bundled sender registry (``data/senders.json``).

This module holds no policy: it parses the registry strictly and provides the
small, deterministic string helpers that :mod:`mailroom.sender.identify` and
:mod:`mailroom.sender.scam` build on (host normalization, official-domain
membership, alias tokens, phone/ZIP normalization, homoglyph skeletons).

Registry data policy (why fields are empty)
-------------------------------------------
An *invented* registry fact is worse than a missing one, because the scam rules
are mismatch rules: they fire when nothing in the letter matches the registry.

* ``official_return_zips`` -- a wrong ZIP makes a GENUINE letter fire
  ``RETURN_ZIP_MISMATCH``. Only entries whose return ZIPs are verified carry
  them; every entry added by M2 ships an empty list, because P.O. box ZIPs for
  utilities, servicers, and collection agencies rotate per region and per
  lockbox and could not be confirmed.
* ``phone_numbers`` -- a wrong or incomplete list makes a genuine letter fire
  ``PHONE_MISMATCH`` (MEDIUM). Only nationally published customer-facing
  numbers are listed. This used to claim that such a mismatch "can only
  downgrade a letter from LIKELY_LEGITIMATE to UNVERIFIED, never to
  LIKELY_SCAM". That was false when it was written: two MEDIUM signals summed
  to exactly the LIKELY_SCAM threshold, so an unlisted county phone number
  plus an unlisted county PO box was enough to put "LIKELY SCAM - DO NOT PAY"
  on a genuine Medicaid renewal notice. It is true NOW, and true by
  construction rather than by arithmetic: ``mailroom.sender.scam`` requires at
  least one CONTENT signal -- something the letter itself does -- before any
  verdict of LIKELY_SCAM, and registry-coverage mismatches are capped at
  UNVERIFIED no matter how many of them fire.
* ``official_domains`` -- these are listed generously (including each state's
  umbrella domain, e.g. ``ohio.gov``), because a MISSING official domain is what
  produces a false ``LOOKALIKE_DOMAIN`` (HIGH) on a real letter.

Known gap: the registry is US-only and covers roughly fifty senders. Any letter
from a sender outside it identifies as ``None``, which deliberately yields the
UNVERIFIED verdict rather than a guess.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable, Sequence

from mailroom import config
from mailroom.types import RegistryError, Sender

__all__ = [
    "load_registry",
    "normalize_host",
    "host_labels",
    "host_tokens",
    "host_tld",
    "brand_label",
    "is_official_domain",
    "official_owners",
    "alias_tokens",
    "alias_squashed",
    "digits_only",
    "normalize_phone",
    "zip_prefix_matches",
    "homoglyph_skeleton",
    "iter_official_domains",
    "ALIAS_TOKEN_STOPWORDS",
    "MIN_ALIAS_TOKEN_LENGTH",
    "RESTRICTED_TLDS",
]

# Registration under these is restricted and verified: .gov and .mil to US
# government bodies, .edu to accredited US institutions. A scammer cannot buy a
# host here, so a host under one is never treated as a look-alike. This is what
# protects every real agency and school that is NOT in our registry.
RESTRICTED_TLDS: frozenset[str] = frozenset({"gov", "mil", "edu"})

MIN_ALIAS_TOKEN_LENGTH: int = 3

# Alias tokens too generic to identify a brand. Without this list a real letter
# from an agency that is NOT in the registry (say "revenue.wi.gov" on a state
# tax notice) would collide with a registry alias token and fire a HIGH
# look-alike signal -- the worst failure this product can produce.
ALIAS_TOKEN_STOPWORDS: frozenset[str] = frozenset(
    {
        "access", "administration", "affairs", "agency", "aid", "america",
        "american", "and", "associates", "authority", "benefit", "benefits",
        "bill", "board", "border", "bridges", "bureau", "cal", "california",
        "capital", "care", "carolina", "center", "centers", "centre",
        "children", "circuit", "citizenship", "city", "clerk", "collection",
        "collections", "commission", "committee", "commonwealth", "community",
        "companies", "company", "compass", "corp", "corporation", "county",
        "court", "courts", "credit", "customs", "default", "department",
        "dept", "division", "edison", "education", "electric", "energy",
        "executive", "families", "family", "federal", "finance", "financial",
        "florida", "for", "funding", "gas", "general", "georgia", "global",
        "grid", "group", "health", "healthcare", "human", "illinois",
        "immigration", "inc", "inspection", "insurance", "internal", "light",
        "llc", "loan", "loans", "ltd", "management", "medi", "medical",
        "michigan", "motor", "national", "new", "north", "office",
        "outsourcing", "pacific", "pennsylvania", "postal", "power",
        "premium", "program", "protection", "recovery", "resolution",
        "revenue", "review", "security", "service", "services", "social",
        "solutions", "south", "southern", "state", "states", "student",
        "system", "systems", "texas", "the", "trade", "unified", "united",
        "usa", "vehicles", "veterans", "water", "york", "your",
    }
)

_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_NON_DIGIT_RE = re.compile(r"\D+")

# Homoglyph folding: characters a scammer swaps because they look identical in
# print. Applied to a domain label before comparing it to a registry brand.
_HOMOGLYPH_PAIRS: tuple[tuple[str, str], ...] = (
    ("rn", "m"),
    ("vv", "w"),
    ("cl", "d"),
    ("nn", "m"),
)
_HOMOGLYPH_CHARS: dict[str, str] = {
    "0": "o",
    "1": "l",
    "i": "l",
    "2": "z",
    "3": "e",
    "4": "a",
    "5": "s",
    "6": "g",
    "7": "t",
    "8": "b",
    "9": "g",
}


def load_registry(path: Path | None = None) -> list[Sender]:
    """Parse ``data/senders.json`` strictly into :class:`Sender` objects.

    Raises :class:`RegistryError` when the file is missing, is not JSON, has no
    ``senders`` list, contains a duplicate id, contains an entry that
    ``Sender.from_dict`` rejects, or contains an uncompilable letterhead regex.
    """
    registry_path = Path(path) if path is not None else config.REGISTRY_PATH
    try:
        raw = registry_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegistryError(f"cannot read sender registry {registry_path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RegistryError(f"sender registry {registry_path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RegistryError(f"sender registry {registry_path} must be a JSON object")
    entries = data.get("senders")
    if not isinstance(entries, list):
        raise RegistryError(f"sender registry {registry_path} has no 'senders' list")

    senders: list[Sender] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise RegistryError(f"sender registry {registry_path} has a non-object entry")
        sender = Sender.from_dict(entry)
        if not sender.id.strip():
            raise RegistryError("registry entry has an empty id")
        if sender.id in seen:
            raise RegistryError(f"duplicate sender id {sender.id!r} in {registry_path}")
        seen.add(sender.id)
        for pattern in sender.letterhead_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise RegistryError(
                    f"sender {sender.id!r} has an invalid letterhead pattern {pattern!r}: {exc}"
                ) from exc
        senders.append(sender)
    if not senders:
        raise RegistryError(f"sender registry {registry_path} is empty")
    return senders


# ---------------------------------------------------------------------------
# Host helpers
# ---------------------------------------------------------------------------


def normalize_host(value: str) -> str:
    """Reduce a printed URL to a bare lowercase host (no scheme, path, or www.).

    Mirrors M3's ``extract_urls`` normalization so a URL fact's ``normalized``
    value passes through unchanged.
    """
    host = value.strip().lower()
    host = _SCHEME_RE.sub("", host)
    for sep in ("/", "?", "#"):
        host = host.split(sep, 1)[0]
    if "@" in host:
        host = host.rsplit("@", 1)[1]
    host = host.split(":", 1)[0]
    host = host.strip(" \t.,;:)('\"")
    if host.startswith("www."):
        host = host[4:]
    return host


def host_labels(host: str) -> list[str]:
    """Dot-separated labels of a host, e.g. ``['ssp', 'benefits', 'ohio', 'gov']``."""
    return [label for label in normalize_host(host).split(".") if label]


def host_tld(host: str) -> str:
    """Last dot-separated label ('' when the host has none)."""
    labels = host_labels(host)
    return labels[-1] if labels else ""


def brand_label(host: str) -> str:
    """The label directly left of the TLD -- the part a typosquatter edits.

    ``irs-refund-gov.com`` -> ``irs-refund-gov``; ``ssp.benefits.ohio.gov`` ->
    ``ohio``; a bare label with no dot returns itself.
    """
    labels = host_labels(host)
    if not labels:
        return ""
    return labels[-2] if len(labels) >= 2 else labels[0]


def host_tokens(host: str) -> list[str]:
    """Host split on dots, hyphens, and underscores (TLD included, last)."""
    return [t for t in _TOKEN_SPLIT_RE.split(normalize_host(host)) if t]


def is_official_domain(host: str, sender: Sender) -> bool:
    """True when ``host`` equals or is a subdomain of one of sender's domains."""
    normalized = normalize_host(host)
    if not normalized:
        return False
    for domain in sender.official_domains:
        d = normalize_host(domain)
        if not d:
            continue
        if normalized == d or normalized.endswith("." + d):
            return True
    return False


def official_owners(host: str, registry: Sequence[Sender]) -> list[Sender]:
    """Every registry sender for which ``host`` is an official domain."""
    return [s for s in registry if is_official_domain(host, s)]


def alias_squashed(alias: str) -> str:
    """``'Social Security'`` -> ``'socialsecurity'`` (letters and digits only)."""
    return "".join(ch for ch in alias.lower() if ch.isalnum())


def alias_tokens(sender: Sender) -> set[str]:
    """Distinctive lowercase word tokens from a sender's aliases.

    Tokens shorter than :data:`MIN_ALIAS_TOKEN_LENGTH` or listed in
    :data:`ALIAS_TOKEN_STOPWORDS` are dropped: they identify no brand and would
    collide with legitimate hosts.
    """
    tokens: set[str] = set()
    for alias in sender.aliases:
        for token in _TOKEN_SPLIT_RE.split(alias.lower()):
            if len(token) < MIN_ALIAS_TOKEN_LENGTH:
                continue
            if token in ALIAS_TOKEN_STOPWORDS:
                continue
            tokens.add(token)
    return tokens


# ---------------------------------------------------------------------------
# Phone and ZIP helpers
# ---------------------------------------------------------------------------


def digits_only(value: str) -> str:
    return _NON_DIGIT_RE.sub("", value)


def normalize_phone(value: str) -> str:
    """``'1-800-829-8310'`` -> ``'+18008298310'``.

    Ten digits gain the US country code; eleven digits starting with 1 keep it.
    Anything else is returned as ``'+' + digits`` so comparisons stay total and
    never raise (a malformed number simply matches nothing).
    """
    digits = digits_only(value)
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return "+" + digits if digits else ""


def zip_prefix_matches(zip_code: str, sender: Sender) -> bool:
    """True when a 5-digit ZIP starts with one of the sender's return ZIPs."""
    z = digits_only(zip_code)[:5]
    if not z:
        return False
    for registry_zip in sender.official_return_zips:
        prefix = digits_only(registry_zip)
        if prefix and z.startswith(prefix):
            return True
    return False


def homoglyph_skeleton(label: str) -> str:
    """Fold characters that look alike in print, so ``1rs`` and ``irs`` collide."""
    value = label.lower()
    for pair, replacement in _HOMOGLYPH_PAIRS:
        value = value.replace(pair, replacement)
    return "".join(_HOMOGLYPH_CHARS.get(ch, ch) for ch in value)


def iter_official_domains(registry: Iterable[Sender]) -> set[str]:
    """Every official domain in the registry, normalized."""
    return {normalize_host(d) for s in registry for d in s.official_domains if d}
