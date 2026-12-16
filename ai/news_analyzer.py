# -*- coding: utf-8 -*-
"""新闻摘要与行业事件分类（默认离线、可选外部 AI）。

离线结果完全由输入新闻条目构成：标题、来源、日期、摘要均来自原数据；
缺失的发布时间保留 None，重复新闻按归一化内容去重。
外部 AI 只在调用方显式传入 provider 时启用，其输出必须通过 evidence 校验。
"""
from __future__ import annotations

from typing import Any

from . import prompts
from .evidence import (
    Evidence,
    EvidenceSet,
    clean_display,
    clean_text,
    provider_meta,
    safe_provider_claims,
)

NEWS_EVENT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("业绩", ("业绩预告", "业绩快报", "年报", "半年报", "季报", "营收", "净利润",
             "扭亏", "预增", "预减", "同比增长", "同比下降")),
    ("重大合同", ("中标", "订单", "合同", "协议", "战略合作")),
    ("增减持", ("增持", "减持", "回购", "股权激励", "员工持股")),
    ("融资", ("定增", "配股", "可转债", "非公开发行", "募集资金", "IPO")),
    ("诉讼风险", ("诉讼", "仲裁", "行政处罚", "监管函", "立案", "调查", "违规",
                 "警示函", "退市")),
    ("停复牌", ("停牌", "复牌")),
    ("分红", ("分红", "派息", "送转")),
    ("并购重组", ("重组", "收购", "并购", "资产注入", "借壳")),
    ("产能项目", ("投产", "扩产", "产能建设", "重大项目")),
]


def classify_event(text: Any) -> list[str]:
    s = clean_text(text)
    labels: list[str] = []
    for label, words in NEWS_EVENT_RULES:
        if any(w in s for w in words) and label not in labels:
            labels.append(label)
    return labels or ["其他"]


def _provider_empty(provider: Any, note: str) -> dict[str, Any]:
    return {
        "status": "off",
        "note": note,
        "claims": [],
        "rejected": [],
        "rejected_count": 0,
        "uncertainties": [],
        "provider": provider_meta(provider),
    }


def _input_items(payload: Any) -> tuple[list[dict[str, Any]], str, str]:
    """读取 newsclient 结果或直接列表；未知输入明确登记状态。"""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)], ("ok" if payload else "empty"), ""
    if not isinstance(payload, dict):
        return [], "failed", "新闻输入既不是对象也不是数组"
    items = payload.get("items")
    if items is None and ("title" in payload or "summary" in payload):
        items = [payload]
    if items is None:
        items = []
    if not isinstance(items, list):
        return [], "failed", "新闻 items 不是数组"
    clean_items = [x for x in items if isinstance(x, dict)]
    status = clean_text(payload.get("status")) or ("ok" if clean_items else "empty")
    note = clean_text(payload.get("note"))
    return clean_items, status, note


def analyze_news(
    payload: Any,
    provider: Any = None,
    evidence: EvidenceSet | None = None,
    target_label: str = "",
    max_items: int = 20,
) -> dict[str, Any]:
    """生成确定性的新闻摘要/事件分类，并可选叠加已校验的 AI claims。"""
    evset = evidence or EvidenceSet("N")
    raw_items, input_status, input_note = _input_items(payload)
    items: list[dict[str, Any]] = []
    used_evidence: list[Evidence] = []
    with_time = with_source = with_summary = with_url = 0
    missing_time: list[str] = []
    missing_source: list[str] = []
    missing_summary: list[str] = []
    seen_ev: set[str] = set()

    for raw in raw_items[:max_items]:
        title = clean_display(raw.get("title"), 240)
        body = clean_text(raw.get("content") or raw.get("summary") or "")
        if not title and not body:
            continue
        if not title:
            title = clean_display(body, 60)
        summary_raw = clean_text(raw.get("summary") or raw.get("content") or "")
        date_raw = clean_text(
            raw.get("date") or raw.get("published_at") or raw.get("time") or ""
        )
        source_raw = clean_text(raw.get("source") or raw.get("provider") or "")
        url_raw = clean_text(raw.get("url") or raw.get("link") or "")
        event_types = classify_event(title + " " + body)
        ev = evset.add(
            kind="news",
            source=source_raw,
            title=title,
            published_at=date_raw or None,
            url=url_raw,
            excerpt=clean_display(summary_raw or body, 400),
            text=title + ("\n" + body if body else ""),
            meta={"event_types": event_types},
        )
        if ev.id in seen_ev:
            continue
        seen_ev.add(ev.id)
        used_evidence.append(ev)
        if date_raw:
            with_time += 1
        else:
            missing_time.append(ev.id)
        if source_raw:
            with_source += 1
        else:
            missing_source.append(ev.id)
        if summary_raw:
            with_summary += 1
        else:
            missing_summary.append(ev.id)
        if url_raw:
            with_url += 1
        items.append({
            "evidence_id": ev.id,
            "title": ev.title,
            "published_at": ev.published_at,
            "source": ev.source,
            "url": ev.url,
            "summary": clean_display(summary_raw, 800) or None,
            "event_types": event_types,
        })

    counts = {
        "items": len(items),
        "with_time": with_time,
        "with_source": with_source,
        "with_summary": with_summary,
        "with_url": with_url,
    }
    events: list[dict[str, Any]] = []
    for label, _ in NEWS_EVENT_RULES:
        ids = [it["evidence_id"] for it in items if label in it["event_types"]]
        if ids:
            events.append({"type": label, "count": len(ids), "evidence_ids": ids})
    other_ids = [it["evidence_id"] for it in items if "其他" in it["event_types"]]
    if other_ids:
        events.append({"type": "其他", "count": len(other_ids), "evidence_ids": other_ids})

    if items:
        p_res = safe_provider_claims(
            provider,
            prompts.SYSTEM_GUARDRAILS,
            prompts.news_user(used_evidence, target_label),
            evset,
        )
    else:
        p_res = _provider_empty(provider, "没有可分析的新闻条目，未调用外部 AI。")

    uncertainties: list[str] = []
    if missing_time:
        uncertainties.append(
            f"{len(missing_time)} 条新闻没有发布时间，已保留为空，不能当作当日信息："
            + "、".join(missing_time[:8])
        )
    if missing_source:
        uncertainties.append(f"{len(missing_source)} 条新闻没有来源，已标注“来源未注明”。")
    if missing_summary:
        uncertainties.append(f"{len(missing_summary)} 条新闻没有摘要/正文，无法核验事件细节。")
    uncertainties.extend(p_res.get("uncertainties") or [])

    out: dict[str, Any] = {
        "status": "ok" if items else "empty",
        "input_status": input_status,
        "input_note": input_note,
        "target": clean_text(target_label),
        "items": items,
        "events": events,
        "claims": p_res.get("claims") or [],
        "provider": p_res,
        "uncertainties": uncertainties,
        "evidence": [e.to_dict() for e in used_evidence],
        "counts": counts,
        "method": "离线抽取式摘要 + 关键词事件分类；外部 AI 输出须通过证据校验。",
    }
    return out
