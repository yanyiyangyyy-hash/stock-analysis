# -*- coding: utf-8 -*-
"""阶段8 定时表达式与运行键。

仅计算「是否到期」与幂等运行键，不安装任何系统级定时器。
交易日仅按周一至周五近似（法定节假日由任务本身对缺失数据的处理兜底）。
"""
from datetime import datetime

WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_now(value=None):
    """解析 --now：支持 ISO 日期时间与 'YYYY-MM-DD HH:MM[:SS]'。"""
    if value is None:
        return datetime.now()
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    raise ValueError(f"无法解析时间: {value!r}（示例：2026-12-16T16:30 或 2026-12-16 16:30）")


def parse_days(value):
    """解析 days：'mon-fri' / 'mon,wed,fri' / ['mon', ...] / 'daily'。"""
    if value is None or value == "":
        return set(range(7))
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("daily", "everyday", "all"):
            return set(range(7))
        tokens = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = [x.strip() for x in part.split("-", 1)]
                if a not in WEEKDAYS or b not in WEEKDAYS:
                    raise ValueError(f"无法识别星期: {part!r}")
                start, end = WEEKDAYS[a], WEEKDAYS[b]
                if start <= end:
                    tokens.extend(range(start, end + 1))
                else:
                    tokens.extend(list(range(start, 7)) + list(range(0, end + 1)))
            else:
                if part not in WEEKDAYS:
                    raise ValueError(f"无法识别星期: {part!r}")
                tokens.append(WEEKDAYS[part])
        if not tokens:
            raise ValueError(f"空的 days 配置: {value!r}")
        return set(tokens)
    if isinstance(value, (list, tuple, set)):
        out = set()
        for item in value:
            if isinstance(item, int):
                if not 0 <= item <= 6:
                    raise ValueError(f"星期越界: {item}")
                out.add(item)
            else:
                if str(item).lower() not in WEEKDAYS:
                    raise ValueError(f"无法识别星期: {item!r}")
                out.add(WEEKDAYS[str(item).lower()])
        return out
    raise ValueError(f"无法识别 days 配置: {value!r}")


def parse_at(value):
    """解析 'HH:MM' 为 (hour, minute)。"""
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"无法识别时间点: {value!r}（应为 HH:MM）")
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"无法识别时间点: {value!r}（应为 HH:MM）") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间点越界: {value!r}")
    return hour, minute


def schedule_info(task_cfg, now):
    """返回 {due, run_key, schedule, reason}。

    - interval_minutes：每个时间桶一个运行键，桶内重复 tick 自动判重；
    - at + days：当日到点后到期，运行键为日期；缺省 days 为每天。
    """
    now = parse_now(now)
    task_cfg = task_cfg or {}
    interval = task_cfg.get("interval_minutes")
    if interval is not None:
        try:
            interval = int(interval)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"interval_minutes 非整数: {interval!r}") from exc
        if interval <= 0:
            raise ValueError("interval_minutes 必须为正整数")
        bucket = int(now.timestamp() // (interval * 60))
        return {"due": True, "run_key": f"interval-{bucket}",
                "schedule": f"每 {interval} 分钟", "reason": "interval"}
    at = task_cfg.get("at")
    if not at:
        return {"due": False, "run_key": None, "schedule": "未配置", "reason": "not_configured"}
    hour, minute = parse_at(at)
    days = parse_days(task_cfg.get("days"))
    trading_only = bool(task_cfg.get("trading_day_only", False))
    if now.weekday() not in days:
        reason = "not_scheduled_day"
    elif trading_only and now.weekday() >= 5:
        reason = "not_trading_day"
    elif (now.hour, now.minute) < (hour, minute):
        reason = "before_time"
    else:
        reason = "due"
    return {
        "due": reason == "due",
        "run_key": now.date().isoformat(),
        "schedule": f"days={task_cfg.get('days') or 'daily'} at={hour:02d}:{minute:02d}",
        "reason": reason,
    }


def cron_template(platform, project_root, python_exe="python3"):
    """生成 crontab / launchd 模板文本；仅打印，不安装任何系统级定时器。"""
    root = str(project_root).rstrip("/")
    cron = (
        "# Stock-Analysis 2.0 阶段8 · crontab 模板（仅模板，本程序不会安装）\n"
        "# 启用前：1) 在 config.json 中设置 automation.enabled=true 并按需启用 tasks.*\n"
        "#        2) 与用户确认后再手工执行 crontab -e 粘贴本行\n"
        "# 每 5 分钟 tick 一次，任务按各自 at/interval 到期判断，重复执行由状态库保护\n"
        f"*/5 15-17 * * 1-5 cd \"{root}\" && mkdir -p logs/automation && "
        f"{python_exe} desk.py automate tick >> logs/automation/cron.log 2>&1\n"
    )
    plist = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
        "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
        "<plist version=\"1.0\">\n"
        "<dict>\n"
        "  <key>Label</key><string>com.stock-analysis.automation.tick</string>\n"
        "  <key>ProgramArguments</key>\n"
        "  <array>\n"
        f"    <string>{python_exe}</string>\n"
        f"    <string>{root}/desk.py</string>\n"
        "    <string>automate</string>\n"
        "    <string>tick</string>\n"
        "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{root}</string>\n"
        "  <key>StartInterval</key><integer>300</integer>\n"
        f"  <key>StandardOutPath</key><string>{root}/logs/automation/launchd.log</string>\n"
        f"  <key>StandardErrorPath</key><string>{root}/logs/automation/launchd.log</string>\n"
        "  <key>RunAtLoad</key><false/>\n"
        "</dict>\n"
        "</plist>\n"
    )
    platform = str(platform or "all").lower()
    if platform == "cron":
        return cron
    if platform == "launchd":
        return plist
    if platform == "all":
        return ("# ===== crontab 模板 =====\n" + cron
                + "\n# ===== launchd 模板（保存为 "
                  "~/Library/LaunchAgents/com.stock-analysis.automation.tick.plist）=====\n"
                + plist)
    raise ValueError(f"未知 platform: {platform!r}（可选 cron / launchd / all）")
