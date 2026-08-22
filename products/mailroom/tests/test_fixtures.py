"""Validate every fixture sidecar against the schema the other agents rely on.

Architect-owned. If this file fails, fixtures and expectations have drifted;
fix the fixture, never the assertion style.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from mailroom import testing as H
from mailroom.types import DeadlineBasis, FactKind, ScamSignalCode, ScamVerdict, Sender

EXPECTED_KEYS = {
    "sender_id",
    "scam_verdict",
    "scam_signals",
    "notice_date",
    "deadline",
    "other_deadlines",
    "amount_due",
    "identifiers",
    "phones",
    "urls",
    "evidence_items_min",
    "must_contain",
}

ALL_NAMES = [
    "collections_midland",
    "irs_cp2000",
    "medicaid_redetermination",
    "scam_gift_card",
    "scam_lookalike_domain",
    "ssa_overpayment",
    "uscis_rfe",
    "utility_shutoff",
]


def load_registry_ids(registry_path: Path) -> set[str]:
    data = json.loads(registry_path.read_text(encoding="utf-8"))
    senders = [Sender.from_dict(d) for d in data["senders"]]
    return {s.id for s in senders}


def test_fixture_inventory_matches() -> None:
    assert H.list_fixture_names() == ALL_NAMES


@pytest.mark.parametrize("name", ALL_NAMES)
def test_sidecar_schema(name: str, registry_path: Path) -> None:
    fx = H.load_fixture(name)
    exp = fx.expected
    assert set(exp.keys()) == EXPECTED_KEYS, f"{name}: sidecar keys drifted"

    # sender
    if exp["sender_id"] is not None:
        assert exp["sender_id"] in load_registry_ids(registry_path), (
            f"{name}: sender_id {exp['sender_id']} not in bundled registry"
        )

    # scam
    ScamVerdict(exp["scam_verdict"])
    for code in exp["scam_signals"]:
        ScamSignalCode(code)

    # dates
    if exp["notice_date"] is not None:
        dt.date.fromisoformat(exp["notice_date"])
    for d in ([exp["deadline"]] if exp["deadline"] else []) + list(exp["other_deadlines"]):
        due = dt.date.fromisoformat(d["due_date"])
        DeadlineBasis(d["basis"])
        if exp["notice_date"] is not None:
            assert due >= dt.date.fromisoformat(exp["notice_date"]), f"{name}: deadline before notice date"

    # amount
    if exp["amount_due"] is not None:
        amt = Decimal(exp["amount_due"])
        assert amt == amt.quantize(Decimal("0.01"))

    # identifiers
    for ident in exp["identifiers"]:
        FactKind(ident["kind"])
        assert ident["raw_text"]

    # phones normalized
    for phone in exp["phones"]:
        assert re.fullmatch(r"\+1\d{10}", phone), f"{name}: phone {phone} not normalized"

    # urls normalized: lowercase host, no scheme, no www., no path
    for url in exp["urls"]:
        assert re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", url), f"{name}: url {url} not a bare host"
        assert not url.startswith("www.")

    assert isinstance(exp["evidence_items_min"], int) and exp["evidence_items_min"] >= 0
    assert exp["must_contain"], f"{name}: must_contain may not be empty"


@pytest.mark.parametrize("name", ALL_NAMES)
def test_must_contain_strings_appear_in_letter(name: str) -> None:
    fx = H.load_fixture(name)
    joined = fx.document.text.replace("\f", " ").replace("\n", " ")
    for needle in fx.expected["must_contain"]:
        assert needle in joined, f"{name}: {needle!r} not found in letter text"


@pytest.mark.parametrize("name", ALL_NAMES)
def test_identifier_and_phone_raw_material_present(name: str) -> None:
    """The raw strings the extractors must find are physically in the letter."""
    fx = H.load_fixture(name)
    joined = fx.document.text.replace("\f", " ").replace("\n", " ")
    for ident in fx.expected["identifiers"]:
        assert ident["raw_text"] in joined, f"{name}: identifier {ident['raw_text']!r} missing"
    for phone in fx.expected["phones"]:
        # +1XXXXXXXXXX must correspond to digits present in the letter
        digits = phone[2:]
        pattern = r"[-. ()]*".join(digits)
        assert re.search(pattern, joined), f"{name}: phone {phone} digits not in letter"


@pytest.mark.parametrize("name", ALL_NAMES)
def test_fixture_text_is_clean_ascii(name: str) -> None:
    fx = H.load_fixture(name)
    raw = fx.text_path.read_text(encoding="utf-8")
    assert raw == raw.encode("ascii", errors="strict").decode("ascii")
    for i, line in enumerate(raw.split("\n"), start=1):
        assert line == line.rstrip(), f"{name} line {i}: trailing whitespace"
        assert "\t" not in line, f"{name} line {i}: tab character"
        assert "  " not in line, f"{name} line {i}: double space"


def test_scam_fixture_expectations_are_scams() -> None:
    for name in ("scam_gift_card", "scam_lookalike_domain"):
        fx = H.load_fixture(name)
        assert fx.expected["scam_verdict"] == "LIKELY_SCAM"
        assert len(fx.expected["scam_signals"]) >= 3, f"{name}: expected at least 3 signals"


def test_legit_fixture_expectations_are_clean() -> None:
    for name in ALL_NAMES:
        if name.startswith("scam_"):
            continue
        fx = H.load_fixture(name)
        assert fx.expected["scam_verdict"] == "LIKELY_LEGITIMATE", name
        assert fx.expected["scam_signals"] == [], name
        assert fx.expected["sender_id"] is not None, name
