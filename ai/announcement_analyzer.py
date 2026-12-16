# -*- coding: utf-8 -*-
"""上市公司公告分析、财务指标抽取与结构化财务信息整理。

关键约束：
- 只从公告正文/结构化输入抽取，不使用外部常识补齐；
- 找不到的指标不填 0，明确进入 missing_metrics；
- 结构化输入中的 0 是有效值，必须保留；
- 每一条公告与财务记录都登记 evidence，保留来源与发布时间（缺失则为 None）。
"""
from __future__ import annotations

import json
import re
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

ANNOUNCEMENT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("业绩报告", ("年度报告", "半年度报告", "季度报告", "业绩预告", "业绩快报",
                 "营业收入", "净利润", "亏损", "扭亏", "预增", "预减")),
    ("重大合同", ("中标", "合同", "订单", "战略合作", "框架协议")),
    ("增减持", ("增持", "减持", "回购", "员工持股", "股权激励")),
    ("再融资", ("非公开发行", "向特定对象发行", "可转债", "配股", "定增", "募集资金")),
    ("并购重组", ("重大资产重组", "收购", "并购", "资产出售", "资产注入")),
    ("诉讼风险", ("诉讼", "仲裁", "行政处罚", "立案调查", "监管措施", "风险警示",
                 "退市")),
    ("停复牌", ("停牌", "复牌")),
    ("分红", ("利润分配", "分红", "派息", "送转")),
    ("项目/产能", ("投产", "扩产", "产能建设", "重大项目")),
]

# canonical_name -> 可接受的原文字段名
METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "营业收入": ("营业收入", "营业总收入"),
    "归母净利润": ("归属于上市公司股东的净利润", "归母净利润"),
    "扣非净利润": ("扣除非经常性损益的净利润", "扣非净利润"),
    "经营现金流": ("经营活动产生的现金流量净额", "经营现金流"),
    "基本每股收益": ("基本每股收益", "每股收益"),
    "ROE": ("加权平均净资产收益率", "净资产收益率", "ROE"),
    "毛利率": ("毛利率",),
    "研发费用": ("研发费用", "研发投入"),
    "总资产": ("总资产",),
    "净资产": ("归属于上市公司股东的净资产", "净资产"),
    "资产负债率": ("资产负债率",),
}

PRIMARY_METRICS: tuple[str, ...] = (
    "营业收入", "归母净利润", "扣非净利润", "经营现金流",
    "基本每股收益", "ROE", "毛利率", "研发费用",
)

UNITS: tuple[str, ...] = ("元/股", "亿元", "万元", "元", "%", "倍", "个百分点", "股")
_COMPARE_WORDS = ("同比", "环比", "增长", "下降", "减少", "增加", "提升", "下滑",
                  "较上年", "较上期", "变动")


def classify_announcement(text: Any) -> list[str]:
    s = clean_text(text)
    labels: list[str] = []
    for label, words in ANNOUNCEMENT_RULES:
        if any(w in s for w in words) and label not in labels:
            labels.append(label)
    return labels or ["其他"]


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"[。；;!?！？\n]+", clean_text(text))
    return [p.strip() for p in parts if p and p.strip()]


def _canonical_name(name: Any) -> str:
    s = clean_text(name)
    if not s:
        return ""
    for canonical, aliases in METRIC_ALIASES.items():
        if s == canonical or s in aliases:
            return canonical
    return s


def _unit_in(text: str) -> str | None:
    for unit in UNITS:
        if unit in text:
            return unit
    return None


def _extract_metric_from_sentence(sentence: str, canonical: str) -> dict[str, Any] | None:
    labels = METRIC_ALIASES.get(canonical, (canonical,))
    for label in labels:
        for match in re.finditer(re.escape(label), sentence, flags=re.I):
            # “占营业收入10%”这类比例句不应被识别为营业收入本身。
            before = sentence[max(0, match.start() - 4):match.start()]
            if "占" in before or "较" in before or "比" in before:
                continue
            tail = sentence[match.end():]
            # “净资产收益率”不是“净资产”金额，避免把 ROE 的百分比误填成净资产。
            if canonical == "净资产" and tail.startswith("收益率"):
                continue
            annot_unit = None
            am = re.match(r"\s*[（(]([^）)]{1,16})[）)]", tail)
            if am:
                annot_unit = _unit_in(am.group(1))
                tail = tail[am.end():]
            mm = re.match(
                r"([^\d\n]{0,28}?)(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|元/股|元|%|倍|个百分点|股)?",
                tail,
            )
            if not mm:
                continue
            gap, value, suffix = mm.groups()
            if any(w in gap for w in _COMPARE_WORDS):
                continue
            unit = suffix or annot_unit
            if not unit:
                continue
            return {
                "name": canonical,
                "value": value.replace(",", ""),
                "unit": unit,
                "quote": sentence,
            }
    return None


def extract_financials(text: Any) -> list[dict[str, Any]]:
    """从公告正文抽取已知指标；找不到的指标不会出现在返回值中。"""
    sentences = _split_sentences(clean_text(text))
    out: list[dict[str, Any]] = []
    for canonical in METRIC_ALIASES:
        for sentence in sentences:
            rec = _extract_metric_from_sentence(sentence, canonical)
            if rec:
                out.append(rec)
                break
    return out


def normalize_financials(payload: Any) -> list[dict[str, Any]]:
    """把 JSON 财务数据规整为记录；保留 0，跳过 null/空值。"""
    items: list[Any]
    if payload is None:
        return []
    if isinstance(payload, dict):
        if "name" in payload and ("value" in payload or "amount" in payload):
            items = [payload]
        else:
            items = []
            for name, value in payload.items():
                if isinstance(value, dict):
                    rec = dict(value)
                    rec.setdefault("name", name)
                    items.append(rec)
                else:
                    items.append({"name": name, "value": value})
    elif isinstance(payload, list):
        items = payload
    else:
        return []

    out: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        name = _canonical_name(raw.get("name") or raw.get("metric") or raw.get("key"))
        value = raw.get("value") if "value" in raw else raw.get("amount")
        if not name or value is None or (isinstance(value, str) and not value.strip()):
            continue
        unit = clean_text(raw.get("unit"))
        out.append({
            "name": name,
            "value": value,
            "unit": unit,
            "period": clean_text(raw.get("period")) or None,
            "source": clean_text(raw.get("source")),
            "published_at": clean_text(raw.get("published_at") or raw.get("date")) or None,
            "url": clean_text(raw.get("url")),
            "art_code": clean_text(raw.get("art_code") or raw.get("code")),
        })
    return out


def _input_items(payload: Any) -> tuple[list[dict[str, Any]], str]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)], ("ok" if payload else "empty")
    if not isinstance(payload, dict):
        return [], "failed"
    items = payload.get("items")
    if items is None and ("title" in payload or "content" in payload):
        items = [payload]
    if items is None:
        items = []
    if not isinstance(items, list):
        return [], "failed"
    return [x for x in items if isinstance(x, dict)], clean_text(payload.get("status")) or (
        "ok" if items else "empty"
    )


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


def analyze_announcements(
    payload: Any,
    financials: Any = None,
    provider: Any = None,
    evidence: EvidenceSet | None = None,
    target_label: str = "",
    max_items: int = 20,
) -> dict[str, Any]:
    """公告要点、分类与财务抽取；AI 输出必须引用 evidence 并通过校验。"""
    evset = evidence or EvidenceSet("A")
    raw_items, input_status = _input_items(payload)
    items: list[dict[str, Any]] = []
    used_evidence: list[Evidence] = []
    financials_out: list[dict[str, Any]] = []
    seen_fin: set[tuple[str, str, str, str]] = set()
    seen_ev: set[str] = set()
    missing_time = missing_source = missing_content = 0

    for raw in raw_items[:max_items]:
        title = clean_display(raw.get("title"), 240)
        content = clean_text(raw.get("content") or raw.get("text") or "")
        if not title and not content:
            continue
        if not title:
            title = clean_display(content, 60)
        date_raw = clean_text(
            raw.get("date") or raw.get("ann_date") or raw.get("published_at") or ""
        )
        source = clean_text(raw.get("source") or "")
        url = clean_text(raw.get("url") or "")
        explicit_type = clean_text(raw.get("type") or raw.get("category") or "")
        labels = classify_announcement(title + " " + content)
        if explicit_type and explicit_type not in labels and explicit_type != "公告":
            labels.insert(0, explicit_type)
        ev = evset.add(
            kind="announcement",
            source=source,
            title=title,
            published_at=date_raw or None,
            url=url,
            excerpt=clean_display(content, 400),
            text=title + ("\n" + content if content else ""),
            meta={"event_types": labels, "art_code": clean_text(raw.get("art_code") or "")},
        )
        if ev.id in seen_ev:
            continue
        seen_ev.add(ev.id)
        used_evidence.append(ev)
        if not date_raw:
            missing_time += 1
        if not source:
            missing_source += 1
        if not content:
            missing_content += 1
        sentences = _split_sentences(content) if content else []
        key_points = [clean_display(s, 260) for s in sentences[:2]]

        extracted = extract_financials(content) if content else []
        for rec in extracted:
            key = (rec["name"], str(rec["value"]), rec["unit"], source)
            if key in seen_fin:
                continue
            seen_fin.add(key)
            financials_out.append({
                "name": rec["name"],
                "value": rec["value"],
                "unit": rec["unit"],
                "period": clean_text(raw.get("period")) or None,
                "origin": "text",
                "source": source,
                "published_at": date_raw or None,
                "url": url,
                "evidence_id": ev.id,
                "quote": rec["quote"],
            })

        items.append({
            "evidence_id": ev.id,
            "title": ev.title,
            "published_at": ev.published_at,
            "source": ev.source,
            "url": ev.url,
            "type": explicit_type or None,
            "event_types": labels,
            "key_points": key_points,
            "has_content": bool(content),
        })
    structured_missing_source = structured_missing_time = 0
    for rec in normalize_financials(financials):
        source = rec["source"]
        if not source:
            structured_missing_source += 1
        if not rec["published_at"]:
            structured_missing_time += 1
        key = (rec["name"], str(rec["value"]), rec["unit"], source)
        if key in seen_fin:
            continue
        seen_fin.add(key)
        ev = evset.add(
            kind="financial",
            source=source,
            title=f"财务指标：{rec['name']}",
            published_at=rec["published_at"],
            url=rec["url"],
            excerpt=f"{rec['name']}={rec['value']}{rec['unit']}",
            text=json.dumps(rec, ensure_ascii=False, default=str),
            meta={"period": rec["period"], "art_code": rec["art_code"]},
        )
        used_evidence.append(ev)
        financials_out.append({
            "name": rec["name"],
            "value": rec["value"],
            "unit": rec["unit"],
            "period": rec["period"],
            "origin": "structured",
            "source": source or ev.source,
            "published_at": rec["published_at"],
            "url": rec["url"],
            "evidence_id": ev.id,
            "quote": None,
        })

    if financials_out:
        present = {rec["name"] for rec in financials_out}
        missing_metrics = [m for m in PRIMARY_METRICS if m not in present]
    elif raw_items:
        missing_metrics = list(PRIMARY_METRICS)
    else:
        missing_metrics = []

    if used_evidence:
        p_res = safe_provider_claims(
            provider,
            prompts.SYSTEM_GUARDRAILS,
            prompts.announcement_user(used_evidence, target_label),
            evset,
        )
    else:
        p_res = _provider_empty(provider, "没有可分析的公告或财务证据，未调用外部 AI。")

    uncertainties: list[str] = []
    if missing_time:
        uncertainties.append(f"{missing_time} 条公告没有发布时间，已保留为空。")
    if missing_source:
        uncertainties.append(f"{missing_source} 条公告没有来源，已标注“来源未注明”。")
    if missing_content:
        uncertainties.append(f"{missing_content} 条公告未提供正文，无法核验公告要点与财务数字。")
    if structured_missing_source:
        uncertainties.append(f"{structured_missing_source} 条结构化财务记录没有来源。")
    if structured_missing_time:
        uncertainties.append(f"{structured_missing_time} 条结构化财务记录没有发布时间。")
    if missing_metrics:
        uncertainties.append(
            "未在已提供公告/财务数据中找到以下指标（不补 0）：" + "、".join(missing_metrics)
        )
    uncertainties.extend(p_res.get("uncertainties") or [])

    return {
        "status": "ok" if items or financials_out else "empty",
        "input_status": input_status,
        "target": clean_text(target_label),
        "items": items,
        "financials": financials_out,
        "missing_metrics": missing_metrics,
        "claims": p_res.get("claims") or [],
        "provider": p_res,
        "uncertainties": uncertainties,
        "evidence": [e.to_dict() for e in used_evidence],
        "counts": {
            "items": len(items),
            "financials": len(financials_out),
            "with_content": sum(1 for it in items if it["has_content"]),
        },
        "method": "关键词分类 + 正则财务抽取；缺失指标不填 0；外部 AI 输出须通过证据校验。",
    }
