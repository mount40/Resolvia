"""The open / self-hosted model engine, and the safety rules that no longer
depend on the model being good at following instructions.

No network: the OpenAI client is stubbed. These assert the contract a local
server is called under, and that the forced-human rule holds whatever comes
back.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import settings
from app.services.analyzer import (
    PolicyDoc,
    analyzer_status,
    reset_analyzer,
    validate_result,
)
from app.services.analyzer.base import (
    NO_POLICY_MATCH,
    AnalysisRequest,
    AnalysisResult,
    AnalyzerError,
    detect_sensitive_flags,
)
from app.services.analyzer.openai_compatible import OpenAICompatibleAnalyzer

LIBRARY = [
    PolicyDoc(
        id="p1",
        title="Оспорване на такси и комисиони",
        text="Такса, начислена в противоречие с действащата тарифа, се сторнира.",
    )
]

PAYLOAD = {
    "detectedLanguage": "bg",
    "category": "fee_dispute",
    "severity": "low",
    "regulatoryFlags": [],
    "routing": "auto_draft",
    "citedPolicyTitle": "Оспорване на такси и комисиони",
    "citedPolicyExcerpt": "се сторнира",
    "internalSummary": "Оспорена такса.",
    "customerDraft": "Уважаеми господине, разглеждаме случая.",
    "handoffNote": None,
    "handlingPlan": [
        {"title": "Сверете тарифата", "detail": "Към датата на начисляване.", "checklist": []},
        {"title": "Проверете освобождаване", "detail": "Какво е документирано.", "checklist": []},
    ],
    "suggestedReply": None,
    "confidence": 0.8,
}


class StubCompletions:
    def __init__(self, content=None, raises=None, finish_reason="stop"):
        self.content = content
        self.raises = raises
        self.finish_reason = finish_reason
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.raises is not None:
            raise self.raises[len(self.calls) - 1] if isinstance(
                self.raises, list
            ) else self.raises
        text = (
            self.content
            if isinstance(self.content, str)
            else json.dumps(self.content, ensure_ascii=False)
        )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason=self.finish_reason,
                    message=SimpleNamespace(content=text),
                )
            ]
        )


def build(content=PAYLOAD, raises=None, finish_reason="stop"):
    analyzer = OpenAICompatibleAnalyzer()
    analyzer.base_url = "http://127.0.0.1:11434/v1"
    analyzer.model = "qwen2.5:14b"
    stub = StubCompletions(content, raises, finish_reason)
    analyzer._client = SimpleNamespace(chat=SimpleNamespace(completions=stub))
    return analyzer, stub


def make_request(**overrides) -> AnalysisRequest:
    defaults = dict(
        complaint_text="Оспорвам такса за поддръжка на сметка.",
        language="bg",
        policies=LIBRARY,
        case_reference="BG-BNK-2026-0001",
    )
    defaults.update(overrides)
    return AnalysisRequest(**defaults)


# ---------------------------------------------------------------------------
# Same question, different model
# ---------------------------------------------------------------------------


def test_it_asks_for_exactly_what_claude_is_asked_for(client):
    """Otherwise a comparison measures the prompts, not the models."""
    from app.services.analyzer.prompts import SYSTEM_PROMPT, response_schema

    analyzer, stub = build()
    analyzer.analyze(make_request())

    call = stub.calls[0]
    assert call["model"] == "qwen2.5:14b"
    system = call["messages"][0]["content"]
    assert SYSTEM_PROMPT in system
    assert "Оспорване на такси" in system, "policy library missing from the prompt"
    assert "<<<COMPLAINT" in call["messages"][1]["content"]

    sent = call["response_format"]["json_schema"]["schema"]
    assert sent == response_schema(), "a different schema than the Claude engine"


def test_it_requests_constrained_decoding_when_it_can(client):
    analyzer, stub = build()
    analyzer.analyze(make_request())
    fmt = stub.calls[0]["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    # With the schema enforced there is no need to restate it in the prompt.
    assert "# Response format" not in stub.calls[0]["messages"][0]["content"]


def test_it_falls_back_when_the_server_rejects_the_schema(client):
    """Older Ollama and llama.cpp builds do not support json_schema."""
    import openai
    import httpx

    request = httpx.Request("POST", "http://127.0.0.1:11434/v1/chat/completions")
    rejection = openai.BadRequestError(
        "response_format type json_schema is not supported",
        response=httpx.Response(400, request=request),
        body=None,
    )

    analyzer, stub = build(raises=[rejection, None])
    stub.content = PAYLOAD

    # Second call succeeds; make the stub stop raising after the first.
    def create(**kwargs):
        stub.calls.append(kwargs)
        if len(stub.calls) == 1:
            raise rejection
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(
                        content=json.dumps(PAYLOAD, ensure_ascii=False)
                    ),
                )
            ]
        )

    stub.create = create
    result = analyzer.analyze(make_request())

    assert len(stub.calls) == 2, "did not retry with a weaker mode"
    assert stub.calls[1]["response_format"] == {"type": "json_object"}
    # Without schema enforcement the shape has to be in the prompt.
    assert "# Response format" in stub.calls[1]["messages"][0]["content"]
    assert result.category == "fee_dispute"
    # The working mode is remembered rather than rediscovered every time.
    assert analyzer._mode == "json_object"


# ---------------------------------------------------------------------------
# Smaller models are messier
# ---------------------------------------------------------------------------


def test_a_fenced_or_prefaced_response_is_salvaged(client):
    """Unconstrained models routinely add a fence or a sentence first."""
    body = json.dumps(PAYLOAD, ensure_ascii=False)
    for wrapped in (
        f"```json\n{body}\n```",
        f"Here is the analysis:\n\n{body}",
        f"```\n{body}\n```\nHope that helps.",
    ):
        analyzer, _ = build(wrapped)
        assert analyzer.analyze(make_request()).category == "fee_dispute"


def test_unsalvageable_output_is_an_error_not_a_guess(client):
    analyzer, _ = build("I am unable to produce JSON for this.")
    with pytest.raises(AnalyzerError) as caught:
        analyzer.analyze(make_request())
    assert caught.value.code == "invalid_json"


def test_a_truncated_response_is_reported(client):
    analyzer, _ = build(PAYLOAD, finish_reason="length")
    with pytest.raises(AnalyzerError) as caught:
        analyzer.analyze(make_request())
    assert caught.value.code == "upstream_error"


def test_a_server_that_is_not_running_says_so_plainly(client):
    import openai
    import httpx

    analyzer, _ = build(
        raises=openai.APIConnectionError(
            request=httpx.Request("POST", "http://127.0.0.1:11434/v1/chat/completions")
        )
    )
    with pytest.raises(AnalyzerError) as caught:
        analyzer.analyze(make_request())
    assert caught.value.code == "network_disabled"
    assert "Is the model server running?" in (caught.value.detail or "")


# ---------------------------------------------------------------------------
# The safety rules hold whatever the model says
# ---------------------------------------------------------------------------


def sensitive_result(flags, routing="auto_draft"):
    return AnalysisResult(
        category="other",
        severity="high",
        regulatory_flags=list(flags),
        routing=routing,
        cited_policy_title=NO_POLICY_MATCH,
        cited_policy_excerpt="",
        internal_summary="x",
        customer_draft="Ще възстановим сумата.",
        handoff_note=None,
        handling_plan=[{"title": "t", "detail": "d", "checklist": []}],
        confidence=0.95,
    )


def test_a_model_that_drafts_a_sensitive_case_is_overridden(client):
    """The prompt says route these to a person. This does not rely on that."""
    result = validate_result(sensitive_result(["data_protection"]), [], "нещо")

    assert result.routing == "human_required"
    assert result.customer_draft is None
    assert "data_protection" in result.handoff_note
    assert result.confidence <= 0.5


def test_a_sensitive_case_the_model_missed_entirely_is_still_caught(client):
    """A weaker model may not report the flag at all."""
    for text, expected in (
        ("Искам заличаване на личните ми данни.", "data_protection"),
        ("Източиха ми 4800 лв., това е измама.", "fraud_suspected"),
        ("Someone impersonated the bank and I lost money.", "fraud_suspected"),
        ("I want to exercise my right to erasure of my data.", "data_protection"),
    ):
        result = validate_result(sensitive_result([]), [], text)
        assert result.routing == "human_required", text
        assert expected in result.regulatory_flags, text
        assert result.customer_draft is None


def test_an_ordinary_complaint_is_not_swept_up(client):
    result = validate_result(
        sensitive_result([]), [], "Оспорвам такса за поддръжка на сметка."
    )
    assert result.routing == "auto_draft"
    assert result.customer_draft


def test_the_detector_is_narrow_enough_to_be_useful():
    assert detect_sensitive_flags("") == set()
    assert detect_sensitive_flags("Забавен е преводът ми.") == set()
    assert "data_protection" in detect_sensitive_flags("GDPR request")


def test_a_human_required_result_without_a_note_is_filled_in_not_failed(client):
    """Losing the whole analysis over a missing field helps nobody."""
    result = validate_result(sensitive_result([], routing="human_required"), [], "x")
    assert result.routing == "human_required"
    assert result.handoff_note, "a case routed to a person must say something"


# ---------------------------------------------------------------------------
# Configuration and status
# ---------------------------------------------------------------------------


def test_a_local_server_is_reported_as_keeping_data_on_the_machine():
    saved = (settings.analyzer, settings.openai_base_url, settings.openai_model)
    try:
        settings.analyzer = "openai_compatible"
        settings.openai_model = "qwen2.5:14b"

        settings.openai_base_url = "http://127.0.0.1:11434/v1"
        reset_analyzer()
        local = analyzer_status()
        assert local["state"] == "ready"
        assert local["dataLeavesNetwork"] is False
        assert "does not leave this machine" in local["message"]

        settings.openai_base_url = "https://api.some-provider.example/v1"
        reset_analyzer()
        remote = analyzer_status()
        assert remote["dataLeavesNetwork"] is True
        assert "confirm where it runs" in remote["message"]
    finally:
        settings.analyzer, settings.openai_base_url, settings.openai_model = saved
        reset_analyzer()


def test_an_unconfigured_open_model_engine_reports_off():
    saved = (settings.analyzer, settings.openai_base_url)
    try:
        settings.analyzer = "openai_compatible"
        settings.openai_base_url = ""
        reset_analyzer()
        assert analyzer_status()["state"] == "off"
    finally:
        settings.analyzer, settings.openai_base_url = saved
        reset_analyzer()


def test_auto_prefers_claude_then_a_model_server_then_the_fallback():
    saved = (
        settings.analyzer,
        settings.anthropic_api_key,
        settings.openai_base_url,
        settings.openai_model,
    )
    try:
        settings.analyzer = "auto"
        settings.openai_model = "qwen2.5:14b"

        settings.anthropic_api_key = ""
        settings.openai_base_url = ""
        reset_analyzer()
        assert analyzer_status()["engine"] == "local_rules"

        settings.openai_base_url = "http://127.0.0.1:11434/v1"
        reset_analyzer()
        assert analyzer_status()["engine"] == "openai_compatible"

        settings.anthropic_api_key = "sk-ant-test"
        reset_analyzer()
        assert analyzer_status()["engine"] == "anthropic"
    finally:
        (
            settings.analyzer,
            settings.anthropic_api_key,
            settings.openai_base_url,
            settings.openai_model,
        ) = saved
        reset_analyzer()
