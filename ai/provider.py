# -*- coding: utf-8 -*-
"""可选的外部 AI 提供方（OpenAI 兼容 Chat Completions 协议）。

约束：
- 只用标准库 urllib，不新增依赖；
- 密钥只能从环境变量读取，且不会出现在 repr/日志/异常文案中；
- 默认完全离线：未显式选择 provider 时不创建该对象，更不会发起网络请求。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Mapping


class ProviderError(RuntimeError):
    """对外不携带密钥或响应正文的安全错误。"""


def load_provider_from_env(env: Mapping[str, str] | None = None) -> tuple[
    "OpenAICompatibleProvider | None", str
]:
    """从 STOCK_AI_* 环境变量创建提供方；不完整时返回 None 与说明。"""
    env = os.environ if env is None else env
    key = str(env.get("STOCK_AI_API_KEY") or "").strip()
    base = str(env.get("STOCK_AI_BASE_URL") or "").strip()
    model = str(env.get("STOCK_AI_MODEL") or "").strip()
    if not key:
        return None, "未配置 STOCK_AI_API_KEY，外部 AI 未启用，使用离线结果。"
    if not base or not model:
        return None, "AI 环境变量不完整：需同时配置 STOCK_AI_BASE_URL 与 STOCK_AI_MODEL。"
    try:
        timeout = float(str(env.get("STOCK_AI_TIMEOUT") or "30").strip())
    except (TypeError, ValueError):
        timeout = 30.0
    if timeout <= 0:
        timeout = 30.0
    return OpenAICompatibleProvider(
        api_key=key,
        base_url=base,
        model=model,
        timeout=timeout,
    ), "已从环境变量读取 AI 配置（密钥不展示）。"


class OpenAICompatibleProvider:
    """调用 {base_url}/chat/completions 的最小客户端。"""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float = 30.0,
    ):
        key = str(api_key or "").strip()
        base = str(base_url or "").strip().rstrip("/")
        model_name = str(model or "").strip()
        if not key:
            raise ValueError("缺少 AI api_key")
        if not base:
            raise ValueError("缺少 AI base_url")
        if not model_name:
            raise ValueError("缺少 AI model")
        self._api_key = key
        self.base_url = base
        self.model = model_name
        self.timeout = float(timeout) if timeout and float(timeout) > 0 else 30.0

    def __repr__(self) -> str:
        return f"<OpenAICompatibleProvider model={self.model!r}>"

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": str(system_prompt or "")},
                {"role": "user", "content": str(user_prompt or "")},
            ],
            "temperature": 0,
            "stream": False,
        }
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self._api_key,
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(f"AI HTTP {exc.code}") from None
        except urllib.error.URLError:
            raise ProviderError("AI 网络请求失败") from None
        except TimeoutError:
            raise ProviderError("AI 请求超时") from None
        except OSError:
            raise ProviderError("AI 请求失败") from None

        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ProviderError("AI 响应不是合法 JSON") from None
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("AI 响应缺少 choices[0].message.content") from None
        if not isinstance(content, str):
            raise ProviderError("AI 响应 content 不是文本")
        return content
