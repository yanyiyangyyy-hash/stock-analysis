# -*- coding: utf-8 -*-
"""阶段8 本地通知发件箱（仅演练，不发送任何外部消息）。

阶段8 不接入真实的外部通知渠道（邮件/IM/Webhook）。
Notifier.emit 只把通知写入独立状态库的 outbox 表，供人工查看与审计。
若配置了 dry_run 以外的模式，显式报错而不是静默发送。
"""
import time


class Notifier:
    def __init__(self, ctx):
        self.ctx = ctx
        auto = (ctx.config or {}).get("automation") or {}
        self.cfg = auto.get("notify") or {}

    @property
    def mode(self):
        return str(self.cfg.get("mode") or "dry_run").strip().lower().replace("-", "_")

    def emit(self, kind, title, body="", severity="warning", payload=None,
             dedupe_key=None, ts=None):
        """写入本地发件箱；重复 dedupe_key 不会重复入箱。"""
        if not self.cfg.get("enabled", True):
            return {"status": "disabled", "dedupe_key": dedupe_key}
        mode = self.mode
        if mode not in ("dry_run", "file"):
            raise ValueError(
                f"通知模式 {self.cfg.get('mode')!r} 未授权：阶段8仅支持 dry_run 本地演练")
        inserted = self.ctx.store.outbox_add(
            ts=ts or time.strftime("%Y-%m-%d %H:%M:%S"), kind=str(kind),
            severity=str(severity), title=str(title), body=str(body or ""),
            channel="dry_run", status="dry_run",
            dedupe_key=str(dedupe_key) if dedupe_key else None, payload=payload)
        return {"status": "queued" if inserted else "duplicate",
                "dedupe_key": dedupe_key}
