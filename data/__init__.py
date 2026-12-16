#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据层（v2.x）：统一数据标准、数据源适配、落库与质量检查。

模块：
- normalization  字段/日期/复权口径标准化（业务层统一消费规范结构）
- providers/     东财、腾讯、新浪数据源 + 网关（显式降级状态）
- database       SQLite 结构与迁移
- repository     取数/落库/缓存/账本的统一接口
- quality        完整性/时效性/一致性/可靠性检查与 0-100 评分

业务层（core/*）只应通过 repository 或 providers.gateway 取数，
不再直接拼接各数据源的原始返回。
"""
