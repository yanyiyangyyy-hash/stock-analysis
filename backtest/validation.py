#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段4 · 样本外验证与 Walk-forward Validation。

原则：
- 参数选择只使用训练集/验证集；
- 最终测试集不参与参数优化；
- 每个验证区间的回测只在该测试区间内计绩效（信号仍可用此前历史做预热）。
"""
from .engine import BacktestConfig, run_backtest, _ensure_bars


def _range(seg):
    if not seg:
        return {"start": None, "end": None, "n_bars": 0}
    return {"start": seg[0].date, "end": seg[-1].date, "n_bars": len(seg)}


def time_series_split(bars, train_ratio=0.6, validation_ratio=0.2):
    """按时间顺序切分训练集/验证集/测试集。"""
    bars, _ = _ensure_bars(bars)
    if not bars:
        raise ValueError("没有可用 K 线")
    train_ratio = float(train_ratio)
    validation_ratio = float(validation_ratio)
    if train_ratio <= 0 or validation_ratio < 0 or train_ratio + validation_ratio >= 1:
        raise ValueError("比例非法：需 train>0, validation>=0, train+validation<1")
    n = len(bars)
    n_train = int(n * train_ratio)
    n_val = int(round(n * validation_ratio))
    if n_train <= 0 or n_val < 0 or n_train + n_val >= n:
        raise ValueError("样本数量不足，无法切分训练/验证/测试")
    train = bars[:n_train]
    validation = bars[n_train:n_train + n_val]
    test = bars[n_train + n_val:]
    if not test:
        raise ValueError("测试集为空")
    return {
        "train": train,
        "validation": validation,
        "test": test,
        "ranges": {
            "train": _range(train),
            "validation": _range(validation),
            "test": _range(test),
        },
        "counts": {"train": len(train), "validation": len(validation), "test": len(test)},
    }


def walk_forward_splits(bars, train_size, test_size, validation_size=0,
                        step_size=None, expanding=False):
    """滚动 Walk-forward 切分。

    expanding=False: 训练窗口固定长度，逐折向前滑动；
    expanding=True:  训练窗口从起点逐步扩张。
    """
    bars, _ = _ensure_bars(bars)
    train_size = int(train_size)
    test_size = int(test_size)
    validation_size = int(validation_size)
    if train_size <= 0 or test_size <= 0 or validation_size < 0:
        raise ValueError("train_size/test_size 必须为正，validation_size 不能为负")
    step_size = int(step_size) if step_size is not None else test_size
    if step_size <= 0:
        raise ValueError("step_size 必须为正")
    folds = []
    start = train_size
    n = len(bars)
    while True:
        val_end = start + validation_size
        test_end = val_end + test_size
        if test_end > n:
            break
        if expanding:
            train = bars[:start]
            train_start = 0
        else:
            train = bars[start - train_size:start]
            train_start = start - train_size
        validation = bars[start:val_end]
        test = bars[val_end:test_end]
        folds.append({
            "fold": len(folds) + 1,
            "train": train,
            "validation": validation,
            "test": test,
            "ranges": {
                "train": {"start": bars[train_start].date, "end": bars[start - 1].date,
                          "n_bars": len(train)},
                "validation": _range(validation),
                "test": _range(test),
            },
        })
        start += step_size
    if not folds:
        raise ValueError("样本数量不足，无法构造任何 Walk-forward 折")
    return folds


def select_parameters(strategy_factory, param_grid, train_bars, validation_bars,
                      instrument=None, config=None, benchmark_bars=None,
                      calendar=None, metric="sharpe", metric_fn=None):
    """只在 train+validation 上选参。

    metric_fn(metrics, params) -> 可比较数值；为空则按 metrics[metric]。
    返回 best_params / best_metrics / best_score / records。
    """
    train_bars, _ = _ensure_bars(train_bars)
    validation_bars, _ = _ensure_bars(validation_bars)
    if not train_bars or not validation_bars:
        raise ValueError("参数选择需要非空的训练集和验证集")
    param_grid = list(param_grid or [])
    if not param_grid:
        raise ValueError("param_grid 不能为空")
    combined = list(train_bars) + list(validation_bars)
    start = validation_bars[0].date
    end = validation_bars[-1].date
    records = []
    best = None
    for params in param_grid:
        if not isinstance(params, dict):
            raise ValueError("param_grid 的每个候选必须是 dict")
        strategy = strategy_factory(**params)
        result = run_backtest(
            combined, strategy, instrument=instrument, config=config,
            benchmark_bars=benchmark_bars, calendar=calendar,
            trade_start=start, trade_end=end,
        )
        score = metric_fn(result.metrics, params) if metric_fn else result.metrics.get(metric)
        rec = {"params": dict(params), "score": score, "metrics": result.metrics,
               "result": result}
        records.append(rec)
        if score is not None and (best is None or score > best["score"]):
            best = rec
    if best is None:
        raise ValueError("没有候选参数得到可用的验证指标")
    return {
        "best_params": dict(best["params"]),
        "best_metrics": best["metrics"],
        "best_score": best["score"],
        "records": records,
    }


def evaluate_time_series(bars, strategy_factory, instrument=None, config=None,
                         train_ratio=0.6, validation_ratio=0.2,
                         benchmark_bars=None, calendar=None):
    """固定训练/验证/测试切分的样本外评估。"""
    split = time_series_split(bars, train_ratio, validation_ratio)
    results = {}
    train = split["train"]
    validation = split["validation"]
    test = split["test"]
    results["train"] = run_backtest(
        train, strategy_factory(), instrument=instrument, config=config,
        benchmark_bars=benchmark_bars, calendar=calendar,
        trade_start=train[0].date, trade_end=train[-1].date,
    )
    if validation:
        history = train + validation
        results["validation"] = run_backtest(
            history, strategy_factory(), instrument=instrument, config=config,
            benchmark_bars=benchmark_bars, calendar=calendar,
            trade_start=validation[0].date, trade_end=validation[-1].date,
        )
    history = train + validation + test
    results["test"] = run_backtest(
        history, strategy_factory(), instrument=instrument, config=config,
        benchmark_bars=benchmark_bars, calendar=calendar,
        trade_start=test[0].date, trade_end=test[-1].date,
    )
    segments = []
    for name in ("train", "validation", "test"):
        if name not in results:
            continue
        segments.append({
            "name": name,
            "start": split["ranges"][name]["start"],
            "end": split["ranges"][name]["end"],
            "n_bars": split["ranges"][name]["n_bars"],
            "metrics": results[name].metrics,
        })
    return {
        "method": "time_series",
        "ratios": {"train": train_ratio, "validation": validation_ratio,
                   "test": max(0.0, 1.0 - train_ratio - validation_ratio)},
        "ranges": split["ranges"],
        "segments": segments,
        "results": results,
        "split": split,
    }


def _aggregate_test(results):
    returns = [r.metrics.get("total_return") for r in results
               if r.metrics.get("total_return") is not None]
    compound = None
    if returns:
        v = 1.0
        for r in returns:
            v *= (1.0 + r)
        compound = v - 1.0
    positive = sum(1 for r in returns if r > 0)
    return {
        "folds": len(results),
        "positive_folds": positive,
        "aggregate_test_return": compound,
    }


def evaluate_walk_forward(bars, strategy_factory, train_size, test_size,
                          validation_size=0, step_size=None, expanding=False,
                          instrument=None, config=None, benchmark_bars=None,
                          calendar=None, param_grid=None, metric="sharpe",
                          metric_fn=None):
    """滚动样本外评估；若提供 param_grid，则每折只用该折训练/验证选参。"""
    bars, _ = _ensure_bars(bars)
    folds = walk_forward_splits(
        bars, train_size=train_size, test_size=test_size,
        validation_size=validation_size, step_size=step_size, expanding=expanding,
    )
    records = []
    results = []
    for fold in folds:
        if param_grid:
            if not fold["validation"]:
                raise ValueError("使用 param_grid 时必须提供 validation 集")
            selection = select_parameters(
                strategy_factory, param_grid, fold["train"], fold["validation"],
                instrument=instrument, config=config, benchmark_bars=benchmark_bars,
                calendar=calendar, metric=metric, metric_fn=metric_fn,
            )
            params = selection["best_params"]
            strategy = strategy_factory(**params)
            selection_info = {"best_score": selection["best_score"],
                              "candidates": len(selection["records"])}
        else:
            params = {}
            strategy = strategy_factory()
            selection_info = None
        test = fold["test"]
        history = [b for b in bars if b.date <= test[-1].date]
        result = run_backtest(
            history, strategy, instrument=instrument, config=config,
            benchmark_bars=benchmark_bars, calendar=calendar,
            trade_start=test[0].date, trade_end=test[-1].date,
        )
        results.append(result)
        records.append({
            "fold": fold["fold"],
            "ranges": fold["ranges"],
            "params": params,
            "selection": selection_info,
            "metrics": result.metrics,
        })
    return {
        "method": "walk_forward",
        "config": {
            "train_size": int(train_size), "validation_size": int(validation_size),
            "test_size": int(test_size),
            "step_size": int(step_size) if step_size is not None else int(test_size),
            "expanding": bool(expanding),
        },
        "folds": records,
        "results": results,
        "aggregate": _aggregate_test(results),
    }


__all__ = [
    "time_series_split", "walk_forward_splits", "select_parameters",
    "evaluate_time_series", "evaluate_walk_forward",
]
