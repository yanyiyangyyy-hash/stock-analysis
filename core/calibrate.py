"""W5 规则校准：以账本记录的决策时点信息与结算日结果回测规则。

口径（阶段5）：
- 只用 created<=as_of 的判断；结算日>as_of 的条目即使旧库已写 result 也按
  “尚未到期”处理，避免把未来信息带回过去。
- 记录级和规则级都输出六状态：未触发、已触发且正确、已触发且错误、
  尚未到期、数据缺失、无法判断。方向准确率只使用已触发且正确/错误，分母
  包含错判；中性、平盘、未到期、缺数据不参与方向准确率。
- 规则正确性用实际价格方向判断：cond（条件支持）需要上涨，refute（反证）
  需要下跌，不再用规则方向是否与 stance 标签一致来代替验证。
- 方向样本/规则样本的 accuracy=correct/(correct+wrong)，没有样本时为 None，
  不使用无样本支撑的确定性概率。
- 低样本贝叶斯收缩：先验 Beta(4,4)（均值0.5，等效样本量8），二项似然，
  后验 Beta(4+correct, 4+wrong)；收缩均值=(correct+4)/(n+8)，建议权重
  clip(1+2*(shrunk-0.5), 0.5, 2.0)。n<8 标记低样本；n=0 不给建议权重。
- 市场状态按决策时点记录的 regime 分组；旧数据缺失归“未知”。
- 账本中旧的 hit/miss/对/错/无参考价/中性 与旧 stance 偏多/偏空 均兼容读取，
  不修改历史原始记录。旧账本直接由 calibrate 规范到同一枚举参与校准。
"""
import json
import time

from core.data import ledger_result

STATE_LABELS = {
    "not_triggered": "未触发",
    "hit": "已触发且正确",
    "miss": "已触发且错误",
    "pending": "尚未到期",
    "data_missing": "数据缺失",
    "undetermined": "无法判断",
}
STATE_ORDER = ("not_triggered", "hit", "miss", "pending", "data_missing", "undetermined")
STANCE_MAP = {
    "偏多": "看多", "看多": "看多",
    "偏空": "看空", "看空": "看空",
    "中性": "中性",
}
PRIOR_ALPHA = 4.0
PRIOR_BETA = 4.0
PRIOR_N = 8.0
_LEGACY_VALUES = {"对", "错", "中性", "无参考价"}
_LEGACY_STANCES = {"偏多", "偏空"}
_EPS = 1e-9


def _parse_rules(raw):
    """rules 存为 [{name, side, ...}]；返回 {name: side|None}，坏 JSON 不抛错。"""
    try:
        items = json.loads(raw or "[]")
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        side = item.get("side")
        out[str(item["name"])] = side if side in ("cond", "refute") else None
    return out


def _compute_pct(row):
    """优先用参考价与结算价重算收益率；旧数据回退 ret_pct，不把缺价当0。"""
    ref = row.get("ref_price")
    settle = row.get("settle_price")
    if ref not in (None, 0) and settle is not None:
        try:
            return (float(settle) / float(ref) - 1) * 100
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    if row.get("ret_pct") is not None:
        try:
            return float(row["ret_pct"])
        except (TypeError, ValueError):
            pass
    return None


def _classify(row, as_of):
    """把一个账本行归入六状态，并返回规则判断所需的实际涨跌方向。"""
    raw = row.get("result")
    canon = ledger_result(raw)
    stance_raw = str(row.get("stance") or "").strip()
    stance = STANCE_MAP.get(stance_raw, stance_raw)
    directional = stance in ("看多", "看空")
    status = str(row.get("status") or "")
    settle_date = str(row.get("settle_date") or "")[:10]
    settle_state = str(row.get("settle_state") or "")
    pct = _compute_pct(row)
    rules = _parse_rules(row.get("rules"))
    regime = str(row.get("regime") or "").strip() or "未知"
    legacy = (str(raw or "") in _LEGACY_VALUES or stance_raw in _LEGACY_STANCES
              or not settle_state)
    state = "not_triggered"
    direction = 0

    if not directional:
        state = "not_triggered"
    elif settle_date and settle_date > as_of:
        state = "pending"
    elif status != "settled":
        state = "data_missing" if (settle_date and settle_date <= as_of) else "pending"
    elif settle_state == "data_missing" or canon == "data_missing":
        state = "data_missing"
    elif canon in ("neutral", "flat", "undetermined"):
        state = "undetermined"
    elif canon in ("hit", "miss"):
        if pct is not None:
            if abs(pct) <= _EPS:
                state = "undetermined"
            else:
                up = pct > 0
                state = "hit" if ((stance == "看多" and up)
                                  or (stance == "看空" and not up)) else "miss"
        else:
            # 旧账本没有结算价时保留旧 hit/miss；不伪造一个收益率。
            state = canon
    else:
        state = "data_missing"

    if state in ("hit", "miss"):
        if pct is not None and abs(pct) > _EPS:
            direction = 1 if pct > 0 else -1
        elif canon == "hit":
            direction = 1 if stance == "看多" else -1
        elif canon == "miss":
            direction = -1 if stance == "看多" else 1
    elif pct is not None:
        direction = 1 if pct > _EPS else (-1 if pct < -_EPS else 0)

    return {
        "state": state,
        "pct": pct,
        "direction": direction,
        "rules": rules,
        "regime": regime,
        "legacy": legacy,
    }


def _summarize(records, known_rules):
    """汇总记录级与规则级的六状态、准确率和贝叶斯收缩权重。"""
    states = {k: 0 for k in STATE_ORDER}
    rule_states = {name: {k: 0 for k in STATE_ORDER} for name in known_rules}
    for rec in records:
        states[rec["state"]] += 1
        row_state = rec["state"]
        for name in known_rules:
            if name not in rec["rules"]:
                st = "not_triggered"
            elif row_state in ("not_triggered", "pending", "data_missing",
                               "undetermined"):
                st = row_state
            elif row_state in ("hit", "miss"):
                side = rec["rules"].get(name)
                if side not in ("cond", "refute") or rec["direction"] not in (-1, 1):
                    st = "undetermined"
                else:
                    correct = ((side == "cond" and rec["direction"] > 0)
                               or (side == "refute" and rec["direction"] < 0))
                    st = "hit" if correct else "miss"
            else:
                st = "undetermined"
            rule_states[name][st] += 1

    rows = states["hit"] + states["miss"]
    per_rule = {}
    suggested = {}
    low_sample = []
    for name in known_rules:
        st = rule_states[name]
        n = st["hit"] + st["miss"]
        correct = st["hit"]
        wrong = st["miss"]
        acc = correct / n if n else None
        shrunk = (correct + PRIOR_ALPHA) / (n + PRIOR_N)
        weight = max(0.5, min(2.0, 1.0 + (shrunk - 0.5) * 2))
        per_rule[name] = {
            "n": n,
            "correct": correct,
            "wrong": wrong,
            "accuracy": round(acc, 3) if acc is not None else None,
            "shrunk": round(shrunk, 3),
            "weight": round(weight, 3),
            "states": st,
        }
        if n > 0:
            suggested[name] = round(weight, 3)
        if n < PRIOR_N:
            low_sample.append(name)
    applicable = {name: w for name, w in suggested.items()
                  if name not in low_sample}
    return {
        "rows": rows,
        "hit_rate": round(states["hit"] / rows, 3) if rows else None,
        "states": states,
        "per_rule": per_rule,
        "suggested_weights": suggested,
        "applicable_weights": applicable,
        "low_sample": low_sample,
    }


def calibrate(conn, min_ts=None, as_of=None):
    """用账本校准规则；返回方向样本、六状态、规则表和按市场状态分组。"""
    cutoff = str(as_of).strip()[:10] if as_of else time.strftime("%Y-%m-%d")
    lower = str(min_ts).strip() if min_ts else None
    cols = [d[0] for d in conn.execute("SELECT * FROM ledger LIMIT 1").description]
    raw_rows = conn.execute("SELECT * FROM ledger ORDER BY id").fetchall()
    records = []
    for raw in raw_rows:
        row = dict(zip(cols, raw))
        created = str(row.get("created") or "")
        if not created or created[:10] > cutoff:
            continue
        if lower:
            if len(lower) == 10:
                if created[:10] < lower:
                    continue
            elif created < lower:
                continue
        records.append(_classify(row, cutoff))

    known_rules = sorted({name for rec in records for name in rec["rules"]})
    out = _summarize(records, known_rules)
    by_regime = {}
    for regime in sorted({rec["regime"] for rec in records}):
        part = _summarize([rec for rec in records if rec["regime"] == regime],
                          known_rules)
        by_regime[regime] = part
    out.update({
        "as_of": cutoff,
        "min_ts": lower,
        "legacy_rows": sum(1 for rec in records if rec["legacy"]),
        "total": len(records),
        "by_regime": by_regime,
        "prior": {"alpha": PRIOR_ALPHA, "beta": PRIOR_BETA, "n0": PRIOR_N},
    })
    return out


def render_table(out):
    """打印校准表；返回 suggested_weights。"""
    print(f"方向性已结算样本 {out['rows']} 条，整体命中率 "
          f"{out['hit_rate'] if out['hit_rate'] is not None else 'N/A'}"
          f"（截止 {out.get('as_of')}）")
    states = out.get("states") or {}
    if states:
        print("六状态：" + " / ".join(
            f"{STATE_LABELS.get(k, k)} {states.get(k, 0)}" for k in STATE_ORDER))
    else:
        print("六状态：N/A")
    print("-" * 86)
    print(f"{'规则':<12}{'样本':>6}{'正确':>6}{'错误':>6}"
          f"{'准确率':>9}{'收缩后':>9}{'建议权重':>10}")
    print("-" * 86)
    for name, d in sorted(out["per_rule"].items(), key=lambda kv: -kv[1]["n"]):
        flag = " ⚠低样本" if name in out["low_sample"] else ""
        acc = d.get("accuracy")
        acc_s = f"{acc:.3f}" if acc is not None else "N/A"
        print(f"{name:<12}{d['n']:>6}{d.get('correct', 0):>6}"
              f"{d.get('wrong', 0):>6}{acc_s:>9}"
              f"{d['shrunk']:>9.3f}{d['weight']:>10.3f}{flag}")
    print("-" * 86)
    if not out["per_rule"]:
        print("暂无带规则明细的样本，保持默认权重（全部 1.0）。")
    regimes = out.get("by_regime") or {}
    if regimes:
        print("按决策时点市场状态：")
        for name, part in sorted(regimes.items()):
            print(f"  {name}: 方向样本 {part['rows']}，命中率 "
                  f"{part['hit_rate'] if part['hit_rate'] is not None else 'N/A'}")
    return out["suggested_weights"]
