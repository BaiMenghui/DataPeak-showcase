"""大模型客户端封装（阶段 2）。

职责：
- 统一封装模型调用（OpenAI 兼容 /chat/completions 接口）。
- 处理超时、网络异常、无效输出，返回明确错误而非抛出未处理异常。
- 支持结构化输出（JSON response_format）。

安全：API Key 只从配置读取，不硬编码、不打印。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()


class LLMError(Exception):
    """模型调用失败的统一异常，携带用户可读的错误信息。"""

    def __init__(self, message: str, *, kind: str = "unknown"):
        super().__init__(message)
        self.kind = kind  # timeout / network / http / invalid_output


class LLMClient:
    """OpenAI 兼容接口的大模型客户端。"""

    def __init__(self) -> None:
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model
        self.timeout = settings.llm_timeout_seconds
        self.max_retries = settings.llm_max_retries

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        """调用模型，返回解析后的结果。

        Args:
            messages: 标准 messages 列表（role/content）。
            json_mode: 是否请求结构化 JSON 输出。

        Returns:
            {"content": str, "json": dict|None} —— json_mode 成功时 json 非空。

        Raises:
            LLMError: 超时/网络/HTTP/无效输出，均带明确 kind 与提示。
        """
        if settings.public_demo and not settings.public_model_enabled:
            raise LLMError("公网演示使用预置指标查询", kind="disabled")
        if self.api_key in ("", "replace_me"):
            raise LLMError(
                "未配置大模型 API Key，请在 .env 中填写 LLM_API_KEY",
                kind="invalid_output",
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if settings.public_model_enabled:
            payload["max_tokens"] = settings.public_model_max_tokens

        last_error: LLMError | None = None
        for attempt in range(1, self.max_retries + 2):  # 首次 + 重试
            try:
                resp = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                    timeout=self.timeout,
                )
            except httpx.TimeoutException:
                last_error = LLMError(
                    f"模型请求超时（>{self.timeout}s）", kind="timeout"
                )
                continue
            except httpx.HTTPError as exc:
                last_error = LLMError(
                    f"模型请求网络错误：{exc}", kind="network"
                )
                continue

            if resp.status_code != 200:
                last_error = LLMError(
                    f"模型接口返回 HTTP {resp.status_code}",
                    kind="http",
                )
                continue

            try:
                return self._parse_response(resp.json())
            except ValueError as exc:
                raise LLMError("模型服务返回的内容不是 JSON", kind="invalid_output") from exc

        # 所有重试均失败
        assert last_error is not None
        raise last_error

    @staticmethod
    def _parse_response(data: dict[str, Any]) -> dict[str, Any]:
        """解析响应，提取文本内容与（可选）结构化 JSON。"""
        try:
            content: str = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("模型响应格式异常，缺少 choices/message/content", kind="invalid_output")

        result: dict[str, Any] = {"content": content, "json": None}
        # 提取 Token 用量（P2-2 可观测性：用于估算成本与耗时归因）
        usage = data.get("usage") or {}
        result["usage"] = {
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
        }
        try:
            import json

            result["json"] = json.loads(content)
        except (ValueError, TypeError):
            result["json"] = None
        return result


# 单例（进程内复用，避免重复建连接对象）
_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
