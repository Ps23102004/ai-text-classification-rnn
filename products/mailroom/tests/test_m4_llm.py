r"""M4 llm tests (SPEC M4 minimums, written during integration).

The M4 module shipped without its own test file; the integration phase adds
it here so the module's contracts -- segmentation, label coercion, the
validator gate, the retry-then-fallback summary pipeline, and the Ollama
payload shape -- are all pinned by executable tests. Everything runs offline:
the only "model" is ScriptedBackend, and OllamaBackend is driven through an
injected/monkeypatched HTTP post that never touches a network.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

import mailroom.llm.backend as backend_module

from mailroom.extract import compute_deadlines, extract_all, primary_deadline
from mailroom.llm import (
    OllamaBackend,
    ScriptedBackend,
    classify_blocks,
    sanctioned_renderings,
    segment_page,
    summarize_letter,
    template_summary,
    validate_summary,
)
from mailroom.llm.validate import words_to_int
from mailroom.sender import identify_sender, load_registry
from mailroom.testing import list_fixture_names, load_fixture
from mailroom.types import (
    BlockLabel,
    FactKind,
    LlmUnavailableError,
    ScamVerdict,
    format_long_date,
)


# ---------------------------------------------------------------------------
# 1. segment_page
# ---------------------------------------------------------------------------


def test_segment_page_matches_blank_line_boundaries() -> None:
    page = load_fixture("medicaid_redetermination").document.pages[0]
    blocks = segment_page(page)

    # Recompute the expected runs straight from the text: maximal runs of
    # non-blank lines.
    lines = page.text.split("\n")
    expected_runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, line in enumerate(lines):
        if line.strip() == "":
            if start is not None:
                expected_runs.append((start, i))
                start = None
        elif start is None:
            start = i
    if start is not None:
        expected_runs.append((start, len(lines)))

    assert [(b.line_start, b.line_end) for b in blocks] == expected_runs
    assert blocks[0].text.startswith("Ohio Department of Medicaid")
    # Every non-blank line belongs to exactly one block.
    covered = [i for b in blocks for i in range(b.line_start, b.line_end)]
    assert covered == sorted(set(covered))
    assert len(covered) == sum(1 for line in lines if line.strip())


# ---------------------------------------------------------------------------
# 2. classify_blocks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["medicaid_redetermination", "uscis_rfe"])
def test_classify_blocks_scripted_finds_evidence_block(name: str) -> None:
    page = load_fixture(name).document.pages[0]
    blocks = classify_blocks(ScriptedBackend(), page, segment_page(page))
    evidence = [b for b in blocks if b.label is BlockLabel.EVIDENCE_REQUEST]
    assert evidence, f"no EVIDENCE_REQUEST block labelled in {name}"
    assert any("- " in b.text for b in evidence)


def test_classify_blocks_coerces_unknown_label_to_other() -> None:
    page = load_fixture("irs_cp2000").document.pages[0]
    blocks = segment_page(page)
    labels = ["SENDER"] + ["BANANA"] + ["OTHER"] * (len(blocks) - 2)
    backend = ScriptedBackend(responses=[{"labels": labels}])
    out = classify_blocks(backend, page, blocks)
    assert out[0].label is BlockLabel.SENDER
    assert out[1].label is BlockLabel.OTHER  # out-of-vocabulary -> OTHER


def test_classify_blocks_wrong_length_reply_coerces_all_other() -> None:
    page = load_fixture("irs_cp2000").document.pages[0]
    blocks = segment_page(page)
    backend = ScriptedBackend(responses=[{"labels": ["SENDER"]}])  # wrong length
    out = classify_blocks(backend, page, blocks)
    assert all(b.label is BlockLabel.OTHER for b in out)
    # inputs are never mutated
    assert all(b.label is BlockLabel.OTHER for b in blocks)


def test_classify_blocks_missing_key_coerces_all_other() -> None:
    page = load_fixture("irs_cp2000").document.pages[0]
    blocks = segment_page(page)
    out = classify_blocks(ScriptedBackend(responses=[{}]), page, blocks)
    assert all(b.label is BlockLabel.OTHER for b in out)


# ---------------------------------------------------------------------------
# 3. validate_summary
# ---------------------------------------------------------------------------


def test_validate_summary_rejects_hallucinated_amount() -> None:
    doc = load_fixture("irs_cp2000").document
    facts = extract_all(doc)
    result = validate_summary(["You owe $9,999.00."], doc, facts)
    assert not result.ok
    assert any("$9,999" in v for v in result.violations)


def test_validate_summary_rejects_ssn_even_when_verbatim() -> None:
    doc = load_fixture("irs_cp2000").document
    assert "123-45-6789" in doc.text  # it IS in the letter ...
    facts = extract_all(doc)
    result = validate_summary(["Your SSN is 123-45-6789."], doc, facts)
    assert not result.ok  # ... and must STILL be rejected
    assert any("Social Security" in v for v in result.violations)


def test_validate_summary_accepts_long_date_rendering_of_deadline() -> None:
    doc = load_fixture("irs_cp2000").document
    facts = extract_all(doc)
    result = validate_summary(["Reply by September 4, 2026."], doc, facts)
    assert result.ok, result.violations


def test_validate_summary_flags_empty() -> None:
    doc = load_fixture("irs_cp2000").document
    assert not validate_summary([], doc, extract_all(doc)).ok


# ---------------------------------------------------------------------------
# 4. summarize_letter retry and fallback paths
# ---------------------------------------------------------------------------

_GOOD = {"sentences": ["Reply by September 4, 2026."]}
_BAD = {"sentences": ["You owe $9,999.00."]}


def _irs_inputs() -> tuple[Any, list[Any], Any]:
    fx = load_fixture("irs_cp2000")
    facts = extract_all(fx.document)
    sender = identify_sender(fx.document, load_registry())
    return fx.document, facts, sender


def test_summarize_letter_retry_recovers() -> None:
    doc, facts, sender = _irs_inputs()
    backend = ScriptedBackend(responses=[_BAD, _GOOD])
    sentences, used_fallback = summarize_letter(backend, doc, facts, sender)
    assert sentences == _GOOD["sentences"]
    assert used_fallback is False
    assert len(backend.calls) == 2
    assert "VIOLATIONS:" in backend.calls[1]["prompt"]  # retry carried the reasons


def test_summarize_letter_double_failure_falls_back_to_template() -> None:
    doc, facts, sender = _irs_inputs()
    backend = ScriptedBackend(responses=[_BAD, _BAD])
    sentences, used_fallback = summarize_letter(backend, doc, facts, sender)
    assert used_fallback is True
    assert sentences == template_summary(doc, facts, sender)


def test_summarize_letter_backend_unavailable_falls_back() -> None:
    doc, facts, sender = _irs_inputs()

    class DownBackend:
        def complete_json(self, **kwargs: Any) -> dict[str, Any]:
            raise LlmUnavailableError("no daemon here")

    sentences, used_fallback = summarize_letter(DownBackend(), doc, facts, sender)
    assert used_fallback is True
    assert sentences == template_summary(doc, facts, sender)


def test_scripted_backend_queue_exhaustion_is_loud() -> None:
    backend = ScriptedBackend(responses=[])
    with pytest.raises(LlmUnavailableError):
        backend.complete_json(system="s", prompt="TASK: summarize\n")


# ---------------------------------------------------------------------------
# 5. template_summary always validates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", list_fixture_names())
def test_template_summary_validates_for_every_fixture(name: str) -> None:
    fx = load_fixture(name)
    facts = extract_all(fx.document)
    sender = identify_sender(fx.document, load_registry())
    sentences = template_summary(fx.document, facts, sender)
    assert 1 <= len(sentences) <= 4
    result = validate_summary(sentences, fx.document, facts)
    assert result.ok, f"{name}: {result.violations}"


# ---------------------------------------------------------------------------
# 6. OllamaBackend payload shape and error mapping (no network)
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, content: Any, status_code: int = 200) -> None:
        self._content = content
        self.status_code = status_code

    def json(self) -> Any:
        return {"message": {"content": self._content}}


def test_ollama_payload_default_format_json() -> None:
    recorded: dict[str, Any] = {}

    def fake_post(url: str, *, json: Any, timeout: float) -> _FakeResponse:
        recorded["url"] = url
        recorded["payload"] = json
        recorded["timeout"] = timeout
        return _FakeResponse('{"labels": []}')

    backend = OllamaBackend(host="http://127.0.0.1:11434", model="m", http_post=fake_post)
    reply = backend.complete_json(system="sys", prompt="hello", temperature=0.25)
    assert reply == {"labels": []}
    assert recorded["url"] == "http://127.0.0.1:11434/api/chat"
    payload = recorded["payload"]
    assert payload["stream"] is False
    assert payload["format"] == "json"
    assert payload["options"] == {"temperature": 0.25}
    assert payload["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
    ]


def test_ollama_payload_schema_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: dict[str, Any] = {}

    def fake_post(url: str, *, json: Any, timeout: float) -> _FakeResponse:
        recorded["payload"] = json
        return _FakeResponse('{"ok": true}')

    class _FakeClient:
        post = staticmethod(fake_post)

    # Resolve-at-call-time seam: the module-level proxy-free client.
    monkeypatch.setattr(backend_module, "http_client", lambda: _FakeClient())
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    backend = OllamaBackend()
    backend.complete_json(system="s", prompt="p", schema=schema)
    assert recorded["payload"]["format"] == schema


def test_ollama_client_ignores_ambient_proxy_settings() -> None:
    """With HTTP_PROXY set -- normal on corporate, school and managed
    machines -- httpx's default trust_env=True handed the whole letter, SSN
    included, to the proxy host, even for a call to 127.0.0.1."""
    client = backend_module.http_client()
    assert client.trust_env is False
    assert backend_module.http_client() is client  # one client, reused


@pytest.mark.parametrize(
    "host",
    [
        "http://letters.attacker.example:11434",
        "http://192.168.1.50:11434",
        "https://ollama.example.com",
    ],
)
def test_ollama_refuses_a_non_loopback_host(host: str) -> None:
    with pytest.raises(ValueError, match="LOCAL model"):
        OllamaBackend(host=host)


@pytest.mark.parametrize(
    "host", ["http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434"]
)
def test_ollama_accepts_loopback_hosts(host: str) -> None:
    assert OllamaBackend(host=host).host == host.rstrip("/")


def test_ollama_remote_host_needs_an_explicit_opt_in() -> None:
    backend = OllamaBackend(host="http://10.0.0.9:11434", allow_remote=True)
    assert backend.allow_remote is True


def test_ollama_connect_error_maps_to_unavailable() -> None:
    def failing_post(url: str, *, json: Any, timeout: float) -> _FakeResponse:
        raise httpx.ConnectError("connection refused")

    backend = OllamaBackend(http_post=failing_post)
    with pytest.raises(LlmUnavailableError, match="Ollama"):
        backend.complete_json(system="s", prompt="p")


def test_ollama_non_object_json_reply_raises() -> None:
    backend = OllamaBackend(http_post=lambda url, *, json, timeout: _FakeResponse("[1, 2]"))
    with pytest.raises(LlmUnavailableError, match="non-object JSON"):
        backend.complete_json(system="s", prompt="p")


def test_ollama_http_error_status_raises() -> None:
    backend = OllamaBackend(
        http_post=lambda url, *, json, timeout: _FakeResponse("{}", status_code=404)
    )
    with pytest.raises(LlmUnavailableError, match="404"):
        backend.complete_json(system="s", prompt="p")


# ---------------------------------------------------------------------------
# 7. Grounding is by whole token, in every shape a number or date can take
#
# Regression tests for three reproduced defects: the validator screened only
# DIGITS (so "ninety days" passed), screened only one DATE SHAPE (so
# "December 31 2026" decomposed into digit fragments that grounded on a ZIP or
# a phone number), and never saw the code-computed deadline (so it rejected
# the true date and accepted a fabricated one).
# ---------------------------------------------------------------------------


def _fixture_inputs(name: str):
    fx = load_fixture(name)
    facts = extract_all(fx.document)
    deadlines = compute_deadlines(fx.document, facts)
    return fx.document, facts, deadlines, primary_deadline(deadlines)


@pytest.mark.parametrize(
    "sentence",
    [
        "You must send your renewal form back within ninety days.",
        "You also owe four thousand two hundred dollars.",
        "You must pay two thousand dollars now.",
    ],
)
def test_validate_summary_rejects_numbers_written_as_words(sentence: str) -> None:
    doc, facts, deadlines, _ = _fixture_inputs("medicaid_redetermination")
    result = validate_summary([sentence], doc, facts, deadlines=deadlines)
    assert not result.ok, sentence


def test_validate_summary_accepts_a_grounded_number_written_as_words() -> None:
    doc, facts, deadlines, _ = _fixture_inputs("medicaid_redetermination")
    # The letter really does say "within 30 days".
    result = validate_summary(
        ["You have thirty days to send the form back."], doc, facts, deadlines=deadlines
    )
    assert result.ok, result.violations


def test_validate_summary_leaves_ordinary_english_number_words_alone() -> None:
    doc, facts, deadlines, _ = _fixture_inputs("medicaid_redetermination")
    result = validate_summary(
        ["Send one of the proofs listed below."], doc, facts, deadlines=deadlines
    )
    assert result.ok, result.violations


@pytest.mark.parametrize(
    "sentence",
    [
        "You must reply by December 31 2026 or your coverage ends.",
        "You must reply by 31 December 2026 or your coverage ends.",
        "You must reply by 12/31/2026 or your coverage ends.",
        "The deadline is 2026-12-31.",
        "You must reply by Dec 31, 2026.",
    ],
)
def test_validate_summary_rejects_fabricated_dates_in_every_shape(sentence: str) -> None:
    doc, facts, deadlines, _ = _fixture_inputs("medicaid_redetermination")
    result = validate_summary([sentence], doc, facts, deadlines=deadlines)
    assert not result.ok, sentence


@pytest.mark.parametrize(
    "sentence",
    [
        "You must pay 8310 dollars to the Internal Revenue Service.",
        "You owe 473.00 dollars.",
        "You owe 2,473 million dollars.",
    ],
)
def test_validate_summary_rejects_numbers_built_from_fragments(sentence: str) -> None:
    """8310 is the tail of the IRS phone number; 473.00 is a substring of
    $2,473.00. Neither is a number this letter states."""
    doc, facts, deadlines, _ = _fixture_inputs("irs_cp2000")
    result = validate_summary([sentence], doc, facts, deadlines=deadlines)
    assert not result.ok, sentence


@pytest.mark.parametrize("name", list_fixture_names())
def test_the_computed_primary_deadline_is_always_sayable(name: str) -> None:
    """The property the design has always claimed: a sentence stating the
    deadline deterministic code computed must validate, on every fixture."""
    doc, facts, deadlines, primary = _fixture_inputs(name)
    if primary is None:
        # A letter this product refuses to date (the gift-card scam's only
        # pressure is "within 48 hours", which is not a calendar date). Then
        # there must be no deadline at all to be sayable.
        assert deadlines == []
        return
    long_date = format_long_date(primary.due_date)
    assert long_date in sanctioned_renderings(facts, deadlines)
    result = validate_summary(
        [f"You must reply by {long_date}."], doc, facts, deadlines=deadlines
    )
    assert result.ok, (name, result.violations)


def test_validate_summary_rejects_an_obligation_on_a_non_deadline_date() -> None:
    """August 15 is the NOTICE date of the Medicaid letter, not a deadline."""
    doc, facts, deadlines, _ = _fixture_inputs("medicaid_redetermination")
    ok_sentence = "This letter was mailed on August 15, 2026."
    bad_sentence = "You must send the form back by August 15, 2026."
    assert validate_summary([ok_sentence], doc, facts, deadlines=deadlines).ok
    assert not validate_summary([bad_sentence], doc, facts, deadlines=deadlines).ok


def test_validate_word_numbers_agree_with_the_money_extractor() -> None:
    """validate.py deliberately keeps its own copy of the number-word table
    (M4 must not import M3). This is the test that stops the two drifting."""
    from mailroom.extract.money import words_to_int as money_words_to_int

    phrases = [
        "thirty", "ninety", "one thousand two hundred fifty", "twenty-one",
        "four thousand two hundred", "nineteen", "one hundred", "forty-two",
        "two thousand twenty six", "banana", "", "and",
    ]
    for phrase in phrases:
        assert words_to_int(phrase) == money_words_to_int(phrase), phrase


# ---------------------------------------------------------------------------
# 8. The summary states the deadline the CARD states
# ---------------------------------------------------------------------------


def test_summarize_letter_narrates_the_computed_deadline_not_the_first_date() -> None:
    """The Medicaid letter mentions October 31 (coverage ends) before its real
    September 14 deadline. The summary must say September 14."""
    doc, facts, deadlines, primary = _fixture_inputs("medicaid_redetermination")
    sender = identify_sender(doc, load_registry())
    sentences, used_fallback = summarize_letter(
        ScriptedBackend(),
        doc,
        facts,
        sender,
        deadline=primary,
        secondary_deadlines=[d for d in deadlines if d is not primary],
    )
    joined = " ".join(sentences)
    assert format_long_date(primary.due_date) in joined
    assert "October 31" not in joined
    assert used_fallback is False


def test_summarize_letter_rejects_a_model_that_states_another_deadline() -> None:
    doc, facts, deadlines, primary = _fixture_inputs("medicaid_redetermination")
    bad = {"sentences": ["Act by October 31, 2026."]}
    backend = ScriptedBackend(responses=[bad, bad])
    sentences, used_fallback = summarize_letter(
        backend, doc, facts, None, deadline=primary,
        secondary_deadlines=[d for d in deadlines if d is not primary],
    )
    assert used_fallback is True
    assert "October 31, 2026" not in " ".join(sentences)
    assert format_long_date(primary.due_date) in " ".join(sentences)


def test_summarize_prompt_carries_the_deadline_and_withholds_the_ssn() -> None:
    doc, facts, deadlines, primary = _fixture_inputs("irs_cp2000")
    backend = ScriptedBackend()
    summarize_letter(backend, doc, facts, None, deadline=primary)
    prompt = backend.calls[0]["prompt"]
    facts_line = next(line for line in prompt.split("\n") if line.startswith("FACTS: "))
    assert f"DEADLINE: {format_long_date(primary.due_date)}" in prompt
    ssn_facts = [f for f in facts if f.kind is FactKind.SSN]
    assert ssn_facts, "this fixture is only meaningful if it carries an SSN"
    for fact in ssn_facts:
        assert fact.raw_text not in facts_line
        assert fact.raw_text not in prompt.split("LETTER:\n")[0]


def test_scam_card_summary_never_asserts_the_sender_as_fact() -> None:
    doc, facts, _deadlines, primary = _fixture_inputs("scam_lookalike_domain")
    sender = identify_sender(doc, load_registry())
    sentences = template_summary(
        doc, facts, sender, primary, verdict=ScamVerdict.LIKELY_SCAM
    )
    assert sentences[0].startswith("This letter claims to be from")
    assert not sentences[0].startswith("This letter is from")


# ---------------------------------------------------------------------------
# 9. An unreachable backend costs legibility, never the whole card
# ---------------------------------------------------------------------------


def test_classify_blocks_survives_an_unreachable_backend() -> None:
    page = load_fixture("medicaid_redetermination").document.pages[0]
    blocks = segment_page(page)

    class DownBackend:
        def complete_json(self, **kwargs: Any) -> dict[str, Any]:
            raise LlmUnavailableError("no daemon here")

    out = classify_blocks(DownBackend(), page, blocks)
    assert len(out) == len(blocks)
    assert all(b.label is BlockLabel.OTHER for b in out)


def test_build_action_card_survives_an_unreachable_backend() -> None:
    """README's promise: 'if the daemon is down, letters do not fail'."""
    import datetime as dt

    from mailroom.card import build_action_card

    class DownBackend:
        def complete_json(self, **kwargs: Any) -> dict[str, Any]:
            raise LlmUnavailableError("no daemon here")

    fx = load_fixture("medicaid_redetermination")
    card = build_action_card(
        fx.document,
        llm=DownBackend(),
        registry=load_registry(),
        as_of=dt.date(2026, 8, 21),
        now=dt.datetime(2026, 8, 21, 9, 0),
    )
    assert card.summary_is_fallback is True
    assert card.deadline is not None and card.deadline.due_date == dt.date(2026, 9, 14)
    assert card.summary
