"""模型客户端单元测试（mock，不发起真实网络请求）。"""
from __future__ import annotations

import pytest
import httpx

from app.llm.client import LLMClient, LLMError


@pytest.fixture
def client() -> LLMClient:
    """构造一个带假 key 的客户端，避免触发"未配置 key"分支。"""
    c = LLMClient()
    c.api_key = "test-key"
    c.base_url = "https://mock.invalid/v1"
    c.model = "test-model"
    c.timeout = 5.0
    c.max_retries = 1  # 便于快速失败
    return c


def test_chat_success_plain(client, monkeypatch):
    """成功：返回纯文本内容。"""
    def fake_post(*args, **kwargs):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "你好"}}]},
            request=httpx.Request("POST", "https://mock.invalid/v1/chat/completions"),
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result["content"] == "你好"
    assert result["json"] is None


def test_chat_success_json(client, monkeypatch):
    """成功：返回结构化 JSON 并被解析。"""
    def fake_post(*args, **kwargs):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"answer": "42"}'}}]},
            request=httpx.Request("POST", "https://mock.invalid/v1/chat/completions"),
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    result = client.chat([{"role": "user", "content": "x"}], json_mode=True)
    assert result["json"] == {"answer": "42"}


def test_chat_timeout_raises(client, monkeypatch):
    """超时：抛出 LLMError(kind=timeout)。"""
    def fake_post(*args, **kwargs):
        raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert ei.value.kind == "timeout"


def test_chat_http_error_raises(client, monkeypatch):
    """HTTP 错误：抛出 LLMError(kind=http)。"""
    def fake_post(*args, **kwargs):
        return httpx.Response(
            500,
            text="internal error",
            request=httpx.Request("POST", "https://mock.invalid/v1/chat/completions"),
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert ei.value.kind == "http"


def test_chat_invalid_output_raises(client, monkeypatch):
    """无效输出：响应缺字段时抛出 LLMError(kind=invalid_output)。"""
    def fake_post(*args, **kwargs):
        return httpx.Response(
            200,
            json={"unexpected": "shape"},
            request=httpx.Request("POST", "https://mock.invalid/v1/chat/completions"),
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert ei.value.kind == "invalid_output"


def test_chat_missing_api_key_raises():
    """未配置 key：直接抛出明确错误，不发起请求。"""
    c = LLMClient()
    c.api_key = "replace_me"
    with pytest.raises(LLMError) as ei:
        c.chat([{"role": "user", "content": "x"}])
    assert ei.value.kind == "invalid_output"
