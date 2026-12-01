"""Analyzer selection.

RESOLVIA_ANALYZER picks the engine:

* ``auto`` (default) — Claude when an API key is configured, otherwise the
  offline keyword stand-in. This is what lets the same build run in production
  and on a development machine with no key.
* ``anthropic`` — always Claude. Fails loudly if no key is set, which is what
  you want in production: silently degrading to keyword matching would ship
  worse replies without anyone noticing.
* ``local_rules`` — always the offline stand-in. No network calls.
"""

from __future__ import annotations

from functools import lru_cache

from ...config import settings
from .base import (
    ERROR_MESSAGES,
    NO_POLICY_MATCH,
    AnalysisRequest,
    AnalysisResult,
    Analyzer,
    AnalyzerError,
    PolicyDoc,
    validate_result,
)
from .local_rules import LocalRulesAnalyzer

__all__ = [
    "ERROR_MESSAGES",
    "NO_POLICY_MATCH",
    "AnalysisRequest",
    "AnalysisResult",
    "Analyzer",
    "AnalyzerError",
    "PolicyDoc",
    "analyzer_status",
    "get_analyzer",
    "reset_analyzer",
    "validate_result",
]


def _selected_engine() -> str:
    """Which engine a request would actually reach, given the configuration."""
    if settings.analyzer != "auto":
        return settings.analyzer
    # auto: a configured engine wins, Claude first, then the offline stand-in.
    if settings.anthropic_api_key:
        return "anthropic"
    if settings.openai_base_url:
        return "openai_compatible"
    return "local_rules"


@lru_cache(maxsize=1)
def get_analyzer() -> Analyzer:
    engine = _selected_engine()
    if engine == "anthropic":
        from .anthropic_llm import AnthropicAnalyzer

        return AnthropicAnalyzer()
    if engine == "openai_compatible":
        from .openai_compatible import OpenAICompatibleAnalyzer

        return OpenAICompatibleAnalyzer()
    return LocalRulesAnalyzer(confidence_floor=settings.analyzer_confidence_floor)


def reset_analyzer() -> None:
    """Drop the cached engine so a configuration change takes effect."""
    get_analyzer.cache_clear()


def analyzer_status() -> dict[str, object]:
    """Feeds the status pill: connecting / ready / degraded / off."""
    engine = _selected_engine()

    if engine == "anthropic":
        if not settings.anthropic_api_key:
            return {
                "state": "off",
                "engine": "anthropic",
                "model": settings.anthropic_model,
                "network": True,
                "drafting": "none",
                "dataLeavesNetwork": True,
                "message": ERROR_MESSAGES["not_configured"],
            }
        return {
            "state": "ready",
            "engine": "anthropic",
            "model": settings.anthropic_model,
            "network": True,
            "drafting": "generated",
            "dataLeavesNetwork": True,
            "message": (
                f"Claude ({settings.anthropic_model}, effort "
                f"{settings.anthropic_effort}) reads each complaint and drafts "
                "the reply. Complaint text is sent to the Anthropic API."
            ),
        }

    if engine == "openai_compatible":
        if not settings.openai_base_url or not settings.openai_model:
            return {
                "state": "off",
                "engine": "openai_compatible",
                "model": settings.openai_model or "unset",
                "network": True,
                "drafting": "none",
                "dataLeavesNetwork": None,
                "message": (
                    "Set RESOLVIA_OPENAI_BASE_URL and RESOLVIA_OPENAI_MODEL to "
                    "use a self-hosted or open model."
                ),
            }
        local = any(
            host in settings.openai_base_url
            for host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
        )
        return {
            "state": "ready",
            "engine": "openai_compatible",
            "model": settings.openai_model,
            "network": True,
            "drafting": "generated",
            # The whole point of this engine: on a loopback or in-house server,
            # complaint text never crosses the network.
            "dataLeavesNetwork": not local,
            "message": (
                f"{settings.openai_model} via {settings.openai_base_url}. "
                + (
                    "The server is local, so complaint text does not leave this "
                    "machine."
                    if local
                    else "Complaint text is sent to that server — confirm where "
                    "it runs before using real data."
                )
            ),
        }

    forced = settings.analyzer == "local_rules"
    return {
        "state": "degraded",
        "engine": "local_rules",
        "model": "keyword-rules/1.0",
        "network": False,
        "drafting": "template",
        "dataLeavesNetwork": False,
        "message": (
            "Offline fallback: keyword classification and templated holding "
            "replies, not generated ones. "
            + (
                "Set RESOLVIA_ANALYZER=auto with an API key or a model server."
                if forced
                else "Set RESOLVIA_ANTHROPIC_API_KEY, or RESOLVIA_OPENAI_BASE_URL "
                "for a self-hosted model."
            )
        ),
    }
