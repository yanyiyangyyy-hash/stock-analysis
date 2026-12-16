#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""编排层：按 target×depth 装配 facts，供 render 与 judge 使用。
facts 结构约定（数字只从这里来）：
  meta{ts, target, name, code, typ, depth, horizon}
  market{temperature, label, indices[], zt_pools{}}
  target{kline[], quote{}, indicators{}, fflow[], premium, board[]}
  theme{rows[]}            # 主题板块 RS（按 theme_board_map 聚合）
  news{target[], market[]}
  compare{rows[]}          # 同类对比
  history{...}             # 历史相似形态统计（deep）
  portfolio{}              # 持仓透视（portfolio target 用）
  judge{lean, conditions[], refutes[]}
"""
import datetime
import concurrent.futures as _cf
import json
import time
from pathlib import Path

from . import data, events, factors, quality, regime, sources, store
from .analysis import (board_rs, history_stats, market_temperature, temperature_label,
                       temperature_score)
from .indicators import summarize

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads(Path(store.cfg_path()).read_text(encoding="utf-8"))

MARKET_IDX = [("sh000001", "上证指数"), ("sz399001", "深证成指"),
              ("sz399006", "创业板指"), ("sh000688", "科创50"),
              ("sh000300", "沪深300")]


# ---------- target 解析 ----------

def resolve_target(spec):
    """'etf:159801'/'stock:600584'/'idx:sh000001'/'market'/'portfolio'/'compare:etf:159801'
    /'sector:网络安全'/'theme:量子科技'"""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("目标不能为空；示例：etf:510300 / stock:600584 / market / sector:网络安全")
    parts = spec.split(":")
    kind = parts[0].strip().lower()
    if kind in ("market", "portfolio"):
        if len(parts) != 1:
            raise ValueError(f"目标 {spec!r} 不接受附加参数")
    if kind == "market":
        return {"typ": "market", "code": "", "name": "大盘"}
    if kind == "portfolio":
        return {"typ": "portfolio", "code": "", "name": "持仓组合"}
    if kind == "compare":
        if len(parts) != 3 or not parts[1].strip() or not parts[2].strip():
            raise ValueError(f"compare 目标格式应为 compare:<种类>:<代码>，收到 {spec!r}")
        typ = parts[1].strip().lower()
        code = parts[2].strip()
        if typ not in ("etf", "stock", "idx"):
            raise ValueError(f"compare 仅支持 etf / stock / idx，收到 {typ!r}")
        name = _find_name(typ, code) or code
        return {"typ": "compare", "sub": typ, "code": code, "name": f"{name}同类对比"}
    if kind in ("sector", "theme"):
        name = parts[1].strip() if len(parts) > 1 else ""
        if not name or len(parts) != 2:
            raise ValueError(f"{kind} 目标需要名称，例如 {kind}:网络安全")
        return {"typ": kind, "code": name,
                "name": f"{'主题' if kind == 'theme' else '板块'}·{name}"}
    if len(parts) != 2 or not parts[1].strip():
        raise ValueError(f"目标格式应为 <种类>:<代码>，收到 {spec!r}")
    typ, code = kind, parts[1].strip()
    if typ not in ("etf", "stock", "idx"):
        raise ValueError(f"未知目标类型 {typ!r}；支持 etf / stock / idx / market / portfolio / "
                         "sector / theme / compare")
    name = _find_name(typ, code) or code
    return {"typ": typ, "code": code, "name": name}


def _find_name(typ, code):
    if typ == "idx":
        return {"sh000001": "上证指数", "sz399001": "深证成指",
                "sz399006": "创业板指", "sh000688": "科创50"}.get(code, "")
    if typ == "etf":
        for it in CFG["watchlist"]["etf"]:
            if it["code"] == code:
                return it["name"]
    if typ == "stock":
        for it in CFG["watchlist"]["stock"]:
            if it["code"] == code:
                return it["name"]
    return ""


def _session_elapsed(now=None):
    """今日 A 股已交易分钟数（兼容旧引用，逻辑在 quality.session_elapsed）。"""
    return quality.session_elapsed(now)


# ---------- 数据装配 ----------

def collect(target, depth="standard", horizon=None, news_fetch=None):
    """装配全部 facts。quick=只用缓存/DB；standard=+实时盘口/资金/公告；deep=+涨跌停池/相似样本。"""
    horizon = horizon or CFG["horizon_default"]
    facts = {"meta": dict(target, depth=depth, horizon=horizon,
                          ts=time.strftime("%Y-%m-%d %H:%M:%S")),
             "errors": []}
    conn = store.connect()
    live = depth != "quick"

    # 1) 大盘（涨跌停池与外围指数并行）
    zt = None
    idx_map = {}
    if depth == "deep":
        with _cf.ThreadPoolExecutor(max_workers=2) as ex:
            f_zt = ex.submit(sources.fetch_zt_pools)
            f_idx = ex.submit(sources.fetch_tencent_indices)
            zt = f_zt.result()
            try:
                idx_map = f_idx.result()
            except Exception as e:  # noqa: BLE001
                facts["errors"].append(f"外围/指数: {e}")
    elif live:
        try:
            idx_map = sources.fetch_tencent_indices()
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"外围/指数: {e}")
    temp = market_temperature(conn, zt)
    facts["market"] = {"temperature": temp,
                       "label": temperature_label(temp["score"]) if temp else None,
                       "indices": idx_map, "zt_pools": zt}
    if target["typ"] == "market":
        rows = _market_idx_rows(conn, live, depth)
        facts["market"]["idx_rows"] = rows
        facts["market"]["zt_stats"] = _zt_stats(zt)
        for r in rows:
            km = r.get("kline_meta") or {}
            if km.get("status") in ("failed", "empty", "format_error"):
                facts["errors"].append(
                    f"指数K线 {r['code']} 降级：{km.get('note') or km.get('status')}")
        # 快照成交额是盘中值 → 按已交易时段折算为全天口径，并据此重算情绪分
        if live and len(rows) >= 2:
            live_amt = sum((rows[i]["quote"].get("amount") or 0) for i in (0, 1))
            r = quality.relabel_market_temp(temp, live_amt, quality.session_elapsed())
            if r:
                facts["market"]["label"] = r["label"]
                facts["market"]["amount_live"] = r["amount_live"]
                facts["market"]["amount_est"] = r["amount_est"]

    # 2) 目标行情与技术
    if target["typ"] in ("etf", "stock", "idx"):
        code, typ = target["code"], target["typ"]
        def _do_quote():
            wconn = store.connect()
            try:
                return data.update_quote(wconn, typ, code)
            finally:
                wconn.close()
        def _do_kline():
            wconn = store.connect()
            try:
                return data.fetch_kline(wconn, typ, code,
                                        120 if depth == "deep" else 60)
            finally:
                wconn.close()
        with _cf.ThreadPoolExecutor(max_workers=3) as ex:
            f_kl = ex.submit(_do_kline)
            f_q = ex.submit(_do_quote) if live else None
            f_ff = ex.submit(sources.fetch_fflow, typ, code, 10) if live else None
            kline = f_kl.result()
            q = {}
            if f_q:
                try:
                    q = f_q.result()
                except Exception as e:  # noqa: BLE001
                    facts["errors"].append(f"目标盘口降级: {e}")
            fflow = []
            if f_ff:
                try:
                    fflow = f_ff.result()[0]
                except Exception as e:  # noqa: BLE001
                    facts["errors"].append(f"目标资金流降级: {e}")
        if q.get("name") and facts["meta"].get("name") in (code, ""):
            facts["meta"]["name"] = q["name"]
            facts["meta"]["title"] = f"{q['name']}（{code}）"
        kmeta = data.kline_meta(typ, code)
        if kmeta.get("status") in ("failed", "empty", "format_error"):
            facts["errors"].append(
                f"目标K线 {typ}:{code} 降级：{kmeta.get('note') or kmeta.get('status')}")
        facts["target"] = {
            "kline": kline,
            "kline_meta": kmeta,
            "quote": q,
            "indicators": summarize(kline),
            "fflow": fflow,
            "premium": q.get("premium") if typ == "etf" else None,
        }
    elif target["typ"] in ("sector", "theme"):
        facts["sector"] = _sector_view(conn, target, live, depth, facts)
    else:
        facts["target"] = {}

    # 2.5) 第三阶段：五维因子 + 市场状态（基于同一 K 线，可解释规则）
    fk, ff_for_factor, flabel = [], [], ""
    if target["typ"] == "market":
        sh_row = next((r for r in (facts["market"].get("idx_rows") or [])
                       if r["code"] == "sh000001"), None)
        if sh_row:
            fk, ff_for_factor, flabel = (sh_row.get("kline") or [],
                                         sh_row.get("fflow") or [], "上证指数")
    elif target["typ"] in ("etf", "stock", "idx"):
        t_ = facts.get("target") or {}
        fk, ff_for_factor = t_.get("kline") or [], t_.get("fflow") or []
        flabel = facts["meta"].get("name") or target["code"]
    elif target["typ"] in ("sector", "theme"):
        s_ = facts.get("sector") or {}
        fk, ff_for_factor = s_.get("kline") or [], s_.get("fflow") or []
        flabel = s_.get("name") or target["name"]
    if fk:
        try:
            facts["factors"] = factors.compute(fk, ff_for_factor, label=flabel)
        except Exception as e:  # noqa: BLE001
            facts["factors"] = None
            facts["errors"].append(f"五维因子计算失败: {e}")
        try:
            facts["regime"] = regime.detect(fk, label=flabel)
        except Exception as e:  # noqa: BLE001
            facts["regime"] = None
            facts["errors"].append(f"市场状态识别失败: {e}")
    else:
        facts["factors"] = None
        facts["regime"] = None

    # 3) 主题板块 RS
    facts["theme"] = {"rows": _theme_rs(conn, live)}
    if live:
        td = data._last_trading_day()
        n_fresh = conn.execute(
            "SELECT COUNT(DISTINCT symbol) FROM kline "
            "WHERE symbol LIKE 'board:%' AND date>=?", (td,)).fetchone()[0]
        n_board = len({b for bs in CFG["theme_board_map"].values() for b in bs})
        if n_fresh < n_board:
            facts["errors"].append(
                f"板块K线：东财源不可用，{n_fresh}/{n_board} 板块使用旧数据")

    # 3.5) 口径校验（W4）：单位量级检查 + 事件匹配（W3）
    quality.stamp(facts)
    for label, rows in (("目标K线", (facts.get("target") or {}).get("kline") or []),
                        ("板块K线", (facts.get("sector") or {}).get("kline") or [])):
        facts["errors"].extend(quality.check_kline_units(rows, label))
    if target["typ"] != "market":
        facts["events"] = events.match_events(conn, target.get("name", ""),
                                              code=target.get("code"))
        themes = ",".join(sorted({t for ev in facts["events"]
                                  for t in (ev.get("themes") or "").split(",") if t}))
        facts["event_reactions"] = (events.theme_reactions(conn, themes)
                                    if themes else [])
    else:
        facts["events"] = []
        facts["event_reactions"] = []

    # 4) 资讯
    ann = []
    if target["typ"] in ("etf", "stock") and live:
        try:
            ann = sources.fetch_ann(target["code"], 6)
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"公告: {e}")
    facts["news"] = {"target": ann, "market": []}
    if news_fetch:
        try:
            facts["news"].update(news_fetch(target) or {})
        except Exception as e:  # noqa: BLE001
            facts["news"].update({"status": "failed", "note": f"新闻客户端异常: {e}"})

    # 5) 同类对比
    facts["compare"] = {"rows": _compare_rows(conn, target, live)}

    # 6) 历史统计（deep）
    facts["history"] = None
    if target["typ"] in ("etf", "stock") and depth == "deep":
        facts["history"] = history_stats(conn, f"{target['typ']}:{target['code']}",
                                         win=10, topn=5, horizon=horizon)
    elif target["typ"] == "market" and depth == "deep":
        facts["history"] = history_stats(conn, "idx:sh000001",
                                         win=10, topn=5, horizon=horizon)
    elif target["typ"] in ("sector", "theme") and depth == "deep" and facts.get("sector"):
        facts["history"] = history_stats(conn, f"board:{facts['sector']['code']}",
                                         win=10, topn=5, horizon=horizon)

    # 7) 持仓透视
    facts["portfolio"] = _portfolio_view(live) if target["typ"] == "portfolio" else None

    # 8) 条件化判断（规则引擎）
    if target["typ"] == "market":
        facts["judge"] = judge_market(facts)
    elif target["typ"] in ("sector", "theme"):
        facts["judge"] = judge_sector(facts)
    else:
        facts["judge"] = judge(facts)

    # 9) 数据质量汇总：本次运行内的低质量/降级/来源切换都显式进入 facts 与 errors
    try:
        from data import repository as _repository
        dq = _repository.quality_summary(conn, facts["meta"]["ts"])
        facts["data_quality"] = dq
        for w in dq.get("warnings") or []:
            if w not in facts["errors"]:
                facts["errors"].append(w)
        groups = {}
        for f in dq.get("fetches") or []:
            groups.setdefault((f["scope"], f["target"]), []).append(f)
        for (scope, target), fs in groups.items():
            fallback = [f for f in fs if f["status"] == "ok_fallback"]
            bad = [f for f in fs if f["status"] in ("failed", "empty", "format", "format_error")]
            if fallback:
                b = "、".join(f"{f['provider']}:{f['status']}" for f in bad) or "主源"
                msg = f"数据源降级: {scope} {target} {b} → {fallback[-1]['provider']} ({fallback[-1]['status']})"
            else:
                b = "、".join(f"{f['provider']}:{f['status']}" for f in bad)
                msg = f"数据获取失败: {scope} {target} {b or '无可用源'}"
            if msg not in facts["errors"]:
                facts["errors"].append(msg)
    except Exception as e:  # noqa: BLE001
        facts["data_quality"] = {"reports": [], "warnings": [], "fetches": [],
                                 "min_score": None, "n_reports": 0}
        facts["errors"].append(f"数据质量汇总失败: {e}")
    _enrich_conclusion(facts)
    return facts


def _grade_text(score):
    if score is None:
        return "—"
    if score >= 85:
        return "A·优质"
    if score >= 70:
        return "B·可用"
    if score >= 55:
        return "C·低质量"
    return "D·不可用"


def _enrich_conclusion(facts):
    """第三阶段：为 judge 补齐支持依据/风险因素/成立条件/数据质量提示等结论要素。"""
    j = facts.get("judge")
    if not j:
        return
    typ = facts["meta"].get("typ")
    if typ == "market":
        row = next((r for r in (facts["market"].get("idx_rows") or [])
                    if r["code"] == "sh000001"), None)
        ind = (row or {}).get("indicators") or {}
    else:
        ind = (facts.get("target") or {}).get("indicators") or {}
        if not ind:
            ind = (facts.get("sector") or {}).get("indicators") or {}
    rg = facts.get("regime") or {}
    risks = []
    if rg.get("label") == "高波动市场":
        risks.append(f"市场处于高波动状态（{rg.get('rule', '')}）")
    if ind.get("atr_pct") is not None and ind["atr_pct"] >= 3.5:
        risks.append(f"波动风险：ATR14/收盘 {ind['atr_pct']:.1f}%")
    if ind.get("mdd60") is not None and ind["mdd60"] <= -15:
        risks.append(f"回撤风险：近60日最大回撤 {ind['mdd60']:.1f}%")
    if ind.get("rsi14") is not None and ind["rsi14"] >= 70:
        risks.append(f"短线过热：RSI14 {ind['rsi14']:.0f}（>70）")
    prem = (facts.get("target") or {}).get("premium")
    if prem is not None and prem > 1.0:
        risks.append(f"溢价风险：ETF 溢价 {prem:+.2f}%")
    h = facts.get("history") or {}
    if h.get("worst") is not None and h["worst"] <= -10:
        risks.append(f"历史相似形态最差后市 {h['worst']:.1f}%"
                     f"（样本 {len(h.get('similar') or [])} 例）")
    dq = facts.get("data_quality") or {}
    dq_note = []
    if dq.get("n_reports"):
        dq_note.append(f"本次质量报告 {dq['n_reports']} 份，最低分 {dq.get('min_score')}"
                       f"（{_grade_text(dq.get('min_score'))}）")
    else:
        dq_note.append("本次未记录质量报告")
    for w in (dq.get("warnings") or [])[:2]:
        dq_note.append(str(w))
    if dq.get("fetches"):
        dq_note.append(f"降级/失败记录 {len(dq['fetches'])} 条（详见数据质量与来源节）")
    if not risks:
        risks.append("未识别到额外风险因素（不代表无风险）")
    if dq.get("warnings") or (dq.get("min_score") is not None and dq["min_score"] < 70):
        risks.append("数据质量提示见“数据质量与来源”节")

    lean, score = j.get("lean"), j.get("score")
    thr = 3 if typ == "market" else 2
    conds = []
    if lean == "数据不足":
        conds.append("等待关键行情/资金数据恢复后再评估")
    else:
        if lean == "偏多":
            conds.append(f"规则评分维持 ≥{thr}（当前 {score}）")
        elif lean == "偏空":
            conds.append(f"规则评分维持 ≤-{thr}（当前 {score}）")
        else:
            conds.append(f"评分重新突破 ±{thr} 区间（当前 {score}）")
        ma20, ma60 = ind.get("ma20"), ind.get("ma60")
        if ma20 is not None and ma60 is not None:
            if lean == "偏多":
                conds.append(f"收盘不跌破 MA20（{ma20:.2f}）且 MA20 不低于 MA60（{ma60:.2f}）")
            elif lean == "偏空":
                conds.append(f"收盘不升破 MA20（{ma20:.2f}）且 MA20 不高于 MA60（{ma60:.2f}）")
            else:
                conds.append(f"需收盘突破 MA20（{ma20:.2f}）并得到量能确认")
        conds.append("关键行情与资金流数据未出现降级或缺失")
    j["basis"] = list(j.get("conditions") or [])
    j["risks"] = risks[:5]
    j["valid_conditions"] = conds
    j["data_quality_note"] = dq_note
    j["note"] = ("评分为规则打分，不是未来收益概率；未经统计校准，不输出成功概率。"
                 "历史统计中的“上涨占比”仅为样本频率，样本量有限。")
    facts["conclusion"] = {
        "judgement": f"{lean}（评分 {score}）",
        "support": j["basis"], "risks": j["risks"], "conditions": conds,
        "refutes": list(j.get("refutes") or []), "data_quality": dq_note,
        "note": j["note"],
    }


def _market_idx_rows(conn, live, depth):
    """大盘目标：五大宽基的K线/盘口/指标/资金流（每指数一线程并行）。"""
    n = 500 if depth == "deep" else 120
    def _one(code, name):
        wconn = store.connect()
        try:
            kl = data.fetch_kline(wconn, "idx", code, n=n)
            q = {}
            if live:
                try:
                    q = data.update_quote(wconn, "idx", code, tries=2)
                except Exception:  # noqa: BLE001
                    q = {}
            ff = []
            if live:
                try:
                    ff = sources.fetch_fflow("idx", code, 10, tries=2)[0]
                except Exception:  # noqa: BLE001
                    ff = []
            return {"code": code, "name": q.get("name") or name, "kline": kl,
                    "quote": q, "indicators": summarize(kl), "fflow": ff,
                    "kline_meta": data.kline_meta("idx", code)}
        finally:
            wconn.close()
    if live:
        with _cf.ThreadPoolExecutor(max_workers=5) as ex:
            return list(ex.map(lambda c: _one(*c), MARKET_IDX))
    return [_one(c, name) for c, name in MARKET_IDX]


def _zt_stats(zt):
    """涨停池结构：连板梯队、行业分布、高标个股、炸板率。"""
    if not zt:
        return None
    up = zt.get("up") or []
    ladder = {}
    inds = {}
    for it in up:
        lbc = int(it.get("lbc") or 1)
        ladder[lbc] = ladder.get(lbc, 0) + 1
        ind = (it.get("hybk") or "其他").strip()
        inds[ind] = inds.get(ind, 0) + 1
    leaders = sorted(up, key=lambda x: (-(x.get("lbc") or 0), -(x.get("amount") or 0)))[:6]
    denom = (zt.get("up_tc") or 0) + (zt.get("zb_tc") or 0)
    return {
        "up_tc": zt.get("up_tc") or 0,
        "down_tc": zt.get("down_tc") or 0,
        "zb_tc": zt.get("zb_tc") or 0,
        "zb_rate": (zt.get("zb_tc") or 0) / denom * 100 if denom else None,
        "ladder": dict(sorted(ladder.items(), reverse=True)),
        "max_lbc": max(ladder) if ladder else 0,
        "industries": sorted(inds.items(), key=lambda x: -x[1])[:6],
        "leaders": [{"name": it.get("n", ""), "lbc": it.get("lbc") or 0,
                     "ind": it.get("hybk") or "", "pct": it.get("zdp")}
                    for it in leaders],
    }


def _member_zt(members):
    """板块内成分股涨跌结构（基于实时成分列表）。"""
    if not members:
        return None
    n = len(members)
    ups = sum(1 for m in members if m.get("pct") is not None and m["pct"] > 0.02)
    downs = sum(1 for m in members if m.get("pct") is not None and m["pct"] < -0.02)
    lu = sum(1 for m in members if m.get("pct") is not None and 9.6 <= m["pct"] <= 10.6)
    lu20 = sum(1 for m in members if m.get("pct") is not None and 19.6 <= m["pct"] <= 20.6)
    ld = sum(1 for m in members if m.get("pct") is not None and -10.6 <= m["pct"] <= -9.6)
    ld20 = sum(1 for m in members if m.get("pct") is not None and -20.6 <= m["pct"] <= -19.6)
    return {
        "n": n, "up": ups, "down": downs,
        "limit_up": lu + lu20, "limit_down": ld + ld20,
        "up_ratio": ups / n * 100,
        "amount": (sum(v for v in (m.get("amount") for m in members)
                        if v is not None)
                   if any(m.get("amount") is not None for m in members) else None),
        "main_inflow": (sum(v for v in (m.get("main_inflow") for m in members)
                            if v is not None)
                        if any(m.get("main_inflow") is not None for m in members) else None),
    }


def _sector_view(conn, target, live, depth, facts):
    """板块/主题目标：板块指数 K 线/盘口/资金流 + 实时成分股结构 + 主题多板块摘要。"""
    cands = sources.board_lookup(conn, target["code"])
    if not cands:
        facts["errors"].append(
            f"板块查找失败: {target['code']}（建议 desk.py probe 或先 archive 更新板块列表）")
        return None
    code, bname, btyp = cands[0]
    n = 250 if depth == "deep" else 60
    try:
        kl = data.fetch_kline(conn, "board", code, n=n)
    except Exception as e:  # noqa: BLE001
        facts["errors"].append(f"板块K线 {code}: {e}")
        kl = []
    km = data.kline_meta("board", code)
    if km.get("status") in ("failed", "empty", "format_error"):
        facts["errors"].append(f"板块K线 {code} 降级：{km.get('note') or km.get('status')}")
    q, ff, lst, members = {}, [], [], []
    if live:
        try:
            q = data.update_quote(conn, "board", code, tries=2)
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"板块盘口 {code}: {e}")
        try:
            ff = sources.fetch_fflow("board", code, 10, tries=2)[0]
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"板块资金流 {code}: {e}")
        try:
            lst = sources.fetch_board_list(btyp, topn=100)
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"板块列表 {btyp}: {e}")
        try:
            members = sources.fetch_board_members(code)
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"板块成分 {code}: {e}")
    bl = next((r for r in lst if r["code"] == code), None)
    # 板块当日快照落库 sector_daily
    try:
        store.upsert_many(conn, "sector_daily", [(
            code, bname, btyp, time.strftime("%Y-%m-%d"),
            q.get("open"), q.get("high"), q.get("low"), q.get("price"),
            q.get("pct"), q.get("amount"),
            (bl or {}).get("turnover") or q.get("turnover"),
            (bl or {}).get("main_inflow"),
            (bl or {}).get("up_cnt"), (bl or {}).get("down_cnt"),
            (bl or {}).get("leader"), (bl or {}).get("leader_code"),
            (bl or {}).get("leader_pct"), (bl or {}).get("leader_lbc"))],
            ("sector_code", "name", "typ", "date", "open", "high", "low", "close",
             "pct", "amount", "turnover", "main_inflow", "up_cnt", "down_cnt",
             "leader", "leader_code", "leader_pct", "leader_lbc"))
    except Exception as e:  # noqa: BLE001
        facts["errors"].append(f"sector_daily 落库: {e}")
    view = {"code": code, "name": bname, "btyp": btyp, "kline": kl,
            "quote": q, "indicators": summarize(kl) if kl else {},
            "fflow": ff,
            "list": bl, "members": members, "zt": _member_zt(members),
            "theme_boards": _theme_boards(conn, target, code, live)
            if target["typ"] == "theme" else []}
    if live:
        try:
            view["sh_pct"] = sources.fetch_quote_em("idx", "sh000001", tries=2).get("pct")
        except Exception as e:  # noqa: BLE001
            facts["errors"].append(f"上证基准 {e}")
    return view


def _theme_boards(conn, target, primary_code, live):
    """theme 目标：主题下全部板块摘要（配置映射或概念名匹配），主板块排最前。"""
    rows = []
    codes = CFG["theme_board_map"].get(target["code"]) or []
    if not codes:
        for typ in ("industry", "concept"):
            for r in store.cache_get(conn, f"board_list:{typ}", ttl=3600) or []:
                if target["code"] in r["name"] or r["name"] in target["code"]:
                    codes.append(r["code"])
        codes = list(dict.fromkeys(codes))[:8]
    for bk in codes:
        kl = []
        if live:
            try:
                kl = data.fetch_kline(conn, "board", bk, 21)
            except Exception:  # noqa: BLE001
                kl = []
        pct = pct5 = None
        if len(kl) >= 2:
            pct = (kl[-1]["close"] / kl[-2]["close"] - 1) * 100
        if len(kl) >= 6:
            pct5 = (kl[-1]["close"] / kl[-6]["close"] - 1) * 100
        rows.append({"code": bk, "pct": pct, "pct5": pct5})
    rows.sort(key=lambda r: (r["code"] != primary_code, -(r["pct"] or -99)))
    return rows


def _theme_rs(conn, live):
    rows = []
    if live:
        uniq = list(dict.fromkeys(bk for bks in CFG["theme_board_map"].values()
                                  for bk in bks))
        def _fetch(bk):
            wconn = store.connect()
            try:
                try:
                    data.fetch_kline(wconn, "board", bk, 6)
                except Exception:  # noqa: BLE001
                    pass
            finally:
                wconn.close()
        with _cf.ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(_fetch, uniq))
    for theme, bks in CFG["theme_board_map"].items():
        rs = board_rs(conn, bks, n_hist=6)
        pcts = [r["pct"] for r in rs if r.get("pct") is not None]
        pct5s = [r["pct5"] for r in rs if r.get("pct5") is not None]
        if pcts:
            rows.append({"name": theme, "pct": sum(pcts) / len(pcts),
                         "pct5": sum(pct5s) / len(pct5s) if pct5s else None,
                         "boards": len(bks),
                         "detail": [f"{r['name']} {r['pct']:+.2f}%" for r in rs
                                    if r.get("pct") is not None]})
    rows.sort(key=lambda r: r["pct"], reverse=True)
    return rows


def _compare_rows(conn, target, live):
    rows = []
    if target["typ"] == "compare":
        codes = [target["code"]] + CFG["watchlist"]["compare"].get(
            f"{target['sub']}:{target['code']}", [])
    elif target["typ"] == "etf":
        codes = [target["code"]] + CFG["watchlist"]["compare"].get(
            f"etf:{target['code']}", [])
    else:
        return rows
    for c in codes:
        name = _find_name("etf", c) or c
        kl = data.fetch_kline(conn, "etf", c, 21) if live else []
        q = sources.fetch_quote_em("etf", c) if live else {}
        rows.append({
            "code": c, "name": name,
            "pct": q.get("pct"), "premium": q.get("premium"),
            "pct5": (kl[-1]["close"] / kl[-6]["close"] - 1) * 100 if len(kl) >= 6 else None,
            "pct20": (kl[-1]["close"] / kl[0]["close"] - 1) * 100 if len(kl) >= 2 else None,
        })
    return rows


def _portfolio_view(live):
    out = {"rows": [], "total_cost": 0, "total_mv": 0}
    for h in CFG["portfolio"]:
        q = sources.fetch_quote_em("etf", h["code"]) if live else {}
        price = q.get("price")
        mv = price * h["shares"] if price else None
        pnl = (price - h["cost"]) * h["shares"] if price else None
        out["rows"].append({"code": h["code"], "name": h["name"], "cost": h["cost"],
                            "price": price, "mv": mv, "pnl": pnl,
                            "pnl_pct": (price / h["cost"] - 1) * 100 if price else None})
        out["total_cost"] += h["cost"] * h["shares"]
        out["total_mv"] += mv or 0
    if out["total_cost"]:
        out["pnl"] = out["total_mv"] - out["total_cost"]
        out["pnl_pct"] = out["pnl"] / out["total_cost"] * 100
    return out


# ---------- 条件化判断（规则引擎，只输出倾向/条件/反证，不替代人工决策） ----------

def judge(facts):
    """确定性规则 → {lean, score, conditions[], refutes[]}。所有数字来自 facts。"""
    cond, refute = [], []
    t = facts.get("target")
    if not t or not t.get("indicators") or not t.get("kline"):
        return {"lean": "数据不足", "score": 0, "conditions": cond, "refutes": refute}
    ind = t["indicators"]
    q = t.get("quote") or {}
    px = q.get("price") or t["kline"][-1]["close"]
    score = round(ind.get("trend_score") or 0)  # 趋势评分打底

    if ind.get("trend_score", 0) > 0:
        cond.append(f"趋势评分 {ind['trend_score']:+.0f}（{ind.get('trend')}），收盘 {px:.3f}")
    elif ind.get("trend_score", 0) < 0:
        refute.append(f"趋势评分 {ind['trend_score']:+.0f}（{ind.get('trend')}）")

    # RSI
    rsi = ind.get("rsi14")
    if rsi is not None:
        if rsi < 30:
            score += 1
            cond.append(f"RSI14={rsi:.0f} 超卖（技术性反弹条件，非概率结论）")
        elif rsi > 70:
            score -= 1
            refute.append(f"RSI14={rsi:.0f} 超买，追高风险")
    # 量能
    vr = ind.get("vol_ratio") or 0
    if vr > 1.5:
        score += 1
        cond.append(f"量比 {vr:.1f}，放量")
    elif vr < 0.6:
        refute.append(f"量比 {vr:.1f}，缩量观望")
    # 市场温度
    m = facts["market"].get("temperature")
    if m:
        if m["score"] >= 75:
            refute.append(f"市场温度 {m['score']}（{facts['market']['label']}），追高需谨慎")
        elif m["score"] <= 25:
            cond.append(f"市场温度 {m['score']}（{facts['market']['label']}），冰点区或有修复")
        elif 40 <= m["score"] <= 60:
            score += 1
            cond.append(f"市场温度 {m['score']}，中性环境")
    # ETF 溢价
    prem = t.get("premium")
    if prem is not None:
        if prem > 1.0:
            refute.append(f"溢价 {prem:+.2f}%，场内买入成本偏高")
        elif prem < -0.5:
            cond.append(f"折价 {prem:+.2f}%，场内买入划算")
    # 资金流
    ff = t.get("fflow") or []
    if ff:
        s5 = sum(r["main"] for r in ff[-5:])
        if s5 > 0:
            score += 1
            cond.append(f"近5日主力净流入 {s5:+.2f} 亿")
        else:
            refute.append(f"近5日主力净流出 {s5:+.2f} 亿")
    # 相似历史
    h = facts.get("history")
    if h and h.get("win_rate") is not None:
        if h["win_rate"] >= 60:
            score += 1
            cond.append(f"历史相似形态 {len(h['similar'])} 例，上涨占比 {h['win_rate']:.0f}%（历史统计），"
                        f"平均后市 {h.get('fwd_avg', 0):+.1f}%")
        elif h["win_rate"] <= 40:
            score -= 1
            refute.append(f"历史相似形态上涨占比仅 {h['win_rate']:.0f}%")

    lean = "偏多" if score >= 2 else ("偏空" if score <= -2 else "中性")
    return {"lean": lean, "score": score, "conditions": cond, "refutes": refute}


def judge_market(facts):
    """大盘规则引擎：趋势/广度/量能/资金/情绪/涨跌停结构/成长相对强弱/相似历史。"""
    cond, refute = [], []
    m = facts["market"].get("temperature") or {}
    zt = facts["market"].get("zt_stats") or {}
    rows = facts["market"].get("idx_rows") or []
    sh = next((r for r in rows if r["code"] == "sh000001"), None)
    cyb = next((r for r in rows if r["code"] == "sz399006"), None)
    score = 0

    if sh and sh.get("indicators"):
        ind = sh["indicators"]
        px = (sh.get("quote") or {}).get("price") or ind.get("last")
        ma20, ma60 = ind.get("ma20"), ind.get("ma60")
        if ma20 and px:
            if px >= ma20:
                score += 1
                cond.append(f"上证 {px:.0f} 站上 MA20 {ma20:.0f}")
            else:
                score -= 1
                refute.append(f"上证 {px:.0f} 跌破 MA20 {ma20:.0f}")
        if ma20 and ma60:
            if ma20 >= ma60:
                score += 1
                cond.append(f"MA20 {ma20:.0f} 高于 MA60 {ma60:.0f}，中期结构未坏")
            else:
                score -= 1
                refute.append(f"MA20 {ma20:.0f} 低于 MA60 {ma60:.0f}，中期结构走弱")
        rsi = ind.get("rsi14")
        if rsi is not None:
            if rsi >= 75:
                score -= 1
                refute.append(f"上证 RSI14 {rsi:.0f}，短线过热")
            elif rsi <= 30:
                score += 1
                cond.append(f"上证 RSI14 {rsi:.0f}，超卖修复区")
        p5 = ind.get("pct_5d")
        if p5 is not None:
            if p5 >= 3:
                score -= 1
                refute.append(f"上证 5 日已涨 {p5:+.1f}%，追高空间受限")
            elif p5 <= -3:
                score += 1
                cond.append(f"上证 5 日跌 {p5:+.1f}%，短线超跌")

    if m:
        ur = m.get("up_ratio")
        if ur is not None:
            if ur >= 55:
                score += 1
                cond.append(f"上涨家数占比 {ur:.0f}%，广度偏强")
            elif ur <= 45:
                score -= 1
                refute.append(f"上涨家数占比 {ur:.0f}%，广度偏弱")
        lu, ld = m.get("limit_up") or 0, m.get("limit_down") or 0
        if lu - ld >= 30:
            score += 1
            cond.append(f"涨停 {lu} 家 vs 跌停 {ld} 家，赚钱效应在")
        elif ld >= 20:
            score -= 1
            refute.append(f"跌停 {ld} 家，亏钱效应扩散")
        amt = m.get("total_amount")
        if amt is not None:
            if amt >= 18000:
                score += 1
                cond.append(f"两市成交 {amt:.0f} 亿，量能充裕")
            elif amt <= 12000:
                score -= 1
                refute.append(f"两市成交 {amt:.0f} 亿，缩量")
        mi = m.get("main_inflow")
        if mi is not None:
            if mi > 0:
                score += 1
                cond.append(f"全市场主力净流入 {mi:+.0f} 亿")
            elif mi < 0:
                score -= 1
                refute.append(f"全市场主力净流出 {mi:+.0f} 亿")
            # mi == 0 或缺失：不判断方向（缺失不当作净流出 0 亿）
        ts = m.get("score")
        if ts is not None:
            if ts >= 75:
                score -= 1
                refute.append(f"情绪评分 {ts:.0f}（{facts['market'].get('label')}），过热")
            elif ts <= 25:
                score += 1
                cond.append(f"情绪评分 {ts:.0f}（{facts['market'].get('label')}），冰点")

    if zt:
        zr = zt.get("zb_rate")
        if zr is not None:
            if zr >= 40:
                score -= 1
                refute.append(f"炸板率 {zr:.0f}%，封板意愿弱")
            elif zr <= 15 and (zt.get("up_tc") or 0) >= 30:
                score += 1
                cond.append(f"炸板率仅 {zr:.0f}%，封板意愿强")

    if sh and cyb:
        sp = (sh.get("quote") or {}).get("pct")
        cp = (cyb.get("quote") or {}).get("pct")
        if sp is not None and cp is not None:
            if cp - sp >= 0.5:
                score += 1
                cond.append(f"创业板 {cp:+.1f}% 强于上证 {sp:+.1f}%，风险偏好回升")
            elif cp - sp <= -0.5:
                score -= 1
                refute.append(f"创业板 {cp:+.1f}% 弱于上证 {sp:+.1f}%，资金偏防御")

    h = facts.get("history") or {}
    if h.get("win_rate") is not None:
        if h["win_rate"] >= 60:
            score += 1
            cond.append(f"上证相似形态 {len(h['similar'])} 例，5 日上涨占比 {h['win_rate']:.0f}%（历史统计）")
        elif h["win_rate"] <= 40:
            score -= 1
            refute.append(f"上证相似形态 5 日上涨占比仅 {h['win_rate']:.0f}%")

    score = max(-6, min(6, score))
    lean = "偏多" if score >= 3 else ("偏空" if score <= -3 else "中性")
    return {"lean": lean, "score": score, "conditions": cond, "refutes": refute}


def judge_sector(facts):
    """板块/主题规则引擎（表驱动，规则名进账本供 calibrate 校准）：
    趋势/均线/RSI/广度/涨停结构/资金/相对强弱/连板高度/相似历史。"""
    cond, refute, rules = [], [], []
    W = CFG.get("rule_weights") or {}

    def hit(name, side, text, v):
        w = float(W.get(name, 1.0))
        (cond if side == "cond" else refute).append(text)
        rules.append({"name": name, "side": side, "weight": w})
        return v * w

    s = facts.get("sector")
    if not s or not s.get("indicators") or not s.get("kline"):
        return {"lean": "数据不足", "score": 0, "conditions": cond,
                "refutes": refute, "rules": rules}
    ind = s["indicators"]
    q = s.get("quote") or {}
    px = q.get("price") or ind.get("last")
    score = round((ind.get("trend_score") or 0) * float(W.get("trend", 1.0)), 3)

    if (ind.get("trend_score") or 0) > 0:
        hit("trend", "cond", f"板块趋势评分 {ind['trend_score']:+.0f}（{ind.get('trend')}），指数 {px:.1f}", 0)
    elif (ind.get("trend_score") or 0) < 0:
        hit("trend", "refute", f"板块趋势评分 {ind['trend_score']:+.0f}（{ind.get('trend')}）", 0)

    ma20, ma60 = ind.get("ma20"), ind.get("ma60")
    if ma20 and px:
        if px >= ma20:
            score += hit("ma20", "cond", f"板块指数站上 MA20 {ma20:.1f}", 1)
        else:
            score += hit("ma20", "refute", f"板块指数跌破 MA20 {ma20:.1f}", -1)
    if ma20 and ma60:
        if ma20 >= ma60:
            score += hit("ma2060", "cond", f"MA20 {ma20:.1f} 高于 MA60 {ma60:.1f}，中期结构完好", 1)
        else:
            score += hit("ma2060", "refute", f"MA20 {ma20:.1f} 低于 MA60 {ma60:.1f}，中期仍弱", -1)

    rsi = ind.get("rsi14")
    if rsi is not None:
        if rsi >= 75:
            score += hit("rsi", "refute", f"板块 RSI14 {rsi:.0f}，情绪过热", -1)
        elif rsi <= 30:
            score += hit("rsi", "cond", f"板块 RSI14 {rsi:.0f}，超卖修复区", 1)

    p5 = ind.get("pct_5d")
    if p5 is not None:
        if p5 >= 8:
            score += hit("pct5", "refute", f"板块 5 日已涨 {p5:+.1f}%，短期透支", -1)
        elif p5 <= -5:
            score += hit("pct5", "cond", f"板块 5 日跌 {p5:+.1f}%，短线超跌", 1)

    z = s.get("zt") or {}
    ur = z.get("up_ratio")
    if ur is not None:
        if ur >= 60:
            score += hit("breadth", "cond", f"成分上涨占比 {ur:.0f}%，广度强", 1)
        elif ur <= 40:
            score += hit("breadth", "refute", f"成分上涨占比 {ur:.0f}%，广度弱", -1)
    lu, ld = z.get("limit_up") or 0, z.get("limit_down") or 0
    if lu >= 5 and lu - ld >= 3:
        score += hit("limit", "cond", f"成分涨停 {lu} 家 vs 跌停 {ld} 家，赚钱效应足", 1)
    elif ld >= 3:
        score += hit("limit", "refute", f"成分跌停 {ld} 家，亏钱效应扩散", -1)

    mi = (s.get("list") or {}).get("main_inflow")
    if mi is not None:
        if mi > 0:
            score += hit("inflow", "cond", f"板块主力净流入 {mi:+.1f} 亿", 1)
        else:
            score += hit("inflow", "refute", f"板块主力净流出 {mi:+.1f} 亿", -1)

    if q.get("pct") is not None and s.get("sh_pct") is not None:
        rs = q["pct"] - s["sh_pct"]
        if rs >= 1:
            score += hit("rs", "cond",
                         f"板块 {q['pct']:+.1f}% 跑赢上证 {s['sh_pct']:+.1f}%（超额 {rs:+.1f}pct）", 1)
        elif rs <= -1:
            score += hit("rs", "refute", f"板块 {q['pct']:+.1f}% 跑输上证 {s['sh_pct']:+.1f}%", -1)

    lbc = (s.get("list") or {}).get("leader_lbc") or 0
    if lbc >= 3:
        score += hit("leader", "cond",
                     f"领涨 {((s.get('list') or {}).get('leader') or '')} 已达 {lbc} 连板，人气标杆", 1)

    h = facts.get("history") or {}
    if h.get("win_rate") is not None:
        if h["win_rate"] >= 60:
            score += hit("history", "cond",
                         f"板块相似形态 {len(h.get('similar') or [])} 例，5 日上涨占比 {h['win_rate']:.0f}%（历史统计）", 1)
        elif h["win_rate"] <= 40:
            score += hit("history", "refute",
                         f"板块相似形态 5 日上涨占比仅 {h['win_rate']:.0f}%", -1)

    score = max(-6, min(6, score))
    lean = "偏多" if score >= 2 else ("偏空" if score <= -2 else "中性")
    return {"lean": lean, "score": score, "conditions": cond,
            "refutes": refute, "rules": rules}
