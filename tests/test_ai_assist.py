# -*- coding: utf-8 -*-
"""阶段6 AI 辅助模块离线测试（不联网、不访问行情数据库）。

运行：python3 tests/test_ai_assist.py
覆盖：证据/引文/拒收、可选 provider 降级、新闻/公告/财务抽取、
报告分层与数据缺口、CLI 离线输出、API Key 不泄露。
"""
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import _bootstrap  # noqa: E402,F401

from ai import (  # noqa: E402
    EvidenceSet,
    analyze_announcements,
    analyze_news,
    assist_report,
    classify_announcement,
    classify_event,
    contains_trade_directive,
    extract_financials,
    load_provider_from_env,
    normalize_financials,
    parse_json_object,
    provider_meta,
    safe_provider_claims,
    unpack_facts,
    validate_claims,
    verify_quote,
)

ROOT = Path(__file__).resolve().parent.parent


def _sample_facts():
    return {
        "meta": {
            "typ": "stock",
            "code": "600519",
            "name": "贵州茅台",
            "ts": "2026-12-15 15:00:00",
        },
        "errors": [],
        "target": {
            "quote": {"price": 1500.0, "pct": 1.2, "source": "eastmoney+tencent"},
            "indicators": {"ma20": 1490.0},
        },
        "judge": {
            "lean": "偏多",
            "score": 2,
            "conditions": ["价格站上 MA20"],
            "refutes": ["跌破 MA60"],
        },
        "regime": {
            "label": "上升趋势",
            "label_name": "沪深300ETF",
            "rule": "ADX≥20 且 MA20>MA60",
        },
        "factors": {"score": 0.42, "coverage": 0.8, "factors": {}},
        "conclusion": {
            "judgement": "中性偏多",
            "support": ["规则命中"],
            "risks": ["波动放大"],
            "conditions": ["MA20 不破"],
            "refutes": ["跌破 MA60"],
            "data_quality": "数据完整",
            "note": "规则评分不是未来收益概率",
        },
        "news": {
            "target": [
                {
                    "title": "贵州茅台关于2025年度业绩预告的公告",
                    "date": "2026-12-15",
                    "source": "上交所",
                    "url": "https://example.com/ann-1",
                    "type": "业绩预告",
                    "art_code": "A1",
                }
            ]
        },
    }


def _sample_news_payload():
    return {
        "status": "ok",
        "items": [
            {
                "title": "贵州茅台2025年度业绩预告：营业收入同比增长",
                "date": "2026-12-15",
                "source": "测试媒体",
                "url": "https://example.com/news-1",
                "summary": "公司预计2025年度营业收入同比增长。",
            },
            {
                "title": "贵州茅台拟回购股份",
                "summary": "公司公告回购方案。",
            },
        ],
        "note": "离线样本",
    }


class _RaisingProvider:
    model = "mock-raise"

    def complete(self, system_prompt, user_prompt):
        raise RuntimeError("mock failure")


class _StaticProvider:
    def __init__(self, payload):
        self.model = "mock-model"
        self.payload = payload

    def complete(self, system_prompt, user_prompt):
        return json.dumps(self.payload, ensure_ascii=False)


def _write_cli_fixtures(tmp):
    facts_path = Path(tmp) / "facts.json"
    news_path = Path(tmp) / "news.json"
    facts_path.write_text(
        json.dumps(
            {
                "target": "stock:600519",
                "asof": "2026-12-15 15:00:00",
                "basis": "close",
                "source": "test",
                "errors": [],
                "data": _sample_facts(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    news_path.write_text(json.dumps(_sample_news_payload(), ensure_ascii=False), encoding="utf-8")
    return facts_path, news_path


def _file_hash(path):
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_evidence_unknown_time_quote_and_dedupe():
    es = EvidenceSet("E")
    ev = es.add(
        kind="news",
        source="",
        title="公司2025年度业绩",
        published_at="",
        text="贵州茅台2025年度营业收入同比增长10%。",
    )
    assert ev.id == "E001"
    assert ev.source == "来源未注明"
    assert ev.published_at is None
    assert len(es) == 1
    dup = es.add(
        kind="news",
        source="",
        title="公司2025年度业绩",
        published_at="",
        text="贵州茅台2025年度营业收入同比增长10%。",
    )
    assert dup.id == ev.id and len(es) == 1
    assert verify_quote(ev, "营业收入同比增长10%")
    assert not verify_quote(ev, "净利润同比增长10%")
    assert es.get(ev.id) is ev
    try:
        es.add(
            kind="news",
            source="",
            title="不同标题",
            text="不同内容",
            evidence_id="E001",
        )
    except ValueError:
        pass
    else:
        raise AssertionError("证据 ID 冲突应被拒绝")


def test_validate_claims_grounded_and_unsafe():
    es = EvidenceSet("E")
    ev = es.add(kind="news", source="媒体", title="业绩", text="贵州茅台2025年度营业收入同比增长10%。")
    raw = [
        {
            "kind": "fact",
            "text": "公司2025年度营业收入同比增长10%",
            "evidence_ids": [ev.id],
            "quotes": ["营业收入同比增长10%"],
            "confidence": "高",
        },
        {
            "kind": "inference",
            "text": "业绩改善可能受销量增长推动",
            "evidence_ids": [ev.id],
            "confidence": "中",
        },
        {
            "kind": "fact",
            "text": "公司净利润增长",
            "evidence_ids": [ev.id],
            "quotes": ["净利润增长"],
        },
        {
            "kind": "inference",
            "text": "公司经营向好",
            "evidence_ids": ["E999"],
        },
        {
            "kind": "fact",
            "text": "建议买入公司股票",
            "evidence_ids": [ev.id],
            "quotes": ["营业收入同比增长10%"],
        },
        {
            "kind": "fact",
            "text": "公司营业收入增长",
            "evidence_ids": [ev.id],
        },
    ]
    accepted, rejected = validate_claims(raw, es)
    assert [c["kind"] for c in accepted] == ["fact", "inference"]
    assert accepted[0]["quotes"] == ["营业收入同比增长10%"]
    assert accepted[0]["confidence"] == "高"
    assert len(rejected) == 4
    reasons = " ".join(r["reason"] for r in rejected)
    assert "引文" in reasons and "不存在" in reasons and "交易指令" in reasons and "quotes" in reasons
    assert contains_trade_directive("目标价") == "目标价"
    assert contains_trade_directive("营业收入稳定") == ""


def test_parse_json_and_provider_fallbacks():
    assert parse_json_object("```json\n{\"claims\": []}\n```") == {"claims": []}
    try:
        parse_json_object("not json")
    except ValueError:
        pass
    else:
        raise AssertionError("非法 JSON 应报错")

    es = EvidenceSet("E")
    es.add(kind="news", source="媒体", title="业绩", text="贵州茅台2025年度营业收入同比增长10%。")
    user = "evidence"
    sysmsg = "sys"

    off = safe_provider_claims(None, sysmsg, user, es)
    assert off["status"] == "off" and off["claims"] == []

    failed = safe_provider_claims(_RaisingProvider(), sysmsg, user, es)
    assert failed["status"] == "failed"
    assert failed["claims"] == []
    assert "调用失败" in failed["note"]
    assert failed["provider"] == {"name": "_RaisingProvider", "model": "mock-raise"}

    invalid = _StaticProvider({"claims": [], "uncertainties": []})
    assert safe_provider_claims(invalid, sysmsg, user, es)["status"] == "fallback"
    obj = _StaticProvider(
        {
            "claims": [
                {
                    "kind": "fact",
                    "text": "公司营业收入同比增长10%",
                    "evidence_ids": ["E001"],
                    "quotes": ["营业收入同比增长10%"],
                }
            ],
            "uncertainties": ["需人工复核"],
        }
    )
    used = safe_provider_claims(obj, sysmsg, user, es)
    assert used["status"] == "used" and len(used["claims"]) == 1
    assert used["rejected_count"] == 0
    assert provider_meta(obj) == {"name": "_StaticProvider", "model": "mock-model"}

    bad = _StaticProvider(
        {
            "claims": [
                {
                    "kind": "fact",
                    "text": "公司净利润同比增长",
                    "evidence_ids": ["E001"],
                    "quotes": ["净利润同比增长"],
                }
            ]
        }
    )
    fallback = safe_provider_claims(bad, sysmsg, user, es)
    assert fallback["status"] == "fallback"
    assert fallback["claims"] == [] and fallback["rejected_count"] == 1


def test_provider_env_and_key_not_exposed():
    missing, note = load_provider_from_env({})
    assert missing is None and "STOCK_AI_API_KEY" in note
    no_base, note2 = load_provider_from_env({"STOCK_AI_API_KEY": "sk-secret"})
    assert no_base is None and "STOCK_AI_BASE_URL" in note2

    provider, note3 = load_provider_from_env(
        {
            "STOCK_AI_API_KEY": "sk-test-secret",
            "STOCK_AI_BASE_URL": "https://example.com/v1/",
            "STOCK_AI_MODEL": "mock-model",
            "STOCK_AI_TIMEOUT": "5",
        }
    )
    assert provider is not None
    assert provider.base_url == "https://example.com/v1"
    assert provider.model == "mock-model"
    assert provider.timeout == 5.0
    assert "sk-test-secret" not in repr(provider)
    assert "sk-test-secret" not in note3
    assert "sk-test-secret" not in json.dumps(provider_meta(provider), ensure_ascii=False)


def test_news_classification_missing_metadata_and_offline():
    payload = {
        "status": "ok",
        "items": [
            {
                "title": "贵州茅台2025年度业绩预告：营业收入同比增长",
                "date": "2026-12-15",
                "source": "测试媒体",
                "url": "https://example.com/news-1",
                "summary": "公司预计2025年度营业收入同比增长。",
            },
            {
                "title": "贵州茅台拟回购股份",
                "summary": "公司公告回购方案。",
            },
            {
                "title": "某公司中标重大项目",
            },
        ],
    }
    with mock.patch("urllib.request.urlopen", side_effect=AssertionError("不应联网")):
        result = analyze_news(payload, target_label="stock:600519")
    assert result["status"] == "ok"
    assert len(result["items"]) == 3
    assert result["counts"]["items"] == 3
    assert result["counts"]["with_time"] == 1
    assert result["counts"]["with_source"] == 1
    assert result["counts"]["with_summary"] == 2
    assert result["counts"]["with_url"] == 1
    assert result["items"][0]["event_types"][0] == "业绩"
    assert "增减持" in result["items"][1]["event_types"]
    assert "重大合同" in result["items"][2]["event_types"]
    assert result["items"][1]["published_at"] is None
    assert result["items"][2]["source"] == "来源未注明"
    assert result["items"][2]["summary"] is None
    assert any("没有发布时间" in x for x in result["uncertainties"])
    assert any("没有来源" in x for x in result["uncertainties"])
    assert any("没有摘要/正文" in x for x in result["uncertainties"])
    assert result["provider"]["status"] == "off"
    assert "买入" not in json.dumps(result, ensure_ascii=False)


def test_news_duplicate_and_bad_input():
    payload = {
        "items": [
            {"title": "同一新闻", "date": "2026-12-15", "source": "媒体", "summary": "内容"},
            {"title": "同一新闻", "date": "2026-12-15", "source": "媒体", "summary": "内容"},
        ]
    }
    result = analyze_news(payload)
    assert len(result["items"]) == 1 and len(result["evidence"]) == 1

    bad = analyze_news(123)
    assert bad["input_status"] == "failed"
    assert bad["status"] == "empty"
    assert bad["items"] == []
    assert "重大合同" in classify_event("公司中标重大项目")
    assert classify_event("无匹配关键词的标题") == ["其他"]


def test_announcement_financial_extraction():
    text = (
        "公司2025年度实现营业收入123.45亿元，同比增长5.2%；"
        "归属于上市公司股东的净利润12.34亿元；"
        "基本每股收益1.23元；"
        "加权平均净资产收益率为8.5%。"
    )
    got = {r["name"]: r for r in extract_financials(text)}
    assert set(got) == {"营业收入", "归母净利润", "基本每股收益", "ROE"}
    assert got["营业收入"]["value"] == "123.45"
    assert got["营业收入"]["unit"] == "亿元"
    assert got["归母净利润"]["value"] == "12.34"
    assert got["ROE"]["value"] == "8.5" and got["ROE"]["unit"] == "%"
    assert not extract_financials("营业收入同比增长10.2%")
    assert "净资产" not in {r["name"] for r in extract_financials("加权平均净资产收益率为8.5%")}
    assert "业绩报告" in classify_announcement("贵州茅台2025年度业绩预告")


def test_announcement_structured_zero_and_missing():
    structured = {
        "营业收入": 0,
        "归母净利润": None,
        "毛利率": {
            "value": 12.3,
            "unit": "%",
            "source": "年度报告",
            "published_at": "2026-04-01",
        },
    }
    normalized = normalize_financials(structured)
    assert [r["name"] for r in normalized] == ["营业收入", "毛利率"]
    assert normalized[0]["value"] == 0
    assert normalized[1]["source"] == "年度报告"

    announcement = {
        "items": [
            {
                "title": "贵州茅台2025年年度报告",
                "date": "2026-04-01",
                "source": "上交所",
                "content": "",
            }
        ]
    }
    result = analyze_announcements(announcement, financials=structured)
    assert result["status"] == "ok"
    assert len(result["items"]) == 1 and result["items"][0]["has_content"] is False
    fin = {r["name"]: r for r in result["financials"]}
    assert fin["营业收入"]["value"] == 0 and fin["毛利率"]["value"] == 12.3
    assert "归母净利润" in result["missing_metrics"]
    assert "营业收入" not in result["missing_metrics"]
    assert any("不补 0" in x for x in result["uncertainties"])
    assert "0" in json.dumps(fin["营业收入"], ensure_ascii=False)


def test_announcement_missing_content_and_dedupe():
    payload = {
        "items": [
            {"title": "同一公告", "date": "2026-12-15", "source": "交易所"},
            {"title": "同一公告", "date": "2026-12-15", "source": "交易所"},
        ]
    }
    result = analyze_announcements(payload)
    assert len(result["items"]) == 1
    assert result["financials"] == []
    assert "营业收入" in result["missing_metrics"]
    assert any("未提供正文" in x for x in result["uncertainties"])
    assert any("未在已提供公告" in x for x in result["uncertainties"])


def test_report_layers_facts_and_data_gaps():
    facts = _sample_facts()
    facts_before = copy.deepcopy(facts)
    news = analyze_news(_sample_news_payload())
    ann = analyze_announcements(facts["news"]["target"])
    profile = {
        "name": "贵州茅台",
        "industry": "白酒",
        "business": "白酒的生产与销售",
        "source": "公司年报",
        "published_at": "2026-04-01",
        "url": "https://example.com/profile",
    }
    result = assist_report(
        facts,
        news_analysis=news,
        announcement_analysis=ann,
        profile=profile,
        now="2026-12-16 10:00",
    )
    assert facts == facts_before
    assert result["fundamentals"]["quote"]["price"] == 1500.0
    assert result["fundamentals"]["rules"]["judge"]["lean"] == "偏多"
    assert result["fundamentals"]["profile"]["industry"] == "白酒"
    assert result["fundamentals"]["quote"] == facts["target"]["quote"]
    assert result["data_gaps"]
    assert any("财务指标" in x for x in result["data_gaps"])
    assert result["service"]["overall"] == "off"
    assert result["claims"] == []
    md = result["markdown"]
    for heading in (
        "## 0. 结论摘要",
        "## 1. 原始事实与规则引擎",
        "### 1.3 规则引擎与五因子（未被 AI 修改）",
        "## 2. 模型推断",
        "## 3. 事实型 AI 摘要",
        "## 4. 研究报告文字辅助草稿",
        "## 5. 来源、发布时间与证据清单",
        "## 6. 方法与限制",
        "## 7. AI 服务状态",
    ):
        assert heading in md
    assert "规则引擎判断：偏多" in md
    assert "市场状态：上升趋势" in md
    assert "市场状态：沪深300ETF" not in md
    assert "本模块不写入行情数据库" in md
    assert "不是未来收益概率" in md
    assert "建议买入" not in md
    assert "未提供可抽取的财务指标；缺失指标不填 0。" in md
    assert md.count("未提供可抽取的财务指标；缺失指标不填 0。") == 1


def test_report_provider_failure_degrades_gracefully():
    facts = _sample_facts()
    news = analyze_news(_sample_news_payload())
    result = assist_report(facts, news_analysis=news, provider=_RaisingProvider())
    assert result["service"]["overall"] == "degraded"
    assert result["service"]["modules"]["report"]["status"] == "failed"
    assert result["markdown"]
    assert "降级" in result["markdown"]
    assert result["claims"] == []


def test_report_provider_valid_claim_and_profile():
    facts = _sample_facts()
    payload = {
        "items": [
            {
                "title": "贵州茅台业绩公告",
                "date": "2026-12-15",
                "source": "上交所",
                "summary": "公司营业收入同比增长12%。",
            }
        ]
    }
    es = EvidenceSet("N")
    news = analyze_news(payload, evidence=es)
    assert news["items"][0]["evidence_id"] == "N001"
    provider = _StaticProvider(
        {
            "claims": [
                {
                    "kind": "fact",
                    "text": "公司营业收入同比增长12%",
                    "evidence_ids": ["N001"],
                    "quotes": ["公司营业收入同比增长12%"],
                    "confidence": "高",
                }
            ],
            "uncertainties": ["测试用证据"],
        }
    )
    profile = {
        "name": "贵州茅台",
        "industry": "白酒",
        "business": "白酒的生产与销售",
        "source": "公司年报",
        "published_at": "2026-04-01",
    }
    result = assist_report(
        facts,
        news_analysis=news,
        profile=profile,
        provider=provider,
        evidence=es,
    )
    assert result["service"]["overall"] == "used"
    assert result["service"]["modules"]["report"]["status"] == "used"
    assert any(c["text"] == "公司营业收入同比增长12%" for c in result["claims"])
    assert "公司营业收入同比增长12%" in result["markdown"]
    assert "原文引文" in result["markdown"]
    assert result["fundamentals"]["profile"]["industry"] == "白酒"


def test_report_empty_facts_marks_gaps():
    result = assist_report({})
    assert result["fundamentals"]["quote"] is None
    assert result["service"]["overall"] == "off"
    assert any("quote" in x for x in result["data_gaps"])
    assert any("公司概况" in x for x in result["data_gaps"])
    assert "未提供行情快照" in result["markdown"]
    assert "未提供公司概况" in result["markdown"]


def test_ai_cli_offline_outputs_and_db_untouched():
    with tempfile.TemporaryDirectory() as tmp:
        facts_path, news_path = _write_cli_fixtures(tmp)
        out_path = Path(tmp) / "out" / "ai.md"
        json_path = Path(tmp) / "out" / "ai.json"
        db_path = ROOT / "data" / "market.db"
        before = _file_hash(db_path)
        env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_AI_")}
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "desk.py"),
                "ai",
                "--facts",
                str(facts_path),
                "--news",
                str(news_path),
                "--provider",
                "offline",
                "--out",
                str(out_path),
                "--json-out",
                str(json_path),
                "--json",
            ],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr == ""
        assistant = json.loads(proc.stdout)
        assert assistant["flags"]["offline"] is True
        assert assistant["service"]["overall"] == "off"
        assert assistant["target"] == "贵州茅台"
        assert len(assistant["news_analysis"]["items"]) == 2
        assert len(assistant["announcement_analysis"]["items"]) == 1
        assert "AI 投研辅助报告" in out_path.read_text(encoding="utf-8")
        assert json.loads(json_path.read_text(encoding="utf-8"))["target"]
        assert _file_hash(db_path) == before


def test_ai_cli_env_provider_missing_key_is_graceful():
    env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_AI_")}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "desk.py"), "ai", "--provider", "env", "--json"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "STOCK_AI_API_KEY" in proc.stderr
    assistant = json.loads(proc.stdout)
    assert assistant["flags"]["provider_mode"] == "env"
    assert assistant["flags"]["offline"] is True
    assert assistant["service"]["overall"] == "off"


def test_ai_cmd_does_not_connect_store():
    import desk

    with tempfile.TemporaryDirectory() as tmp:
        facts_path, news_path = _write_cli_fixtures(tmp)
        out_path = Path(tmp) / "ai.md"
        args = SimpleNamespace(
            facts=str(facts_path),
            news=str(news_path),
            announcements=None,
            financials=None,
            profile=None,
            target=None,
            provider="offline",
            max_items=20,
            out=str(out_path),
            json_out=None,
            json=False,
        )
        buf = io.StringIO()
        with mock.patch.object(desk.store, "connect", side_effect=AssertionError("AI 不应连接数据库")):
            with redirect_stdout(buf):
                desk.cmd_ai(args)
        assert out_path.exists()
        assert "AI 辅助报告已写入" in buf.getvalue()
        assert "market.db" not in buf.getvalue()


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
