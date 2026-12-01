"""Analyzer for any OpenAI-compatible endpoint.

The point of this one is that the complaint text never leaves the company. Point
it at a model running on the company's own hardware — Ollama, vLLM, llama.cpp or
LM Studio all speak this protocol — and no customer data crosses the network.
It also works against hosted open-model providers if self-hosting is a step
too far.

It asks for exactly the same thing as the Claude engine, from the same prompt
module, so a comparison between them measures the models rather than two
different prompts.

Structured output is where these servers differ most. Three modes, and the
first request falls back through them automatically:

* ``json_schema`` — the server constrains decoding to the schema. vLLM and
  recent llama.cpp and Ollama builds do this; it is by far the most reliable.
* ``json_object`` — the server guarantees valid JSON but not the shape, so the
  schema goes in the prompt as well.
* ``none`` — nothing is guaranteed; the schema goes in the prompt and the
  response is salvaged.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from ...config import settings
from .base import (
    MAX_EXCERPT_WORDS,
    NO_POLICY_MATCH,
    AnalysisRequest,
    AnalysisResult,
    AnalyzerError,
)
from .prompts import (
    REGULATORY_CONTEXT,
    SYSTEM_PROMPT,
    json_schema_hint,
    policy_block,
    response_schema,
    user_message,
)

log = logging.getLogger(__name__)

#: Ordered fallback. A server that rejects the stricter mode gets the next one.
STRUCTURED_MODES = ("json_schema", "json_object", "none")

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


class OpenAICompatibleAnalyzer:
    """Triage and drafting through a self-hosted or third-party open model."""

    name = "openai_compatible"

    def __init__(self) -> None:
        self.base_url = settings.openai_base_url.rstrip("/")
        self.model = settings.openai_model
        self.temperature = settings.openai_temperature
        self.max_tokens = settings.openai_max_tokens
        self.timeout = settings.openai_timeout_seconds
        # Narrowed on the first 400 and remembered, so one server quirk costs
        # one wasted request rather than one per analysis.
        self._mode = settings.openai_structured_mode
        self._client = None

    # -- client -----------------------------------------------------------

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.base_url:
            raise AnalyzerError(
                "not_configured",
                "RESOLVIA_OPENAI_BASE_URL is empty; the open-model analyzer is inert.",
            )
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - depends on deployment
            raise AnalyzerError(
                "not_configured",
                "The 'openai' package is not installed. It is the client for "
                "OpenAI-compatible servers; add it to run a local model.",
            ) from exc

        self._client = openai.OpenAI(
            base_url=self.base_url,
            # Local servers ignore this but the client insists on a value.
            api_key=settings.openai_api_key or "not-needed",
            timeout=self.timeout,
            max_retries=settings.openai_max_retries,
        )
        return self._client

    # -- prompt -----------------------------------------------------------

    def messages(self, request: AnalysisRequest, *, with_schema: bool) -> list[dict]:
        system = f"{SYSTEM_PROMPT}\n\n{REGULATORY_CONTEXT}\n\n{policy_block(request)}"
        if with_schema:
            system = f"{system}\n\n{json_schema_hint()}"
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user_message(request)},
        ]

    def _response_format(self, mode: str) -> dict[str, Any] | None:
        if mode == "json_schema":
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": "complaint_triage",
                    "strict": True,
                    "schema": response_schema(),
                },
            }
        if mode == "json_object":
            return {"type": "json_object"}
        return None

    # -- public API -------------------------------------------------------

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        client = self._get_client()
        modes = STRUCTURED_MODES[STRUCTURED_MODES.index(self._mode) :]
        last_error: Exception | None = None

        for mode in modes:
            kwargs: dict[str, Any] = {
                "model": self.model,
                "messages": self.messages(request, with_schema=mode != "json_schema"),
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
            }
            response_format = self._response_format(mode)
            if response_format is not None:
                kwargs["response_format"] = response_format

            try:
                completion = client.chat.completions.create(**kwargs)
            except Exception as exc:
                if self._is_unsupported_format(exc) and mode != modes[-1]:
                    log.warning(
                        "%s does not support response_format=%s; falling back",
                        self.base_url,
                        mode,
                    )
                    last_error = exc
                    continue
                raise self._translate(exc) from exc

            if mode != self._mode:
                log.info("structured output mode settled on %r", mode)
                self._mode = mode
            return self._to_result(completion)

        raise self._translate(last_error or RuntimeError("no structured mode worked"))

    @staticmethod
    def _is_unsupported_format(exc: Exception) -> bool:
        """Did the server reject the response_format rather than the request?"""
        message = str(exc).lower()
        if "response_format" in message or "json_schema" in message:
            return True
        status = getattr(exc, "status_code", None)
        return status in (400, 404, 422) and "schema" in message

    # -- response handling -------------------------------------------------

    def _to_result(self, completion: Any) -> AnalysisResult:
        choices = getattr(completion, "choices", None)
        if not choices:
            raise AnalyzerError("empty_completion", "no choices in the response")

        choice = choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            raise AnalyzerError(
                "upstream_error",
                "the model hit max_tokens; raise RESOLVIA_OPENAI_MAX_TOKENS",
            )

        text = (getattr(choice.message, "content", None) or "").strip()
        if not text:
            raise AnalyzerError("empty_completion", "the model returned no text")

        data = self._parse_json(text)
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
                confidence=float(data.get("confidence", 0.5)),
                detected_language=str(data.get("detectedLanguage") or "").lower()[:5]
                or None,
                analyzer_name=self.name,
                analyzer_model=self.model,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise AnalyzerError("schema_mismatch", str(exc)) from exc

    @staticmethod
    def _parse_json(text: str) -> dict:
        """Salvage the object from whatever the model wrapped it in.

        Constrained decoding makes this unnecessary; without it, smaller models
        routinely add a code fence or a sentence of preamble.
        """
        candidate = text
        if candidate.startswith("```"):
            candidate = candidate.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            found = _JSON_BLOCK.search(text)
            if not found:
                raise AnalyzerError(
                    "invalid_json", "no JSON object found in the response"
                ) from None
            try:
                data = json.loads(found.group(0))
            except json.JSONDecodeError as exc:
                raise AnalyzerError("invalid_json", str(exc)) from exc
        if not isinstance(data, dict):
            raise AnalyzerError("invalid_json", "top-level value is not an object")
        return data

    # -- error translation -------------------------------------------------

    @staticmethod
    def _translate(exc: Exception) -> AnalyzerError:
        if isinstance(exc, AnalyzerError):
            return exc
        try:
            import openai
        except ImportError:  # pragma: no cover
            return AnalyzerError("unknown", str(exc))

        if isinstance(exc, openai.AuthenticationError):
            return AnalyzerError("not_granted", str(exc))
        if isinstance(exc, openai.PermissionDeniedError):
            return AnalyzerError("not_granted", str(exc))
        if isinstance(exc, openai.NotFoundError):
            return AnalyzerError(
                "not_declared",
                f"the server does not know model {settings.openai_model!r}: {exc}",
            )
        if isinstance(exc, openai.RateLimitError):
            return AnalyzerError("rate_limited", str(exc))
        if isinstance(exc, openai.BadRequestError):
            message = str(exc).lower()
            if "context" in message or "too long" in message or "token" in message:
                return AnalyzerError("prompt_too_large", str(exc))
            return AnalyzerError("upstream_error", str(exc))
        if isinstance(exc, openai.APITimeoutError):
            return AnalyzerError("timeout", str(exc))
        if isinstance(exc, openai.APIConnectionError):
            return AnalyzerError(
                "network_disabled",
                f"cannot reach {settings.openai_base_url}: {exc}. Is the model "
                "server running?",
            )
        if isinstance(exc, openai.APIStatusError):
            return AnalyzerError("upstream_error", str(exc))
        log.exception("unrecognised open-model failure")
        return AnalyzerError("unknown", f"{type(exc).__name__}: {exc}")
