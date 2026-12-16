#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段7：本地可视化研究台。

- `web.service.WebService`： Web 只读/配置服务层，所有分析调用 core 与 backtest。
- `web.server`： 标准库 ThreadingHTTPServer + 单页静态资源，无第三方前端依赖。
- `desk.py web`： 启动入口，默认绑定 127.0.0.1。

设计原则：
- 页面不重复实现指标/因子/市场状态/回测算法；
- 分析请求只调用 compose.collect 等既有模块，不写账本/行情库；
- 配置写入仅涉及仓库根 config.json 的 watchlist/portfolio，并同步内存 CFG；
- 服务默认只监听本机，不引入认证或复杂基础设施。
"""
from .service import ServiceError, WebService, NotFoundError, create_app  # noqa: F401

__all__ = ["WebService", "ServiceError", "NotFoundError", "create_app"]
