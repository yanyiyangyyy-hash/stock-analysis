#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据质量检查与 0–100 评分（规则显式、可追溯）。

评分公式（数据层统一口径）：
  total = 完整性(35) + 时效性(20) + 一致性(25) + 来源可靠性(20)

K线：
- 完整性 35：必备字段加权命中率（open/high/low 各1，close 2，volume 1，amount 1）。
- 时效性 20：最后一根 K 线日期距期望交易日天数 D：D=0→20，1→15，2–3→10，4–10→5，>10→0。
- 一致性 25：OHLC 违规每处 -5（上限 25）；异常涨跌幅(>|31%|)每处 -3（上限 9）；
  成交量异常（0 或 >10×前20日均量）每处 -2（上限 6）；重复日期 -5；
  交易日历缺失率 ×10 扣分（无日历时用间隔 >7 自然日缺口每处 -2，上限 10）。
- 来源可靠性 20：eastmoney 20 / tencent 17 / sina 15 / manual 10 / 未知 0。

盘口：
- 完整性 35：price/prev_close/open/high/low/vol/amount 命中率。
- 时效性 20：ts 距当前 ≤15 分钟→20，≤1 小时→15，≤1 天→10，否则 0。
- 一致性 25：OHLC 违规 -5/处；现价与最新收盘冲突 >1% -10；与快照价冲突 >2% -10。
- 来源可靠性 20 同上。

快照：
- 完整性 35：price/volume/amount 命中率。
- 时效性 20：快照数据日期是否为期望交易日（是→20，否→0）。
- 一致性 25：价格缺失/异常跌幅 (>|31%|) /来源冲突扣分。
- 来源可靠性 20 同上。

等级：A(≥85 优质) / B(≥70 可用) / C(≥55 低质量) / D(<55 不可用)。
低质量（C/D）不得无提示进入正式分析——由调用方写入 facts.errors 与数据质量节。
"""
import time

S = {"eastmoney": 20.0, "tencent": 17.0, "sina": 15.0, "manual": 10.0}
KLINE_WEIGHTS = (("open", 1.0), ("high", 1.0), ("low", 1.0), ("close", 2.0),
                 ("volume", 1.0), ("amount", 1.0))
QUOTE_FIELDS = ("price", "prev_close", "open", "high", "low", "vol", "amount")
SNAPSHOT_FIELDS = ("price", "volume", "amount")


def grade_of(score):
    if score >= 85:
        return "A", "优质"
    if score >= 70:
        return "B", "可用"
    if score >= 55:
        return "C", "低质量"
    return "D", "不可用"


def _days_between(a, b):
    import datetime as _dt
    try:
        da = _dt.date.fromisoformat(str(a)[:10])
        db = _dt.date.fromisoformat(str(b)[:10])
        return (db - da).days
    except (ValueError, TypeError):
        return None


def _last_date(rows):
    dates = [r.get("date") or r.get("trade_date") for r in rows or []]
    dates = [d for d in dates if d]
    return max(dates) if dates else None


# ---------------- K线 ----------------

def kline_checks(rows, expected_last=None, calendar=None, pct_limit=31.0):
    """返回 {issues, counts, completeness, stale_days}。rows 为规范/库内 K 线（date 或 trade_date）。"""
    issues = []
    n = len(rows or [])
    if n == 0:
        return {"issues": [{"code": "empty", "detail": "无K线数据"}],
                "completeness": 0.0, "stale_days": None, "counts": {}}
    present = 0.0
    total = sum(w for _, w in KLINE_WEIGHTS)
    for r in rows:
        for f, w in KLINE_WEIGHTS:
            v = r.get(f)
            if f == "volume" and v is None:
                v = r.get("vol")
            if v is not None:
                present += w
    completeness = present / (total * n) if total else 0.0

    bad_ohlc = 0
    pct_bad = 0
    dup = 0
    seen = set()
    for r in rows:
        d = r.get("date") or r.get("trade_date")
        if d in seen:
            dup += 1
        seen.add(d)
        o, h, l, c = r.get("open"), r.get("high"), r.get("low"), r.get("close")
        if None not in (o, h, l, c):
            if (o < 0 or l < 0 or c < 0 or h < 0
                    or h < max(o, c) - 1e-9 or l > min(o, c) + 1e-9 or h < l):
                bad_ohlc += 1
                if len([i for i in issues if i["code"] == "bad_ohlc"]) < 10:
                    issues.append({"code": "bad_ohlc", "date": d,
                                   "detail": f"O/H/L/C={o}/{h}/{l}/{c}"})
        p = r.get("pct")
        if p is not None and abs(p) > pct_limit:
            pct_bad += 1
            if len([i for i in issues if i["code"] == "pct_anomaly"]) < 10:
                issues.append({"code": "pct_anomaly", "date": d,
                               "detail": f"pct={p}"})
    # 成交量异常：0，或 >10×前 20 日均量
    vol_bad = 0
    vols = []
    for r in rows:
        v = r.get("volume") if r.get("volume") is not None else r.get("vol")
        if v is not None and v <= 0:
            vol_bad += 1
            if len([i for i in issues if i["code"] == "volume_anomaly"]) < 10:
                issues.append({"code": "volume_anomaly",
                               "date": r.get("date") or r.get("trade_date"),
                               "detail": f"volume={v}"})
        if v is not None and vols:
            prev = vols[-20:]
            med = sorted(prev)[len(prev) // 2]
            if med > 0 and v > 10 * med:
                vol_bad += 1
                if len([i for i in issues if i["code"] == "volume_anomaly"]) < 10:
                    issues.append({"code": "volume_anomaly",
                                   "date": r.get("date") or r.get("trade_date"),
                                   "detail": f"volume={v} > 10×median({med})"})
        if v is not None:
            vols.append(v)
    if dup:
        issues.append({"code": "duplicate", "detail": f"重复日期 {dup} 处"})
    # 日期连续性
    gap_bad = 0
    cal_span = 0
    if calendar:
        cal = sorted({d for d in calendar if d})
        if len(cal) >= 2:
            present_dates = {r.get("date") or r.get("trade_date") for r in rows}
            span = [d for d in cal if min(present_dates) <= d <= max(present_dates)]
            miss = [d for d in span if d not in present_dates]
            cal_span = len(span)
            if miss:
                issues.append({"code": "date_gap", "detail": f"缺少交易日 {len(miss)} 个",
                               "missing": miss[:10]})
                gap_bad = len(miss)
    else:
        dates = sorted({r.get("date") or r.get("trade_date") for r in rows if
                        (r.get("date") or r.get("trade_date"))})
        for a, b in zip(dates, dates[1:]):
            dd = _days_between(a, b)
            if dd is not None and dd > 7:
                gap_bad += 1
                if len([i for i in issues if i["code"] == "date_gap"]) < 10:
                    issues.append({"code": "date_gap", "detail": f"{a} → {b} 间隔 {dd} 天"})
    stale_days = _days_between(_last_date(rows), expected_last) if expected_last else None
    counts = {"bad_ohlc": bad_ohlc, "pct_anomaly": pct_bad, "volume_anomaly": vol_bad,
              "duplicate": dup, "date_gap": gap_bad, "calendar_span": cal_span}
    return {"issues": issues, "counts": counts, "completeness": completeness,
            "stale_days": stale_days, "n": n}


def kline_score(rows, source="", expected_last=None, calendar=None, pct_limit=31.0):
    """K线质量评分（0–100）。返回完整报告 dict。"""
    chk = kline_checks(rows, expected_last=expected_last, calendar=calendar,
                       pct_limit=pct_limit)
    comp = 35.0 * chk["completeness"]
    d = chk["stale_days"]
    if d is None:
        time_c = 0.0
    elif d <= 0:
        time_c = 20.0
    elif d == 1:
        time_c = 15.0
    elif d <= 3:
        time_c = 10.0
    elif d <= 10:
        time_c = 5.0
    else:
        time_c = 0.0
    c = chk["counts"]
    cons = 25.0
    cons -= 5.0 * min(5, c.get("bad_ohlc", 0))
    cons -= 3.0 * min(3, c.get("pct_anomaly", 0))
    cons -= 2.0 * min(3, c.get("volume_anomaly", 0))
    if c.get("duplicate"):
        cons -= 5.0
    if calendar:
        span_n = c.get("calendar_span") or 0
        miss_n = c.get("date_gap", 0)
        if span_n:
            cons -= min(10.0, miss_n / span_n * 10.0)
    else:
        cons -= min(10.0, c.get("date_gap", 0) * 2.0)
    cons = max(0.0, cons)
    rel = S.get(source, 0.0)
    score = round(max(0.0, min(100.0, comp + time_c + cons + rel)), 1)
    grade, label = grade_of(score)
    return {
        "scope": "kline", "status": "ok" if chk["n"] else "empty",
        "n": chk["n"], "issues": chk["issues"], "checks": chk["counts"],
        "score": score, "grade": grade, "grade_label": label,
        "source": source, "components": {"completeness": round(comp, 1),
                                         "timeliness": round(time_c, 1),
                                         "consistency": round(cons, 1),
                                         "reliability": round(rel, 1)},
        "stale_days": d, "completeness": round(chk["completeness"], 3),
    }


# ---------------- 盘口 ----------------

def quote_checks(q, kline_last=None, snapshot_price=None, now=None, pct_limit=31.0):
    issues = []
    if not q:
        return {"issues": [{"code": "empty", "detail": "无盘口数据"}], "completeness": 0.0,
                "good": False}
    present = sum(1 for f in QUOTE_FIELDS if q.get(f) is not None)
    completeness = present / len(QUOTE_FIELDS)
    missing = [f for f in QUOTE_FIELDS if q.get(f) is None]
    if missing:
        issues.append({"code": "missing_fields", "detail": "缺失: " + ",".join(missing)})
    o, h, l, c = q.get("open"), q.get("high"), q.get("low"), q.get("price")
    if None not in (o, h, l, c) and (h < max(o, c) - 1e-9 or l > min(o, c) + 1e-9 or h < l):
        issues.append({"code": "bad_ohlc", "detail": f"O/H/L/C={o}/{h}/{l}/{c}"})
    if c is not None and q.get("limit_up") is not None and c > q["limit_up"] * 1.005:
        issues.append({"code": "over_limit_up", "detail": f"price={c} > limit_up={q['limit_up']}"})
    if c is not None and q.get("limit_down") is not None and c < q["limit_down"] * 0.995:
        issues.append({"code": "under_limit_down",
                       "detail": f"price={c} < limit_down={q['limit_down']}"})
    if c is not None and kline_last is not None:
        try:
            diff = abs(c / float(kline_last) - 1)
            if diff > 0.01:
                issues.append({"code": "source_conflict",
                               "detail": f"现价 {c} 与K线最新收盘 {kline_last} 偏差 {diff*100:.2f}%"})
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    if c is not None and snapshot_price is not None:
        try:
            diff = abs(c / float(snapshot_price) - 1)
            if diff > 0.02:
                issues.append({"code": "source_conflict",
                               "detail": f"现价 {c} 与快照价 {snapshot_price} 偏差 {diff*100:.2f}%"})
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    pct = q.get("pct")
    if pct is not None and abs(pct) > pct_limit:
        issues.append({"code": "pct_anomaly", "detail": f"pct={pct}"})
    # 时效性
    age_min = None
    ts = q.get("ts")
    if ts:
        try:
            t = time.mktime(time.strptime(str(ts)[:19], "%Y-%m-%d %H:%M:%S"))
            now = now or time.time()
            age_min = max(0.0, (now - t) / 60.0)
        except (ValueError, OverflowError):
            age_min = None
    good = not any(i["code"] in ("bad_ohlc", "source_conflict") for i in issues)
    return {"issues": issues, "completeness": completeness, "age_min": age_min,
            "good": good}


def quote_score(q, source="", kline_last=None, snapshot_price=None, now=None):
    chk = quote_checks(q, kline_last=kline_last, snapshot_price=snapshot_price, now=now)
    comp = 35.0 * chk["completeness"]
    age = chk.get("age_min")
    if age is None:
        time_c = 10.0 if (q and q.get("price") is not None) else 0.0
    elif age <= 15:
        time_c = 20.0
    elif age <= 60:
        time_c = 15.0
    elif age <= 1440:
        time_c = 10.0
    else:
        time_c = 0.0
    cons = 25.0
    for i in chk["issues"]:
        if i["code"] == "bad_ohlc":
            cons -= 5
        elif i["code"] == "source_conflict":
            cons -= 10
        elif i["code"] in ("over_limit_up", "under_limit_down", "pct_anomaly"):
            cons -= 3
    cons = max(0.0, cons)
    rel = S.get(source, 0.0)
    score = round(max(0.0, min(100.0, comp + time_c + cons + rel)), 1)
    grade, label = grade_of(score)
    return {"scope": "quote", "status": "ok" if q else "empty", "issues": chk["issues"],
            "score": score, "grade": grade, "grade_label": label, "source": source,
            "components": {"completeness": round(comp, 1), "timeliness": round(time_c, 1),
                           "consistency": round(cons, 1), "reliability": round(rel, 1)}}


# ---------------- 快照 ----------------

def snapshot_score(rows, source="", expected_date=None, now=None):
    rows = rows or []
    if not rows:
        return {"scope": "snapshot", "status": "empty", "issues": [{"code": "empty"}],
                "score": 0.0, "grade": "D", "grade_label": "不可用", "source": source,
                "components": {}}
    present = 0
    total = len(rows) * len(SNAPSHOT_FIELDS)
    bad_pct = 0
    missing_price = 0
    bad_ohlc = 0
    for r in rows:
        for f in SNAPSHOT_FIELDS:
            v = r.get(f)
            if f == "volume" and v is None:
                v = r.get("vol")
            if v is not None:
                present += 1
        if r.get("price") is None:
            missing_price += 1
        p = r.get("pct")
        if p is not None and abs(p) > 31.0:
            bad_pct += 1
    completeness = present / total if total else 0.0
    comp = 35.0 * completeness
    issues = []
    if missing_price:
        issues.append({"code": "missing_price", "detail": f"{missing_price} 行缺价格"})
    if bad_pct:
        issues.append({"code": "pct_anomaly", "detail": f"{bad_pct} 行涨跌幅超 31%"})
    dates = {r.get("date") for r in rows if r.get("date")}
    fresh = bool(expected_date and expected_date in dates)
    time_c = 20.0 if fresh else 0.0
    cons = max(0.0, 25.0 - min(15.0, bad_pct * 0.5) - min(10.0, missing_price * 0.2) - 5.0 * bad_ohlc)
    rel = S.get(source, 0.0)
    score = round(max(0.0, min(100.0, comp + time_c + cons + rel)), 1)
    grade, label = grade_of(score)
    return {"scope": "snapshot", "status": "ok", "n": len(rows), "issues": issues,
            "score": score, "grade": grade, "grade_label": label, "source": source,
            "components": {"completeness": round(comp, 1), "timeliness": round(time_c, 1),
                           "consistency": round(cons, 1), "reliability": round(rel, 1)},
            "completeness": round(completeness, 3)}
