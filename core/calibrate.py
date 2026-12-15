"""W5 规则校准：用已结算账本回测每条规则的真实命中率，
低样本贝叶斯收缩（prior=0.5, n0=8），输出建议 rule_weights。"""
import json


def calibrate(conn, min_ts=None):
    """返回 {
      rows, hit_rate, per_rule: {name: {n, correct, accuracy, shrunk, weight}},
      suggested_weights, low_sample: [names]
    }
    结果口径：ledger.status='settled' 且 result='hit' 且 stance=看多 → +1；
    stance=看空 → -1；result='miss' 记 0（不计入规则统计）。"""
    rows = conn.execute(
        "SELECT stance, result, rules FROM ledger WHERE status='settled' AND rules IS NOT NULL"
    ).fetchall()
    res = {}
    tot = 0
    hit_tot = 0
    for stance, result, rules in rows:
        if result != "hit":
            continue
        sgn = 1 if stance == "看多" else -1
        tot += 1
        hit_tot += 1
        try:
            rl = json.loads(rules or "[]")
        except Exception:
            continue
        for r in rl:
            if not isinstance(r, dict) or not r.get("name"):
                continue
            d = res.setdefault(r["name"], {"n": 0, "correct": 0})
            d["n"] += 1
            want = 1 if r.get("side") == "cond" else -1
            if sgn == want:
                d["correct"] += 1
    N0 = 8
    per_rule = {}
    suggested = {}
    low_sample = []
    for name, d in res.items():
        n = d["n"]
        acc = d["correct"] / n if n else 0.5
        shrunk = (d["correct"] + 0.5 * N0) / (n + N0)
        w = max(0.5, min(2.0, 1.0 + (shrunk - 0.5) * 2))
        per_rule[name] = {"n": n, "correct": d["correct"],
                          "accuracy": round(acc, 3), "shrunk": round(shrunk, 3),
                          "weight": round(w, 3)}
        if n > 0:
            suggested[name] = round(w, 3)
        if n < N0:
            low_sample.append(name)
    return {
        "rows": tot,
        "hit_rate": round(hit_tot / tot, 3) if tot else None,
        "per_rule": per_rule,
        "suggested_weights": suggested,
        "low_sample": low_sample,
    }


def render_table(out):
    """打印校准表；返回 suggested_weights。"""
    print(f"已结算命中样本 {out['rows']} 条，整体命中率 "
          f"{out['hit_rate'] if out['hit_rate'] is not None else 'N/A'}")
    print("-" * 76)
    print(f"{'规则':<12}{'样本':>6}{'命中':>6}{'准确率':>9}{'收缩后':>9}{'建议权重':>10}")
    print("-" * 76)
    for name, d in sorted(out["per_rule"].items(), key=lambda kv: -kv[1]["n"]):
        flag = " ⚠低样本" if name in out["low_sample"] else ""
        print(f"{name:<12}{d['n']:>6}{d['correct']:>6}{d['accuracy']:>9.3f}"
              f"{d['shrunk']:>9.3f}{d['weight']:>10.3f}{flag}")
    print("-" * 76)
    if not out["per_rule"]:
        print("暂无带规则明细的已结算样本，保持默认权重（全部 1.0）。")
    return out["suggested_weights"]
