# -*- coding: utf-8 -*-
"""阶段6可选 AI 辅助模块：证据优先、默认离线、失败可降级。"""
from .evidence import (
    Evidence,
    EvidenceSet,
    contains_trade_directive,
    parse_json_object,
    provider_meta,
    safe_provider_claims,
    validate_claims,
    verify_quote,
)
from .provider import OpenAICompatibleProvider, ProviderError, load_provider_from_env
from .news_analyzer import analyze_news, classify_event
from .announcement_analyzer import (
    analyze_announcements,
    classify_announcement,
    extract_financials,
    normalize_financials,
)
from .report_assistant import assist_report, render_markdown, unpack_facts

__all__ = [
    "Evidence",
    "EvidenceSet",
    "OpenAICompatibleProvider",
    "ProviderError",
    "analyze_news",
    "analyze_announcements",
    "assist_report",
    "classify_event",
    "classify_announcement",
    "contains_trade_directive",
    "extract_financials",
    "load_provider_from_env",
    "normalize_financials",
    "parse_json_object",
    "provider_meta",
    "render_markdown",
    "safe_provider_claims",
    "unpack_facts",
    "validate_claims",
    "verify_quote",
]
