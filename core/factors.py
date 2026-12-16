#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五维因子体系（第三阶段）。

因子定义（每项均写明公式 / 数据来源 / 计算周期 / 信号方向 / 缺失处理 / 标准化）：

| 维度 | 因子 | 公式（正向=偏多） | 来源 | 周期 | 缺失处理 |
| --- | --- | --- | --- | --- | --- |
| 趋势 | trend | (MA20-MA60)/MA60*100 | 日K收盘 | 20/60日 | 不计分，权重在可用因子间等分 |
| 动量 | momentum | ROC20 = close/close[-20]-1 (%) | 日K收盘 | 20日 | 同上 |
| 成交量 | volume | (OBV[t]-OBV[t-20]) / Σvol[t-19..t] * 100 | 日Kclose+vol | 20日 | 同上 |
| 资金 | fund | Σ5日主力净流入 / Σ5日成交额 * 100 (%) | 东财 fflow + 日K成交额 | 5日 | fflow 不足 5 日→缺失 |
| 风险 | risk | -(HV20年化% + 0.5*|近60日最大回撤%|) | 日K收盘 | 20/60日 | 同上 |

标准化：时序 Z 分，窗口默认 60 个交易日（资金因子受数据源限制窗口 10、
最小样本 5，其余最小样本 20）：Z=(x_t-mean)/pstdev，缩尾 ±3。
综合分 S = Σ w_i * Z_i；初期等权（可用因子间均分），未做任何动态权重；
权重仅允许在通过历史验证后调整（当前未启用）。资金因子历史样本短，
其 Z 分噪声大，报告中会标注。
缺失：缺失因子不参与打分，权重在可用因子间重新均分，并给出覆盖度；
不会把缺失值填成 0。
"""
import statistics

from . import indicators as ind

FACTOR_DEFS = {
    "trend": {
        "name": "趋势", "formula": "(MA20-MA60)/MA60*100", "source": "日K收盘价",
        "period": "MA20 / MA60（60日）", "direction": "正向（MA20在MA60上方为正）",
        "missing": "收盘不足60根→缺失；不计分，权重在可用因子间均分",
    },
    "momentum": {
        "name": "动量", "formula": "ROC20=(close_t/close_t-20 - 1)*100",
        "source": "日K收盘价", "period": "20日", "direction": "正向（20日涨幅越高越强）",
        "missing": "不足21根→缺失；不计分，权重均分",
    },
    "volume": {
        "name": "成交量", "formula": "(OBV_t - OBV_t-20)/Σvol[t-19..t]*100",
        "source": "日K收盘价 + 成交量", "period": "20日",
        "direction": "正向（资金累积型放量）",
        "missing": "成交量缺失或20日量不足→缺失；不计分，权重均分",
    },
    "fund": {
        "name": "资金", "formula": "Σ5日主力净流入/Σ5日成交额*100",
        "source": "东财资金流(fflow) + 日K成交额", "period": "5日",
        "direction": "正向（主力净流入占比越高越强）",
        "missing": "fflow<5个交易日或成交额缺失→缺失；不计分，权重均分",
    },
    "risk": {
        "name": "风险", "formula": "-(HV20年化% + 0.5*|近60日最大回撤%|)",
        "source": "日K收盘价", "period": "20 / 60日",
        "direction": "正向（值越高=波动/回撤越小）",
        "missing": "波动率或回撤不可算→缺失；不计分，权重均分",
    },
}

DEFAULT_WEIGHTS = {k: 0.2 for k in FACTOR_DEFS}
FUND_Z_WINDOW = 10
FUND_MIN_OBS = 5


def _valid_rows(kline):
    rows = [k for k in (kline or [])
            if all(k.get(x) is not None for x in ("open", "high", "low", "close"))]
    rows.sort(key=lambda r: r.get("date") or "")
    return rows


def _obv_slope(rows, window=20):
    obv = ind.obv(rows)
    out = [None] * len(rows)
    for i in range(window, len(rows)):
        vols = [r.get("vol") for r in rows[i - window + 1:i + 1]]
        if any(v is None for v in vols) or obv[i] is None or obv[i - window] is None:
            continue
        s = sum(vols)
        out[i] = (obv[i] - obv[i - window]) / s * 100 if s > 0 else None
    return out


def _fund_series(rows, fflow):
    ff = sorted([x for x in (fflow or [])
                 if x.get("date") and x.get("main") is not None],
                key=lambda x: x["date"])
    amt_map = {r.get("date"): r.get("amount") for r in rows}
    out = [None] * len(rows)
    if len(ff) < 5:
        return out
    for i, r in enumerate(rows):
        d = r.get("date")
        j = max((k for k, x in enumerate(ff) if x["date"] <= d), default=None)
        if j is None or j < 4:
            continue
        seg = ff[j - 4:j + 1]
        amts = [amt_map.get(x["date"]) for x in seg]
        if any(a is None for a in amts):
            continue
        sa = sum(amts)
        if sa <= 0:
            continue
        out[i] = sum(x["main"] for x in seg) / sa * 100
    return out


def _risk_series(closes):
    hv = ind.hist_vol(closes, 20)
    out = [None] * len(closes)
    for i in range(len(closes)):
        mdd = ind.max_drawdown(closes[max(0, i - 59):i + 1]) if i >= 59 else None
        if hv[i] is None or mdd is None:
            continue
        out[i] = -(hv[i] + 0.5 * abs(mdd["max_dd_pct"]))
    return out


def factor_series(kline, fflow=None):
    """计算五个因子的原始时序（与 K 线等长；不可算位置为 None）。"""
    rows = _valid_rows(kline)
    closes = [r["close"] for r in rows]
    ma20, ma60 = ind.sma(closes, 20), ind.sma(closes, 60)
    return {
        "trend": [None if a is None or b in (None, 0) else (a / b - 1) * 100
                  for a, b in zip(ma20, ma60)],
        "momentum": ind.roc(closes, 20),
        "volume": _obv_slope(rows),
        "fund": _fund_series(rows, fflow),
        "risk": _risk_series(closes),
    }


def _z_last(series, window, min_obs, clip=3.0):
    seg = series[-window:]
    vals = [v for v in seg if v is not None]
    if len(vals) < min_obs or series[-1] is None:
        return None, {"n": len(vals), "reason": f"样本不足（{len(vals)}<{min_obs}）"}
    mu = statistics.mean(vals)
    sd = statistics.pstdev(vals)
    if sd == 0:
        return None, {"n": len(vals), "mean": mu, "sd": sd, "reason": "标准差为0"}
    z = (series[-1] - mu) / sd
    z = max(-clip, min(clip, z))
    return z, {"n": len(vals), "mean": mu, "sd": sd, "last": series[-1]}


def _pearson(xs, ys):
    pairs = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
    if len(pairs) < 10:
        return None
    mx = statistics.mean(p[0] for p in pairs)
    my = statistics.mean(p[1] for p in pairs)
    cov = sum((a - mx) * (b - my) for a, b in pairs)
    sx = sum((a - mx) ** 2 for a, b in pairs) ** 0.5
    sy = sum((b - my) ** 2 for a, b in pairs) ** 0.5
    if not sx or not sy:
        return None
    return cov / (sx * sy)


def compute(kline, fflow=None, label="", z_window=60, min_obs=20):
    """计算最新一日的五维因子 Z 分与综合分（等权）。

    返回 dict：score/coverage/factors{...}/corr/high_corr/method。
    数据不足时 score=None，factors 中逐项标注 available=False。
    """
    rows = _valid_rows(kline)
    series = factor_series(rows, fflow)
    facs = {}
    zs = {}
    missing = []
    for key, meta in FACTOR_DEFS.items():
        win = FUND_Z_WINDOW if key == "fund" else z_window
        mo = FUND_MIN_OBS if key == "fund" else min_obs
        z, info = _z_last(series[key], win, mo)
        zs[key] = z
        available = z is not None
        if not available:
            missing.append({"factor": key, "name": meta["name"],
                            "reason": info.get("reason") or "缺失"})
        facs[key] = dict(meta, raw=series[key][-1] if rows else None, z=z,
                         available=available, sample=info,
                         window=win, min_obs=mo,
                         standardization="Z=(x-mean)/pstdev(最近窗口)；缩尾±3")
    avail = [k for k in FACTOR_DEFS if zs[k] is not None]
    weight = 1.0 / len(avail) if avail else 0.0
    score = None
    for k in FACTOR_DEFS:
        z = zs[k]
        w = weight if z is not None else 0.0
        facs[k]["weight"] = w
        facs[k]["contribution"] = (w * z) if z is not None else None
    if avail:
        score = sum(facs[k]["contribution"] for k in avail)
    corr = []
    keys = list(FACTOR_DEFS)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            r = _pearson(series[keys[i]], series[keys[j]])
            if r is not None:
                corr.append({"a": keys[i], "b": keys[j], "r": round(r, 3)})
    high_corr = [c for c in corr if abs(c["r"]) >= 0.8]
    return {
        "label": label,
        "asof": rows[-1].get("date") if rows else None,
        "n_rows": len(rows),
        "score": score,
        "coverage": {"available": len(avail), "total": len(FACTOR_DEFS),
                     "missing": missing},
        "factors": facs,
        "corr": corr,
        "high_corr": high_corr,
        "weights": DEFAULT_WEIGHTS,
        "method": ("S=Σw_i*Z_i；五个维度等权（可用因子均分，缺失不补0）；"
                   "Z 为时序 Z 分（趋势/动量/成交量/风险窗口60、最小样本20；"
                   "资金窗口10、最小样本5）并缩尾±3；动态权重未经历史验证，未启用。"),
        "z_window": z_window, "min_obs": min_obs,
    }
