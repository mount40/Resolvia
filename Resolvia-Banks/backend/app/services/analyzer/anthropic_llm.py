"""The production analyzer: Claude drafts the reply.

This is the real engine. A support mailbox receives arbitrary complaints in
whatever wording and language the customer used, and this module turns each one
into a triage decision plus, where it is safe, a substantive reply for a human
to approve. The keyword engine in local_rules.py is only an offline fallback
for development.

Design notes
------------
* The response shape is enforced with structured outputs (a JSON schema on
  ``output_config.format``) rather than by asking for JSON and hoping. The
  model cannot return a shape the case service does not understand.
* The instructions and the policy library are sent as cached system blocks.
  They are identical across requests, so after the first call they are billed
  at the cache-read rate instead of full input price.
* Adaptive thinking is on. Deciding whether a reply is legally safe is exactly
  the kind of judgement that benefits from it.
* A refusal from the model is treated as "a human must handle this", not as an
  error to retry or route around.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ...config import settings
from .prompts import (
    REGULATORY_CONTEXT,
    SYSTEM_PROMPT,
    policy_block,
    response_schema,
    user_message,
)
from .base import (
    MAX_EXCERPT_WORDS,
    NO_POLICY_MATCH,
    VALID_CATEGORIES,
    VALID_FLAGS,
    AnalysisRequest,
    AnalysisResult,
    AnalyzerError,
)

log = logging.getLogger(__name__)


class AnthropicAnalyzer:
    """Triage and drafting through the Claude Messages API."""

    name = "anthropic"

    def __init__(self) -> None:
        self.model = settings.anthropic_model
        self.effort = settings.anthropic_effort
        self.max_tokens = settings.anthropic_max_tokens
        self._client = None

    # -- client -----------------------------------------------------------

    def _get_client(self):
        """Constructed lazily so importing this module opens no connection."""
        if self._client is not None:
            return self._client
        if not settings.anthropic_api_key:
            raise AnalyzerError(
                "not_configured",
                "RESOLVIA_ANTHROPIC_API_KEY is empty; the Claude analyzer is inert.",
            )
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on deployment
            raise AnalyzerError(
                "not_configured",
                "The 'anthropic' package is not installed.",
            ) from exc

        self._client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            timeout=settings.analyzer_timeout_seconds,
            max_retries=settings.anthropic_max_retries,
        )
        return self._client

    # -- prompt -----------------------------------------------------------

    def policy_block(self, request: AnalysisRequest) -> str:
        return policy_block(request)

    def system_blocks(self, request: AnalysisRequest) -> list[dict[str, Any]]:
        """Stable across requests, so both blocks are cached.

        Order matters: the instructions never change, the library changes only
        when an administrator edits it. Putting the complaint in the user turn
        keeps the whole system prefix reusable.
        """
        return [
            {
                "type": "text",
                "text": SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": f"{REGULATORY_CONTEXT}\n\n{self.policy_block(request)}",
                "cache_control": {"type": "ephemeral"},
            },
        ]

    def user_message(self, request: AnalysisRequest) -> str:
        return user_message(request)

    # -- public API -------------------------------------------------------

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        client = self._get_client()
        try:
            response = client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                thinking={"type": "adaptive"},
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": response_schema()},
                },
                system=self.system_blocks(request),
                messages=[{"role": "user", "content": self.user_message(request)}],
            )
        except Exception as exc:
            raise self._translate(exc) from exc

        # A decline is a routing decision, not a failure to retry: the case
        # belongs with a human.
        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            raise AnalyzerError(
                "refused",
                f"the model declined ({getattr(detail, 'category', 'unspecified')})",
            )
        if response.stop_reason == "max_tokens":
            raise AnalyzerError(
                "upstream_error",
                "the response hit max_tokens; raise RESOLVIA_ANTHROPIC_MAX_TOKENS",
            )

        usage = getattr(response, "usage", None)
        if usage is not None:
            log.info(
                "analysis for %s: in=%s cached=%s out=%s",
                request.case_reference,
                getattr(usage, "input_tokens", "?"),
                getattr(usage, "cache_read_input_tokens", 0),
                getattr(usage, "output_tokens", "?"),
            )

        text = "".join(
            block.text for block in response.content if block.type == "text"
        ).strip()
        if not text:
            raise AnalyzerError("empty_completion", "no text block in the response")
        return self._to_result(text)

    # -- response handling -------------------------------------------------

    def _to_result(self, text: str) -> AnalysisResult:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AnalyzerError("invalid_json", str(exc)) from exc
        if not isinstance(data, dict):
            raise AnalyzerError("invalid_json", "top-level value is not an object")

        try:
            excerpt = " ".join(str(data.get("citedPolicyExcerpt") or "").split())
            words = excerpt.split(" ") if excerpt else []
            if len(words) > MAX_EXCERPT_WORDS:
                excerpt = " ".join(words[:MAX_EXCERPT_WORDS])
            return AnalysisResult(
                category=str(data["category"]),
                severity=str(data["severity"]),
                regulatory_flags=list(data.get("regulatoryFlags") or []),
                routing=str(data["routing"]),
                cited_policy_title=str(data.get("citedPolicyTitle") or NO_POLICY_MATCH),
                cited_policy_excerpt=excerpt,
                internal_summary=str(data.get("internalSummary") or ""),
                customer_draft=data.get("customerDraft"),
                handoff_note=data.get("handoffNote"),
                handling_plan=list(data.get("handlingPlan") or []),
                suggested_reply=data.get("suggestedReply"),
                confidence=float(data.get("confidence", 0.7)),
                detected_language=str(data.get("detectedLanguage") or "").lower()[:5]
                or None,
                analyzer_name=self.name,
                analyzer_model=self.model,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise AnalyzerError("schema_mismatch", str(exc)) from exc

    # -- error translation -------------------------------------------------

    @staticmethod
    def _translate(exc: Exception) -> AnalyzerError:
        """Map SDK exceptions onto the documented, reviewer-facing codes."""
        import anthropic

        if isinstance(exc, AnalyzerError):
            return exc
        # Most specific first: a NotFoundError is also an APIStatusError.
        if isinstance(exc, anthropic.AuthenticationError):
            return AnalyzerError("not_granted", str(exc))
        if isinstance(exc, anthropic.PermissionDeniedError):
            return AnalyzerError("not_granted", str(exc))
        if isinstance(exc, anthropic.NotFoundError):
            return AnalyzerError("not_declared", f"unknown model {exc}")
        if isinstance(exc, anthropic.RateLimitError):
            return AnalyzerError("rate_limited", str(exc))
        if isinstance(exc, anthropic.BadRequestError):
            message = str(exc).lower()
            if "too long" in message or "max input" in message or "token" in message:
                return AnalyzerError("prompt_too_large", str(exc))
            return AnalyzerError("upstream_error", str(exc))
        if isinstance(exc, anthropic.APITimeoutError):
            return AnalyzerError("timeout", str(exc))
        if isinstance(exc, anthropic.APIConnectionError):
            return AnalyzerError("network_disabled", str(exc))
        if isinstance(exc, anthropic.APIStatusError):
            return AnalyzerError("upstream_error", str(exc))
        log.exception("unrecognised analyzer failure")
        return AnalyzerError("unknown", f"{type(exc).__name__}: {exc}")
