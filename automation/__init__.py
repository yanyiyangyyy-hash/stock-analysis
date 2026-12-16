# -*- coding: utf-8 -*-
"""阶段8 · 自动化与监控（本地可控、默认关闭、仅研究用途）。

模块：
- config     自动化默认配置与深度合并
- schedule   收盘后定时表达式、交易日近似与运行键
- store      独立 SQLite 状态库：执行历史、互斥锁、通知发件箱、回测任务
- runner     任务执行器：失败重试、日志、重复执行保护
- tasks      六类任务：行情更新/自选分析/健康检查/异常通知/报告生成/回测派发
- notify     本地通知发件箱（仅 dry-run，不发送任何外部消息）
- backtest_jobs  回测任务提交/队列/执行/取消

安全边界：
- 不包含任何真实交易、下单或券商接口；
- 不安装 crontab / launchd 等系统级定时器（仅提供模板，需用户明确确认后手工安装）；
- 通知只写本地发件箱，不发起网络请求。
"""
from .config import DEFAULT_AUTOMATION, load_config

__all__ = ["DEFAULT_AUTOMATION", "load_config"]
