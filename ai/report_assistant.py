# -*- coding: utf-8 -*-
"""研究报告文字辅助：只消费 facts/新闻分析/公告分析，不修改规则结论。

输出明确分层：
1. 原始事实与规则引擎字段（原样引用，附 evidence ID）；
2. 模型推断（inference，显式标注、需人工复核）；
3. 事实型 AI 摘要（fact，引文通过逐字校验）；
4. 离线模板生成的研究文字辅助草稿（不是交易建议）。
"""
from __future__ import annotations

import copy
import json
import time
from typing import Any, Iterable

from . import prompts
from .evidence import (
    EvidenceSet,
    clean_display,
    clean_text,
    safe_provider_claims,
    provider_meta,
)


def unpack_facts(payload: Any) -> dict[str, Any]:
    """兼容 `desk.py facts` 的 data 包装与直接 facts 对象。"""
    if not isinstance(payload, dict):
        raise ValueError("facts 必须是 JSON 对象")
    inner = payload.get("data")
    if isinstance(inner, dict) and any(k in inner for k in ("meta", "stamp", "target")):
        return inner
    return payload


def _pick(mapping: Any, keys: Iterable[str]) -> dict[str, Any]:
    if not isinstance(mapping, dict):
        return {}
    return {k: copy.deepcopy(mapping[k]) for k in keys if k in mapping}


def _facts_digest(facts: dict[str, Any]) -> dict[str, Any]:
    meta = facts.get("meta") if isinstance(facts.get("meta"), dict) else {}
    stamp = facts.get("stamp") if isinstance(facts.get("stamp"), dict) else {}
    target = facts.get("target") if isinstance(facts.get("target"), dict) else {}
    quote = target.get("quote") if isinstance(target.get("quote"), dict) else None
    if quote is None and isinstance(facts.get("quote"), dict):
        quote = facts.get("quote")
    indicators = target.get("indicators") if isinstance(target.get("indicators"), dict) else None
    if indicators is None and isinstance(facts.get("indicators"), dict):
        indicators = facts.get("indicators")
    judge = facts.get("judge") if isinstance(facts.get("judge"), dict) else None
    regime = facts.get("regime") if isinstance(facts.get("regime"), dict) else None
    factors = facts.get("factors") if isinstance(facts.get("factors"), dict) else None
    conclusion = facts.get("conclusion") if isinstance(facts.get("conclusion"), dict) else None
    errors = facts.get("errors") if isinstance(facts.get("errors"), list) else []

    digest: dict[str, Any] = {
        "meta": _pick(meta, ("typ", "code", "name", "ts", "depth")),
        "stamp": _pick(stamp, ("asof", "basis", "source")),
        "quote": copy.deepcopy(quote),
        "indicators": copy.deepcopy(indicators),
        "judge": copy.deepcopy(judge),
        "regime": copy.deepcopy(regime),
        "factors": copy.deepcopy(factors),
        "conclusion": copy.deepcopy(conclusion),
        "data_quality": copy.deepcopy(
            facts.get("data_quality")
            or (conclusion or {}).get("data_quality")
        ),
        "errors": copy.deepcopy(errors),
    }
    return digest


def _profile_output(profile: Any) -> dict[str, Any] | None:
    if not isinstance(profile, dict):
        return None
    keys = ("name", "industry", "business", "listing_date", "source",
            "published_at", "url", "notes")
    out: dict[str, Any] = {}
    for k in keys:
        if k in profile and profile[k] not in (None, "", []):
            out[k] = copy.deepcopy(profile[k])
    if "business" not in out and profile.get("description"):
        out["business"] = clean_text(profile.get("description"))
    return out or None


def _label_from_facts(facts: dict[str, Any], target_label: str = "") -> str:
    if clean_text(target_label):
        return clean_text(target_label)
    meta = facts.get("meta") if isinstance(facts.get("meta"), dict) else {}
    name = clean_text(meta.get("name"))
    code = clean_text(meta.get("code"))
    typ = clean_text(meta.get("typ"))
    if name and code:
        return f"{name}（{typ}:{code}）" if typ else f"{name}（{code}）"
    return name or code or "未注明标的"


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    for it in items:
        s = clean_text(it)
        if s and s not in out:
            out.append(s)
    return out


def _news_digest(analysis: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(analysis, dict):
        return None
    return {
        "status": analysis.get("status"),
        "input_status": analysis.get("input_status"),
        "counts": analysis.get("counts"),
        "events": analysis.get("events") or [],
        "items": [
            {k: it.get(k) for k in ("evidence_id", "title", "published_at", "source",
                                    "summary", "event_types")}
            for it in (analysis.get("items") or []) if isinstance(it, dict)
        ],
        "uncertainties": analysis.get("uncertainties") or [],
    }


def _announcement_digest(analysis: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(analysis, dict):
        return None
    return {
        "status": analysis.get("status"),
        "input_status": analysis.get("input_status"),
        "counts": analysis.get("counts"),
        "items": [
            {k: it.get(k) for k in ("evidence_id", "title", "published_at", "source",
                                    "type", "event_types", "key_points", "has_content")}
            for it in (analysis.get("items") or []) if isinstance(it, dict)
        ],
        "financials": copy.deepcopy(analysis.get("financials") or []),
        "missing_metrics": analysis.get("missing_metrics") or [],
        "uncertainties": analysis.get("uncertainties") or [],
    }


def _provider_status_info(obj: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(obj, dict):
        return {"status": "not_run", "note": "该模块未运行。", "provider": {},
                "rejected_count": 0, "rejected": []}
    prov = obj.get("provider") if isinstance(obj.get("provider"), dict) else {}
    return {
        "status": obj.get("status") or "off",
        "note": obj.get("note") or "",
        "provider": prov.get("provider") or prov,
        "claims": obj.get("claims") or [],
        "rejected_count": obj.get("rejected_count") or 0,
        "rejected": obj.get("rejected") or [],
        "uncertainties": obj.get("uncertainties") or [],
    }


def _fact_coverage_gaps(
    facts: dict[str, Any],
    fundamentals: dict[str, Any],
    news_analysis: dict[str, Any] | None,
    announcement_analysis: dict[str, Any] | None,
) -> list[str]:
    gaps: list[str] = []
    if not fundamentals.get("quote"):
        gaps.append("未提供当前行情快照（quote）；不补写价格。")
    if not fundamentals.get("profile"):
        gaps.append("未提供公司概况（行业/主营业务）；不补写。")
    if not (announcement_analysis and announcement_analysis.get("items")):
        gaps.append("未提供公告；不补写公告标题、日期或正文。")
    if not (announcement_analysis and announcement_analysis.get("financials")):
        gaps.append("未提供可抽取的财务指标；缺失指标不填 0。")
    if not (news_analysis and news_analysis.get("items")):
        gaps.append("未提供新闻；不补写新闻事件。")
    errors = facts.get("errors") or []
    if errors:
        gaps.append(f"facts 记录了 {len(errors)} 条数据错误/降级，请复核原始数据源。")
    if (facts.get("conclusion") or {}).get("data_quality"):
        gaps.append("规则引擎自带的数据质量提示见 conclusion.data_quality，应与本报告一并阅读。")
    return gaps


def _all_claims(
    news_analysis: dict[str, Any] | None,
    announcement_analysis: dict[str, Any] | None,
    report_provider: dict[str, Any],
) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    for module, analysis in (("news", news_analysis), ("announcement", announcement_analysis)):
        if not isinstance(analysis, dict):
            continue
        for claim in analysis.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            rec = copy.deepcopy(claim)
            rec["module"] = module
            claims.append(rec)
    for claim in report_provider.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        rec = copy.deepcopy(claim)
        rec["module"] = "report"
        claims.append(rec)
    return claims


def _merge_unique_strings(*groups: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for group in groups:
        for item in group or []:
            s = clean_text(item)
            if s and s not in out:
                out.append(s)
    return out


def _format_scalar(value: Any) -> str:
    if value is None or value == "":
        return "未提供"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, (dict, list)):
        try:
            return clean_display(json.dumps(value, ensure_ascii=False, default=str), 500)
        except Exception:
            return clean_display(str(value), 500)
    return clean_display(str(value), 500)


def _md_cell(value: Any, limit: int = 160) -> str:
    return clean_display(_format_scalar(value), limit).replace("|", "\\|")


def _cite(ids: Iterable[Any]) -> str:
    vals = [clean_text(x) for x in (ids or []) if clean_text(x)]
    return "、".join(f"[{x}]" for x in vals) if vals else "（无证据引用）"


def _rule_section(facts: dict[str, Any]) -> list[str]:
    judge = facts.get("judge") if isinstance(facts.get("judge"), dict) else {}
    regime = facts.get("regime") if isinstance(facts.get("regime"), dict) else {}
    factors = facts.get("factors") if isinstance(facts.get("factors"), dict) else {}
    conclusion = facts.get("conclusion") if isinstance(facts.get("conclusion"), dict) else {}
    lines: list[str] = []
    if judge:
        lines.append(f"- 规则引擎判断：{_format_scalar(judge.get('lean'))}；"
                     f"评分：{_format_scalar(judge.get('score'))}（规则打分口径，不是概率）。")
    else:
        lines.append("- 规则引擎判断：未提供。")
    if regime:
        lines.append(f"- 市场状态：{_format_scalar(regime.get('label') or regime.get('label_name'))}；"
                     f"规则：{_format_scalar(regime.get('rule'))}。")
    if factors:
        lines.append(f"- 五因子综合分 S：{_format_scalar(factors.get('score'))}；"
                     f"覆盖度：{_format_scalar(factors.get('coverage'))}。")
    if conclusion:
        lines.append("- 规则引擎结论要素（原样引用）：")
        for label, key in (
            ("当前判断", "judgement"),
            ("支持依据", "support"),
            ("风险因素", "risks"),
            ("成立条件", "conditions"),
            ("可能推翻判断的反证", "refutes"),
            ("数据质量提示", "data_quality"),
            ("口径", "note"),
        ):
            val = conclusion.get(key)
            lines.append(f"  - {label}：{_format_scalar(val)}")
    return lines


def _evidence_rows(evidence_items: list[dict[str, Any]]) -> list[str]:
    rows = [
        "| ID | 类型 | 来源 | 标题 | 发布时间 | URL |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for ev in evidence_items:
        rows.append("| " + " | ".join([
            _md_cell(ev.get("id"), 30),
            _md_cell(ev.get("kind"), 30),
            _md_cell(ev.get("source"), 80),
            _md_cell(ev.get("title"), 100),
            _md_cell(ev.get("published_at") or "未知", 40),
            _md_cell(ev.get("url") or "未提供", 120),
        ]) + " |")
    return rows


def _claim_lines(claims: list[dict[str, Any]], kind: str) -> list[str]:
    out: list[str] = []
    for c in claims:
        if c.get("kind") != kind:
            continue
        meta = []
        if c.get("confidence"):
            meta.append("置信度：" + clean_text(c.get("confidence")))
        out.append(
            f"- （{clean_text(c.get('module')) or 'ai'}）{clean_display(c.get('text'), 400)}"
            f" {_cite(c.get('evidence_ids'))}"
            + ("；" + "；".join(meta) if meta else "")
        )
        if kind == "fact" and c.get("quotes"):
            for q in c.get("quotes") or []:
                out.append(f"  - 原文引文：“{clean_display(q, 300)}”")
    return out


def render_markdown(assistant: dict[str, Any], generated_at: str | None = None) -> str:
    f = assistant.get("fundamentals") or {}
    identity = f.get("identity") or {}
    label = clean_text(identity.get("label")) or assistant.get("target") or "未注明标的"
    asof = clean_text(identity.get("asof")) or "未知"
    source = clean_text(identity.get("source")) or "未提供"
    claims = assistant.get("claims") or []
    evidence_items = assistant.get("evidence") or []
    open_gaps = f.get("data_gaps") or []
    service = assistant.get("service") or {}
    now = generated_at or assistant.get("generated_at") or time.strftime("%Y-%m-%d %H:%M")
    lines: list[str] = [
        f"# AI 投研辅助报告：{label}",
        "",
        f"> 生成时间：{now}；信息截止：{asof}；事实来源：{source}",
        "> 本报告只整理输入事实与可选 AI 摘要，不构成投资建议，不是未来收益概率；"
        "AI 摘要与推断需人工复核。",
        "",
        "## 0. 结论摘要",
        "",
    ]
    judge = f.get("rules", {}).get("judge") or {}
    regime = f.get("rules", {}).get("regime") or {}
    factors = f.get("rules", {}).get("factors") or {}
    lines.extend([
        f"- 规则引擎：{_format_scalar(judge.get('lean'))}（评分 "
        f"{_format_scalar(judge.get('score'))}，非概率）。",
        f"- 市场状态：{_format_scalar(regime.get('label') or regime.get('label_name'))}；"
        f"五因子 S：{_format_scalar(factors.get('score'))}。",
        f"- AI 服务：{clean_text(service.get('overall')) or '未启用'}；"
        f"数据缺口 {len(open_gaps)} 条。",
        "",
        "## 1. 原始事实与规则引擎",
        "",
        "### 1.1 行情快照（facts）",
        "",
    ])
    quote = f.get("quote")
    if isinstance(quote, dict) and quote:
        for key in ("price", "open", "high", "low", "prev_close", "pct",
                    "volume", "amount", "asof", "time"):
            if key in quote:
                lines.append(f"- {key}：{_format_scalar(quote.get(key))}")
        other = {k: v for k, v in quote.items()
                 if k not in ("price", "open", "high", "low", "prev_close", "pct",
                              "volume", "amount", "asof", "time")}
        for key, val in other.items():
            lines.append(f"- {clean_text(key)}：{_format_scalar(val)}")
    else:
        lines.append("- 未提供行情快照（不补写）。")

    lines.extend(["", "### 1.2 技术指标", ""])
    indicators = f.get("indicators")
    if isinstance(indicators, dict) and indicators:
        for key, val in indicators.items():
            if isinstance(val, (dict, list)):
                continue
            lines.append(f"- {clean_text(key)}：{_format_scalar(val)}")
    else:
        lines.append("- 未提供技术指标。")

    lines.extend(["", "### 1.3 规则引擎与五因子（未被 AI 修改）", ""])
    lines.extend(_rule_section(assistant.get("facts_snapshot") or {}))

    lines.extend(["", "### 1.4 新闻", ""])
    news = assistant.get("news_analysis") or {}
    if news.get("items"):
        for it in news["items"]:
            lines.append(
                f"- [{clean_text(it.get('evidence_id'))}] {_format_scalar(it.get('title'))}"
                f"（来源：{_format_scalar(it.get('source'))}；"
                f"发布时间：{_format_scalar(it.get('published_at'))}；"
                f"分类：{'、'.join(it.get('event_types') or ['其他'])}）"
            )
            if it.get("summary"):
                lines.append(f"  - 摘要：{clean_display(it.get('summary'), 500)}")
    else:
        lines.append("- 未提供新闻（不补写）。")

    lines.extend(["", "### 1.5 公告", ""])
    ann = assistant.get("announcement_analysis") or {}
    if ann.get("items"):
        for it in ann["items"]:
            lines.append(
                f"- [{clean_text(it.get('evidence_id'))}] {_format_scalar(it.get('title'))}"
                f"（类型：{_format_scalar(it.get('type'))}；"
                f"来源：{_format_scalar(it.get('source'))}；"
                f"发布时间：{_format_scalar(it.get('published_at'))}；"
                f"分类：{'、'.join(it.get('event_types') or ['其他'])}）"
            )
            if it.get("key_points"):
                for point in it.get("key_points") or []:
                    lines.append(f"  - 要点：{clean_display(point, 300)}")
            elif not it.get("has_content"):
                lines.append("  - 未提供公告正文（不补写）。")
    else:
        lines.append("- 未提供公告（不补写）。")

    lines.extend(["", "### 1.6 财务指标", ""])
    fin = ann.get("financials") or []
    if fin:
        lines.extend([
            "| 指标 | 数值 | 单位 | 期间 | 来源 | 依据 |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for rec in fin:
            lines.append("| " + " | ".join([
                _md_cell(rec.get("name"), 60),
                _md_cell(rec.get("value"), 60),
                _md_cell(rec.get("unit"), 30),
                _md_cell(rec.get("period"), 50),
                _md_cell(rec.get("source"), 80),
                _cite([rec.get("evidence_id")]),
            ]) + " |")
        missing = ann.get("missing_metrics") or []
        if missing:
            lines.extend(["", "未找到的指标（不补 0）：" + "、".join(missing)])
    else:
        lines.append("- 未提供可抽取的财务指标（缺失指标不填 0）。")
        if ann.get("missing_metrics"):
            lines.append("- 未找到的指标：" + "、".join(ann.get("missing_metrics") or []))

    lines.extend(["", "### 1.7 公司概况", ""])
    profile = f.get("profile")
    if profile:
        for key in ("name", "industry", "business", "listing_date", "source",
                    "published_at", "url"):
            if key in profile:
                lines.append(f"- {key}：{_format_scalar(profile.get(key))}")
    else:
        lines.append("- 未提供公司概况（行业/主营业务）；不补写。")

    lines.extend(["", "### 1.8 数据缺口与不确定性", ""])
    if open_gaps:
        for gap in open_gaps:
            lines.append(f"- {clean_display(gap, 400)}")
    else:
        lines.append("- 未记录额外数据缺口。")
    for unc in assistant.get("uncertainties") or []:
        lines.append(f"- {clean_display(unc, 400)}")

    lines.extend(["", "## 2. 模型推断（未经独立核验，需人工复核）", ""])
    instr = _claim_lines(claims, "inference")
    if instr:
        lines.extend(instr)
    else:
        lines.append("- 没有通过校验的模型推断（外部 AI 未启用、调用失败或被拒收）。")

    lines.extend(["", "## 3. 事实型 AI 摘要（引文已逐字回查）", ""])
    facts_claims = _claim_lines(claims, "fact")
    if facts_claims:
        lines.extend(facts_claims)
    else:
        lines.append("- 没有通过校验的事实型 AI 摘要；以上事实段由离线规则整理。")

    lines.extend(["", "## 4. 研究报告文字辅助草稿（离线模板，不是投资建议）", ""])
    lines.extend(_draft_lines(assistant, label, asof, source))

    lines.extend(["", "## 5. 来源、发布时间与证据清单", ""])
    lines.extend(_evidence_rows(evidence_items))

    lines.extend(["", "## 6. 方法与限制", ""])
    lines.extend([
        "- 所有事实型 AI 摘要都要求引文是对应 evidence 正文的逐字子串；"
        "未能回查或含买卖指令的输出被丢弃。",
        "- 外部 AI 通过环境变量开启，默认离线；服务不可用时使用本报告的离线结果。",
        "- 新闻/公告缺失字段保持“未提供/未知”，财务指标缺失不填 0。",
        "- 本模块不写入行情数据库，不调用交易接口，不替代规则引擎。",
        "- 评分、规则结论与 AI 摘要都不是未来收益概率；本报告不构成投资建议。",
    ])

    lines.extend(["", "## 7. AI 服务状态", ""])
    for module, label_cn in (("news", "新闻摘要"), ("announcement", "公告分析"),
                             ("report", "研究报告文字辅助")):
        info = service.get("modules", {}).get(module) or {}
        prov = info.get("provider") or {}
        lines.append(
            f"- {label_cn}：{clean_text(info.get('status')) or 'not_run'}；"
            f"模型：{clean_text(prov.get('model')) or '未启用'}；"
            f"说明：{clean_display(info.get('note'), 300) or '无'}；"
            f"拒收输出：{info.get('rejected_count') or 0} 条。"
        )
    lines.extend(["", "---", "> 本报告由“投研分析台 v2.0”阶段6可选 AI 辅助模块生成；"
                  "不保证信息完整性或准确性，请以交易所公告、公司披露和持牌机构信息为准。"])
    return "\n".join(lines)


def _draft_lines(assistant: dict[str, Any], label: str, asof: str, source: str) -> list[str]:
    f = assistant.get("fundamentals") or {}
    judge = f.get("rules", {}).get("judge") or {}
    regime = f.get("rules", {}).get("regime") or {}
    factors = f.get("rules", {}).get("factors") or {}
    profile = f.get("profile") or {}
    ann = assistant.get("announcement_analysis") or {}
    news = assistant.get("news_analysis") or {}
    lines = [
        f"- 【研究摘要】{label}；信息截止 {asof}，来源 {source}。"
        f"规则引擎当前判断为 {_format_scalar(judge.get('lean'))}，"
        f"市场状态为 {_format_scalar(regime.get('label') or regime.get('label_name'))}，"
        f"五因子综合分为 {_format_scalar(factors.get('score'))}。",
        f"- 【公司与行业】{clean_display(profile.get('business'), 400) if profile.get('business') else '未提供公司概况/主营业务，待补充来源后核验。'}",
        f"- 【财务与经营】"
        + (
            "；".join(
                f"{rec.get('name')} {_format_scalar(rec.get('value'))}{rec.get('unit') or ''}"
                for rec in (ann.get("financials") or [])[:8]
            ) if ann.get("financials") else "未提供可抽取的财务指标（不补 0）。"
        ),
        "- 【事件与催化】"
        + (
            "；".join(
                f"{it.get('title')}（{'、'.join(it.get('event_types') or ['其他'])}）"
                for it in (news.get("items") or [])[:5]
            ) if news.get("items") else "未提供新闻或公告事件。"
        ),
        "- 【数据与口径】数据缺口与不确定性见 1.8；本段没有补充任何输入之外的数据。",
        "- 【结论】以上是事实整理与文字辅助，不构成评级、目标价或买卖建议，"
        "不预测未来收益。",
    ]
    return lines


def assist_report(
    facts: Any,
    target_label: str = "",
    news_analysis: dict[str, Any] | None = None,
    announcement_analysis: dict[str, Any] | None = None,
    profile: Any = None,
    provider: Any = None,
    evidence: EvidenceSet | None = None,
    now: str | None = None,
    max_items: int = 20,
) -> dict[str, Any]:
    """组装 AI 投研辅助报告；所有输入组件都是可选的。"""
    facts_obj = unpack_facts(facts) if facts is not None else {}
    evset = evidence or EvidenceSet("E")

    # 合并已有分析证据，保留分析模块中的稳定 ID。
    for analysis in (news_analysis, announcement_analysis):
        if isinstance(analysis, dict) and analysis.get("evidence"):
            evset.merge(analysis.get("evidence") or [])

    profile_out = _profile_output(profile)
    profile_ev = None
    if isinstance(profile, dict) and profile:
        profile_ev = evset.add(
            kind="profile",
            source=profile.get("source") or "",
            title="公司概况：" + (clean_text(profile.get("name")) or
                                 _label_from_facts(facts_obj, target_label)),
            published_at=profile.get("published_at") or None,
            url=profile.get("url") or "",
            excerpt=profile.get("business") or profile.get("description") or "",
            text=json.dumps(profile, ensure_ascii=False, indent=1, default=str),
            meta={"industry": profile.get("industry") or ""},
        )

    label = _label_from_facts(facts_obj, target_label)
    digest = _facts_digest(facts_obj)
    facts_ev = evset.add(
        kind="facts",
        source=(facts_obj.get("stamp") or {}).get("source") or "",
        title=f"{label} · facts 快照",
        published_at=((facts_obj.get("stamp") or {}).get("asof")
                      or (facts_obj.get("meta") or {}).get("ts") or None),
        excerpt="规则、指标与行情事实快照",
        text=json.dumps(digest, ensure_ascii=False, indent=1, default=str),
        meta={
            "typ": (facts_obj.get("meta") or {}).get("typ") or "",
            "code": (facts_obj.get("meta") or {}).get("code") or "",
        },
    )

    meta = facts_obj.get("meta") if isinstance(facts_obj.get("meta"), dict) else {}
    stamp = facts_obj.get("stamp") if isinstance(facts_obj.get("stamp"), dict) else {}
    target = facts_obj.get("target") if isinstance(facts_obj.get("target"), dict) else {}
    quote = target.get("quote") if isinstance(target.get("quote"), dict) else None
    indicators = target.get("indicators") if isinstance(target.get("indicators"), dict) else None
    if quote is None and isinstance(facts_obj.get("quote"), dict):
        quote = facts_obj.get("quote")
    if indicators is None and isinstance(facts_obj.get("indicators"), dict):
        indicators = facts_obj.get("indicators")
    quote = copy.deepcopy(quote) if quote else None
    indicators = copy.deepcopy(indicators) if indicators else None
    rules = {
        "judge": copy.deepcopy(facts_obj.get("judge")),
        "regime": copy.deepcopy(facts_obj.get("regime")),
        "factors": copy.deepcopy(facts_obj.get("factors")),
        "conclusion": copy.deepcopy(facts_obj.get("conclusion")),
    }
    fundamentals: dict[str, Any] = {
        "identity": {
            "label": label,
            "typ": meta.get("typ"),
            "code": meta.get("code"),
            "name": meta.get("name"),
            "asof": stamp.get("asof") or meta.get("ts"),
            "basis": stamp.get("basis"),
            "source": stamp.get("source"),
        },
        "quote": quote,
        "indicators": indicators,
        "rules": rules,
        "profile": profile_out,
        "financials": copy.deepcopy(
            (announcement_analysis or {}).get("financials")
            if isinstance(announcement_analysis, dict) else []
        ) or [],
        "missing_metrics": copy.deepcopy(
            (announcement_analysis or {}).get("missing_metrics")
            if isinstance(announcement_analysis, dict) else []
        ) or [],
        "data_quality": copy.deepcopy(
            facts_obj.get("data_quality")
            or (facts_obj.get("conclusion") or {}).get("data_quality")
        ),
        "errors": copy.deepcopy(facts_obj.get("errors") or []),
        "news_digest": _news_digest(news_analysis),
        "announcements_digest": _announcement_digest(announcement_analysis),
        "evidence_ids": {
            "profile": profile_ev.id if profile_ev else None,
            "facts": facts_ev.id,
        },
    }
    data_gaps = _fact_coverage_gaps(facts_obj, fundamentals, news_analysis,
                                    announcement_analysis)
    fundamentals["data_gaps"] = data_gaps

    report_provider = safe_provider_claims(
        provider,
        prompts.SYSTEM_GUARDRAILS,
        prompts.report_user(fundamentals, evset.all()),
        evset,
        max_claims=6,
    )

    service_modules = {
        "news": _provider_status_info(
            news_analysis.get("provider") if isinstance(news_analysis, dict) else None
        ),
        "announcement": _provider_status_info(
            announcement_analysis.get("provider")
            if isinstance(announcement_analysis, dict) else None
        ),
        "report": _provider_status_info(report_provider),
    }
    statuses = [m.get("status") for m in service_modules.values()]
    if any(s in ("failed", "fallback") for s in statuses):
        overall = "degraded"
    elif any(s == "used" for s in statuses):
        overall = "used"
    else:
        overall = "off"
    service = {
        "overall": overall,
        "modules": service_modules,
        "note": "外部 AI 为可选模块；未启用或失败时使用离线证据整理。",
    }

    claims = _all_claims(news_analysis, announcement_analysis, report_provider)
    uncertainties = _merge_unique_strings(
        (news_analysis or {}).get("uncertainties") if isinstance(news_analysis, dict) else [],
        (announcement_analysis or {}).get("uncertainties")
        if isinstance(announcement_analysis, dict) else [],
        report_provider.get("uncertainties") or [],
        [service.get("note") or ""],
    )
    assistant = {
        "target": label,
        "generated_at": now or time.strftime("%Y-%m-%d %H:%M"),
        "facts_snapshot": copy.deepcopy(digest),
        "fundamentals": fundamentals,
        "news_analysis": copy.deepcopy(news_analysis) if isinstance(news_analysis, dict) else {},
        "announcement_analysis": copy.deepcopy(announcement_analysis)
        if isinstance(announcement_analysis, dict) else {},
        "claims": claims,
        "provider": report_provider,
        "service": service,
        "evidence": evset.to_list(),
        "uncertainties": uncertainties,
        "data_gaps": data_gaps,
        "method": {
            "type": "offline-evidence-first",
            "ai_provider": provider_meta(provider),
            "note": "AI 输出必须通过证据 ID 与逐字引文校验；失败自动降级。",
        },
    }
    assistant["markdown"] = render_markdown(assistant)
    return assistant
