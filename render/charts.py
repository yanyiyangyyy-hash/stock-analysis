#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pillow 图表：K线+均线、涨跌分布、情绪仪表、板块RS条形、资金流柱状。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# 中文字体候选（macOS / Windows / Linux），都不存在时退回 PIL 默认字体
_FONT_CANDIDATES = [
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
_FONT_PATH = next((p for p in _FONT_CANDIDATES if Path(p).exists()), None)
UP_C = (212, 63, 63)      # 红涨
DOWN_C = (44, 160, 44)    # 绿跌
GRID_C = (222, 222, 222)
TXT_C = (60, 60, 60)
BAR_BG = (250, 250, 250)


def _font(size):
    if _FONT_PATH:
        return ImageFont.truetype(_FONT_PATH, size, index=0)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _draw_text(d, xy, s, size=13, fill=TXT_C, anchor=None):
    d.text(xy, str(s), font=_font(size), fill=fill, anchor=anchor)


def _axis_scale(lo, hi, width, pad=24, invert=False):
    """线性映射：值→像素。invert=True 时大值在上（纵轴价格用）。"""
    span = (hi - lo) or 1

    def f(v):
        t = (v - lo) / span
        return pad + ((1 - t) if invert else t) * (width - 2 * pad)
    return f


def _empty_image(path, title="", size=(920, 260)):
    """空输入占位图：保持调用方接口与产物文件，不抛异常。"""
    W, H = size
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    _draw_text(d, (40, 24), title, size=18, fill=(0, 0, 0))
    _draw_text(d, (W / 2, H / 2), "暂无数据", size=18, anchor="mm")
    img.save(path)
    return path


def kline_chart(kline, path, title="", ma=(5, 10, 20)):
    """K线收盘折线 + MA + 成交量柱。kline: [{date,open,close,high,low,vol}]。"""
    W, H = 920, 420
    if not kline:
        return _empty_image(path, title, (W, H))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    closes = [k["close"] for k in kline]
    lows = [k.get("low", k["close"]) for k in kline]
    highs = [k.get("high", k["close"]) for k in kline]
    vols = [k.get("vol") or 0 for k in kline]
    lo, hi = min(min(lows), min(closes)), max(max(highs), max(closes))
    span = hi - lo
    pad = span * 0.005 if span > 0 else max(abs(hi) * 0.01, 0.01)
    lo, hi = lo - pad, hi + pad
    n = len(kline)
    fx = _axis_scale(0, max(n - 1, 1), W, pad=30)
    fy = _axis_scale(lo, hi, H - 90, pad=14, invert=True)

    def x_of(i):
        return W / 2 if n == 1 else fx(i)

    # 网格
    for i in range(5):
        y = fy(lo + (hi - lo) * i / 4)
        d.line([(30, y), (W - 14, y)], fill=GRID_C, width=1)
    # 成交量
    vmax = max(vols) or 1
    for i, v in enumerate(vols):
        x = x_of(i)
        up = kline[i]["close"] >= kline[i]["open"]
        col = UP_C if up else DOWN_C
        bh = v / vmax * 70
        d.rectangle([x - 3, H - 18 - bh, x + 3, H - 18], fill=col)
    # 收盘价折线
    pts = [(x_of(i), fy(c)) for i, c in enumerate(closes)]
    if len(pts) >= 2:
        d.line(pts, fill=(30, 30, 30), width=2, joint="curve")
    else:
        d.ellipse([pts[0][0] - 3, pts[0][1] - 3, pts[0][0] + 3, pts[0][1] + 3],
                  fill=(30, 30, 30))
    # 均线
    ma_colors = {5: (237, 165, 40), 10: (70, 120, 220), 20: (150, 80, 200)}
    for m in ma:
        if m <= 0 or n < m:
            continue
        s = sum(closes[:m])
        vals = [None] * n
        vals[m - 1] = s / m
        for i in range(m, n):
            s += closes[i] - closes[i - m]
            vals[i] = s / m
        pts = [(x_of(i), fy(v)) for i, v in enumerate(vals) if v is not None]
        if len(pts) >= 2:
            d.line(pts, fill=ma_colors.get(m, TXT_C), width=1)
        elif pts:
            d.ellipse([pts[0][0] - 2, pts[0][1] - 2, pts[0][0] + 2, pts[0][1] + 2],
                      fill=ma_colors.get(m, TXT_C))
        d.text((W - 200 + m * 46, 20 + m * 14), f"MA{m}", font=_font(12),
               fill=ma_colors.get(m, TXT_C))
    # 轴标注
    d.text((70, 4), title, font=_font(16), fill=(0, 0, 0))
    d.text((30, H - 84), kline[0]["date"], font=_font(11))
    d.text((W - 100, H - 84), kline[-1]["date"], font=_font(11))
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        d.text((4, fy(v) - 6), f"{v:.3g}", font=_font(11), fill=(130, 130, 130))
    img.save(path)
    return path


def bucket_chart(buckets, path, title="涨跌分布"):
    """涨跌幅分布直方图。buckets: {桶标签: 家数}。"""
    W, H = 880, 340
    if not buckets:
        return _empty_image(path, title, (W, H))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    items = sorted(buckets.items())
    labels = [f"{k * 2:+d}%" if k != 0 else "0~2%" for k, _ in items]
    vals = [v for _, v in items]
    vmax = max(vals) or 1
    bw = (W - 80) / len(items)
    for i, v in enumerate(vals):
        bh = v / vmax * (H - 110)
        col = UP_C if items[i][0] >= 0 else DOWN_C
        x0 = 40 + i * bw + 3
        d.rectangle([x0, H - 50 - bh, x0 + bw - 6, H - 50], fill=col)
        _draw_text(d, (x0 + bw / 2, H - 34), labels[i], size=12, anchor="mm")
        _draw_text(d, (x0 + bw / 2, H - 60 - bh), str(v), size=11, anchor="mm")
    _draw_text(d, (40, 12), title, size=18, fill=(0, 0, 0))
    img.save(path)
    return path


def gauge_chart(score, path, title="市场情绪", label=""):
    """半圆仪表 0-100。"""
    import math
    W, H = 480, 300
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    cx, cy, r = W // 2, H - 60, 150
    for a in range(0, 181, 6):
        rad = math.radians(a)
        col = (224, 60, 60) if a < 60 else ((237, 165, 40) if a < 120 else (44, 160, 44))
        d.line([(cx + r * 0.82 * math.cos(rad), cy - r * 0.82 * math.sin(rad)),
                (cx + r * 0.92 * math.cos(rad), cy - r * 0.92 * math.sin(rad))],
               fill=col, width=4)
    rad = math.radians(min(max(score, 0), 100) * 1.8)
    d.line([(cx, cy), (cx + r * 0.72 * math.cos(rad), cy - r * 0.72 * math.sin(rad))],
           fill=(30, 30, 30), width=5)
    _draw_text(d, (cx, cy - 30), f"{score}", size=44, fill=(0, 0, 0), anchor="mm")
    _draw_text(d, (cx, cy + 16), label, size=15, anchor="mm")
    _draw_text(d, (cx, 14), title, size=18, fill=(0, 0, 0), anchor="mm")
    img.save(path)
    return path


def hbar_chart(rows, path, title="", key="pct", unit="%"):
    """水平条形图。rows: [{name, pct...}]。"""
    W, H = 880, 120 + 42 * len(rows)
    if not rows:
        return _empty_image(path, title, (W, 160))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    vals = [r[key] or 0 for r in rows]
    lo, hi = min(vals) - 0.3, max(vals) + 0.3
    span = (hi - lo) or 1
    f = _axis_scale(lo, hi, W - 300, pad=0)
    for i, r in enumerate(rows):
        y = 70 + i * 42
        v = r[key] or 0
        x = f(v)
        col = UP_C if v >= 0 else DOWN_C
        if v >= 0:
            d.rectangle([f(0), y, x, y + 18], fill=col)
        else:
            d.rectangle([x, y, f(0), y + 18], fill=col)
        _draw_text(d, (f(0) + 8, y + 9), r["name"], size=14, anchor="lm")
        _draw_text(d, (W - 120, y + 9), f"{v:+.2f}{unit}", size=13, anchor="lm")
    d.line([(f(0), 55), (f(0), 60 + 42 * len(rows))], fill=(120, 120, 120), width=1)
    _draw_text(d, (20, 12), title, size=18, fill=(0, 0, 0))
    img.save(path)
    return path


def flow_bar_chart(rows, path, title=""):
    """资金流柱状图。rows: [{date, main}]。"""
    W, H = 880, 320
    if not rows:
        return _empty_image(path, title, (W, H))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    vals = [r["main"] for r in rows]
    data_lo, data_hi = min(vals), max(vals)
    lo, hi = min(0, data_lo), max(0, data_hi)
    span = (hi - lo) or 1
    fx = _axis_scale(0, max(len(rows) - 1, 1), W, pad=30)
    n = len(rows)
    y_zero = 60 + (hi - 0) / span * (H - 130)
    for i, r in enumerate(rows):
        v = r["main"]
        col = UP_C if v >= 0 else DOWN_C
        x = W / 2 if n == 1 else fx(i)
        y_hi = 60 + (hi - max(v, 0)) / span * (H - 130)
        y_lo = 60 + (hi - min(v, 0)) / span * (H - 130)
        d.rectangle([x - 6, min(y_hi, y_lo), x + 6, max(y_hi, y_lo)], fill=col)
        if i % 3 == 0 or i == n - 1:
            _draw_text(d, (x, H - 40), r["date"][5:], size=11, anchor="mm")
    d.line([(30, y_zero), (W - 16, y_zero)], fill=GRID_C, width=1)
    _draw_text(d, (30, 10), title, size=18, fill=(0, 0, 0))
    _draw_text(d, (30, 36), f"区间: {data_lo:+.1f} ~ {data_hi:+.1f} 亿", size=12)
    img.save(path)
    return path


def ensure_dir(p):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    return p

def line_chart(path, series, title="", y_fmt="{:.0f}", hline=None, size=(1400, 700),
               subtitle="", dash=(), legend=True):
    """多序列折线对比图（归一化走势、回撤、相关性、估值走势通用）。

    series: [(name, dates, values, color)]，dates 与 values 等长，
            日期 "YYYY-MM-DD" 或 "YYYYMMDD" 均可，用于横轴刻度。
    hline:  [(y, text)] 参考线，如均值线。
    dash:   需要画成虚线的序列名集合。
    """
    W, H = size
    cleaned = []
    for item in (series or []):
        if not item or len(item) != 4:
            continue
        name, dates, vals, color = item
        vals = list(vals or [])
        if any(v is not None for v in vals):
            cleaned.append((name, dates or [], vals, color))
    allv = [v for _, _, vs, _ in cleaned for v in vs if v is not None]
    if not cleaned or not allv:
        return _empty_image(path, title, (W, H))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    L, R, T, B = 86, 70, 108, 132
    lo, hi = min(allv), max(allv)
    if hline:
        lo = min(lo, min(y for y, _ in hline))
        hi = max(hi, max(y for y, _ in hline))
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad

    def X(i, n):
        return L + i / max(n - 1, 1) * (W - L - R)

    def Y(v):
        return T + (hi - v) / (hi - lo) * (H - T - B)

    for k in range(5):
        v = lo + (hi - lo) * k / 4
        y = Y(v)
        d.line([(L, y), (W - R, y)], fill=GRID_C, width=1)
        d.text((10, y - 13), y_fmt.format(v), font=_font(24), fill=TXT_C)
    for v, txt in (hline or []):
        y = Y(v)
        d.line([(L, y), (W - R, y)], fill=(200, 120, 120), width=1)
        d.text((W - R - 4, y - 30), txt, font=_font(22), fill=(200, 120, 120), anchor="ra")

    n = max(len(vs) for _, _, vs, _ in cleaned)
    for name, dates, vals, color in cleaned:
        pts = [(X(i, n), Y(v)) for i, v in enumerate(vals) if v is not None]
        if not pts:
            continue
        if name in dash:
            for i in range(0, len(pts) - 1, 6):
                d.line([pts[i], pts[min(i + 3, len(pts) - 1)]], fill=color, width=3)
        elif len(pts) >= 2:
            d.line(pts, fill=color, width=3, joint="curve")
        d.ellipse([pts[-1][0] - 5, pts[-1][1] - 5, pts[-1][0] + 5, pts[-1][1] + 5],
                  fill=color)

    dates0 = next((dates for _, dates, _, _ in cleaned if dates), [])
    if dates0:
        n0 = len(dates0) - 1
        for frac in (0, 0.25, 0.5, 0.75, 1.0):
            i = int(frac * n0)
            x = X(i, n0 + 1)
            anchor = "la" if i == 0 else ("ra" if i == n0 else "ma")
            lab = str(dates0[i])
            lab = f"{lab[2:4]}-{lab[4:6]}-{lab[6:8]}" if len(lab) == 8 else lab[2:]
            d.text((x, H - B + 20), lab, font=_font(24), fill=TXT_C, anchor=anchor)

    d.text((L, 10), title, font=_font(36), fill=TXT_C)
    if subtitle:
        d.text((L, 56), subtitle, font=_font(22), fill=(120, 120, 120))

    if legend:
        lx, ly = L, H - 52
        for name, _, _, color in cleaned:
            tw = d.textlength(str(name), font=_font(22))
            d.line([(lx, ly + 12), (lx + 30, ly + 12)], fill=color, width=5)
            d.text((lx + 40, ly - 2), str(name), font=_font(22), fill=TXT_C)
            lx += tw + 84

    img.save(path)
    return path
