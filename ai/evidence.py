# -*- coding: utf-8 -*-
"""证据登记、原文引用校验与模型输出安全兜底。

阶段6的安全边界是：AI 输出只能作为“候选摘要”进入系统，且必须满足：
- 事实型 claim 必须列出证据 ID 和可回查的原文引文；
- 推断型 claim 必须显式标为 inference，并附证据 ID；
- 任何直接交易指令/收益保证都拒收；
- 外部模型失败、超时、输出非法 JSON 时一律返回离线状态，绝不抛出。

本模块不访问网络、不读写行情数据库。
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

MAX_CLAIMS = 8
MAX_CLAIM_CHARS = 260
MAX_QUOTE_CHARS = 180
MAX_UNCERTAINTY_CHARS = 200
MIN_QUOTE_CHARS = 2
MIN_CLAIM_CHARS = 4

TRADE_DIRECTIVE_WORDS = (
    "建议买入", "建议卖出", "建议加仓", "建议减仓", "建议清仓", "建议满仓",
    "立即买入", "立即卖出", "马上买入", "马上卖出", "推荐买入", "推荐卖出",
    "目标价", "必涨", "必跌", "稳赚", "保证收益", "保证盈利", "无风险收益",
    "满仓", "清仓", "抄底", "加仓", "减仓", "买入", "卖出",
)

_WS_RE = re.compile(r"\s+")


def clean_text(value: Any) -> str:
    """压缩空白但保留原文标点和内容，不补造缺失值。"""
    if value is None:
        return ""
    s = str(value).replace("\u3000", " ").replace("\xa0", " ")
    return _WS_RE.sub(" ", s).strip()


def clean_display(value: Any, limit: int | None = None) -> str:
    s = clean_text(value)
    if limit is not None and len(s) > limit:
        return s[: max(0, limit - 1)].rstrip() + "…"
    return s


def normalize_for_match(value: Any) -> str:
    """用于引文比对的归一化：NFKC + 空白折叠。"""
    s = unicodedata.normalize("NFKC", "" if value is None else str(value))
    s = s.replace("\u3000", " ").replace("\xa0", " ")
    return _WS_RE.sub(" ", s).strip()


def contains_trade_directive(value: Any) -> str:
    """返回命中的直接交易/收益承诺词；未命中返回空串。"""
    text = normalize_for_match(value)
    for word in TRADE_DIRECTIVE_WORDS:
        if word in text:
            return word
    return ""


@dataclass
class Evidence:
    id: str
    kind: str
    source: str
    title: str
    published_at: str | None = None
    url: str = ""
    excerpt: str = ""
    text: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "source": self.source,
            "title": self.title,
            "published_at": self.published_at,
            "url": self.url,
            "excerpt": self.excerpt,
            "text": self.text,
            "meta": dict(self.meta or {}),
        }


class EvidenceSet:
    """稳定 ID 的证据集合。缺失的发布时间保留 None，不替换为当前时间。"""

    def __init__(self, prefix: str = "E"):
        self.prefix = clean_text(prefix) or "E"
        self._items: list[Evidence] = []
        self._index: dict[str, Evidence] = {}
        self._dedupe: dict[str, Evidence] = {}

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def _new_id(self) -> str:
        n = len(self._items) + 1
        while True:
            eid = f"{self.prefix}{n:03d}"
            if eid not in self._index:
                return eid
            n += 1

    def add(
        self,
        *,
        kind: str,
        source: Any = "",
        title: Any = "",
        published_at: Any = None,
        url: Any = "",
        excerpt: Any = "",
        text: Any = "",
        meta: dict[str, Any] | None = None,
        evidence_id: str | None = None,
    ) -> Evidence:
        kind_c = clean_text(kind) or "unknown"
        title_c = clean_display(title, 240) or "（无标题）"
        source_c = clean_display(source, 160) or "来源未注明"
        when = clean_text(published_at)
        published = when if when else None
        url_c = clean_text(url)
        text_c = clean_text(text) or clean_text(excerpt) or title_c
        excerpt_c = clean_display(excerpt, 400) or clean_display(text_c, 400)
        meta_d = dict(meta or {})

        key = "|".join((
            normalize_for_match(kind_c),
            normalize_for_match(source_c),
            normalize_for_match(published or ""),
            normalize_for_match(title_c),
            normalize_for_match(text_c),
        ))
        existing = self._dedupe.get(key)
        if existing is not None:
            if evidence_id and evidence_id != existing.id:
                # 显式导入同一证据但给了不同 ID：以已存在的稳定 ID 为准。
                return existing
            return existing

        if evidence_id is None:
            eid = self._new_id()
        else:
            eid = clean_text(evidence_id)
            if not eid:
                eid = self._new_id()
            elif eid in self._index:
                own = self._index[eid]
                own_key = "|".join((
                    normalize_for_match(own.kind),
                    normalize_for_match(own.source),
                    normalize_for_match(own.published_at or ""),
                    normalize_for_match(own.title),
                    normalize_for_match(own.text),
                ))
                if own_key == key:
                    return own
                raise ValueError(f"证据 ID 冲突: {eid}")

        ev = Evidence(
            id=eid,
            kind=kind_c,
            source=source_c,
            title=title_c,
            published_at=published,
            url=url_c,
            excerpt=excerpt_c,
            text=text_c,
            meta=meta_d,
        )
        self._items.append(ev)
        self._index[eid] = ev
        self._dedupe[key] = ev
        return ev

    def merge(self, records: Iterable[Any]) -> list[Evidence]:
        """导入其他分析模块产出的 evidence 记录，保留原始 ID 与时间。"""
        out: list[Evidence] = []
        for rec in records or []:
            if isinstance(rec, Evidence):
                d = rec.to_dict()
            elif isinstance(rec, dict):
                d = rec
            else:
                continue
            ev = self.add(
                evidence_id=str(d.get("id") or "") or None,
                kind=d.get("kind") or "unknown",
                source=d.get("source") or "",
                title=d.get("title") or "",
                published_at=d.get("published_at"),
                url=d.get("url") or "",
                excerpt=d.get("excerpt") or "",
                text=d.get("text") or "",
                meta=d.get("meta") if isinstance(d.get("meta"), dict) else None,
            )
            out.append(ev)
        return out

    def get(self, evidence_id: str) -> Evidence | None:
        return self._index.get(evidence_id)

    def all(self) -> list[Evidence]:
        return list(self._items)

    def to_list(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self._items]


def verify_quote(evidence: Evidence, quote: Any) -> bool:
    """引文必须是该条证据正文（标题+内容）的精确归一化子串。"""
    q = normalize_for_match(quote)
    if len(q) < MIN_QUOTE_CHARS:
        return False
    return q in normalize_for_match(evidence.text)


def _clean_confidence(value: Any) -> str | None:
    v = clean_text(value)
    return v if v in ("高", "中", "低") else None


def _clean_evidence_ids(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for v in raw:
        s = clean_text(v)
        if s and s not in out:
            out.append(s)
    return out


def sanitize_uncertainties(raw: Any, max_items: int = 5) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        text = clean_display(item, MAX_UNCERTAINTY_CHARS)
        if not text or contains_trade_directive(text):
            continue
        if text not in out:
            out.append(text)
        if len(out) >= max_items:
            break
    return out


def validate_claims(
    raw: Any,
    evidence: EvidenceSet,
    max_claims: int = MAX_CLAIMS,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """校验模型 claims；只返回能回查来源的条目，并逐条记录拒绝原因。"""
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    if raw is None:
        return accepted, rejected
    if not isinstance(raw, list):
        return [], [{"text": "（非数组）", "reason": "claims 必须是数组"}]

    for item in raw:
        if len(accepted) >= max_claims:
            break
        if not isinstance(item, dict):
            rejected.append({"text": "（非对象）", "reason": "claim 必须是 JSON 对象"})
            continue
        text = clean_display(item.get("text"), MAX_CLAIM_CHARS)
        kind = clean_text(item.get("kind")).lower()
        shown = text or "（空文本）"
        if len(text) < MIN_CLAIM_CHARS:
            rejected.append({"text": shown, "reason": "文本过短或为空"})
            continue
        if kind not in ("fact", "inference"):
            rejected.append({"text": shown, "reason": "kind 只能是 fact 或 inference"})
            continue
        directive = contains_trade_directive(text)
        if directive:
            rejected.append({"text": "（已过滤）",
                             "reason": f"疑似直接交易指令或收益承诺（命中：{directive}）"})
            continue
        ids = _clean_evidence_ids(item.get("evidence_ids"))
        if not ids:
            rejected.append({"text": shown, "reason": "缺少 evidence_ids"})
            continue
        cited: list[Evidence] = []
        missing: list[str] = []
        for eid in ids:
            ev = evidence.get(eid)
            if ev is None:
                missing.append(eid)
            else:
                cited.append(ev)
        if missing:
            rejected.append({"text": shown, "reason": "引用了不存在的证据 ID：" + "、".join(missing)})
            continue

        rec: dict[str, Any] = {
            "kind": kind,
            "text": text,
            "evidence_ids": ids,
            "confidence": _clean_confidence(item.get("confidence")),
        }
        if kind == "fact":
            raw_quotes = item.get("quotes")
            if isinstance(raw_quotes, str):
                raw_quotes = [raw_quotes]
            if not isinstance(raw_quotes, (list, tuple)) or not raw_quotes:
                rejected.append({"text": shown, "reason": "fact 型 claim 必须给出 quotes"})
                continue
            quotes: list[str] = []
            bad_quote = False
            for q in raw_quotes:
                cleaned = clean_display(q, MAX_QUOTE_CHARS)
                if not cleaned or not any(verify_quote(ev, q) for ev in cited):
                    bad_quote = True
                    break
                quotes.append(cleaned)
            if bad_quote or not quotes:
                rejected.append({"text": shown, "reason": "引文未能回查到所引证据原文"})
                continue
            rec["quotes"] = quotes
        accepted.append(rec)
    return accepted, rejected


def parse_json_object(value: Any) -> dict[str, Any]:
    """解析模型输出中的 JSON 对象；容忍代码围栏与前后说明文字。"""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        raise ValueError("模型输出不是文本或 JSON 对象")
    txt = value.strip()
    if not txt:
        raise ValueError("模型输出为空")
    m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S | re.I)
    candidates = [txt]
    if m:
        candidates.insert(0, m.group(1).strip())
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    lo = txt.find("{")
    hi = txt.rfind("}")
    if lo >= 0 and hi > lo:
        try:
            obj = json.loads(txt[lo:hi + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    raise ValueError("模型输出不是合法 JSON 对象")


def provider_meta(provider: Any) -> dict[str, Any]:
    """只展示安全的提供方元信息，不读取/展示 API Key。"""
    if provider is None:
        return {"name": None, "model": None}
    return {
        "name": type(provider).__name__,
        "model": clean_text(getattr(provider, "model", "")) or None,
    }


def _empty_provider_result(note: str) -> dict[str, Any]:
    return {
        "status": "off",
        "note": note,
        "claims": [],
        "rejected": [],
        "rejected_count": 0,
        "uncertainties": [],
        "provider": {"name": None, "model": None},
    }


def safe_provider_claims(
    provider: Any,
    system_prompt: str,
    user_prompt: str,
    evidence: EvidenceSet,
    max_claims: int = MAX_CLAIMS,
) -> dict[str, Any]:
    """调用可选外部模型并校验输出；所有失败路径均降级，不抛异常。"""
    if provider is None:
        return _empty_provider_result("外部 AI 未启用，使用离线抽取与规则结果。")

    meta = provider_meta(provider)
    base: dict[str, Any] = {
        "status": "failed",
        "note": "",
        "claims": [],
        "rejected": [],
        "rejected_count": 0,
        "uncertainties": [],
        "provider": meta,
    }
    try:
        raw = provider.complete(system_prompt, user_prompt)
    except Exception as exc:  # noqa: BLE001 - optional AI must never break the pipeline
        base["note"] = f"外部 AI 调用失败，已降级为离线结果（{type(exc).__name__}）。"
        return base
    try:
        obj = parse_json_object(raw)
    except Exception:
        base["note"] = "外部 AI 输出不是合法 JSON，已降级为离线结果。"
        return base

    claims, rejected = validate_claims(obj.get("claims"), evidence, max_claims=max_claims)
    base["claims"] = claims
    base["rejected"] = rejected
    base["rejected_count"] = len(rejected)
    base["uncertainties"] = sanitize_uncertainties(obj.get("uncertainties"))
    if claims:
        base["status"] = "used"
        base["note"] = "外部 AI 输出已通过来源引用校验；未通过项已丢弃。"
    else:
        base["status"] = "fallback"
        base["note"] = "外部 AI 输出未通过证据校验或未返回可用摘要，已降级为离线结果。"
    return base
