"""节点执行追踪（阶段 4，手册第 4.3 节可观测性要求）。

每个节点记录 request_id、node_name、开始/结束时间、duration_ms、
status、error_type。日志不记录 API Key、密码等敏感信息。
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from app.core.logging_config import mask_secrets

if TYPE_CHECKING:
    from app.agent.state import AgentState

logger = logging.getLogger(__name__)


def trace_node(
    trace: list[dict[str, Any]],
    request_id: str,
    node_name: str,
    start: float,
    *,
    status: str = "ok",
    error_type: str = "",
    summary: str = "",
    token_usage: dict[str, int] | None = None,
) -> None:
    """向 trace 列表追加一条节点执行记录。

    Args:
        trace: state 中的 trace 列表（就地修改）。
        request_id: 请求唯一标识。
        node_name: 节点名。
        start: 节点开始时间（time.perf_counter() 返回值）。
        status: 节点状态（ok / rejected / error / clarification）。
        error_type: 错误类型（status=error 时填写）。
        summary: 输入输出摘要（已脱敏，不含敏感信息）。
        token_usage: 当前节点独立使用的模型 Token。
    """
    duration_ms = round((time.perf_counter() - start) * 1000, 1)
    record = {
        "request_id": request_id,
        "node_name": node_name,
        "duration_ms": duration_ms,
        "status": status,
        "error_type": error_type,
        "summary": mask_secrets(summary or ""),
    }
    if token_usage is not None:
        record["token_usage"] = dict(token_usage)
    trace.append(record)
    # 同步写日志（脱敏后）
    logger.info(
        "request_id=%s | node=%s | status=%s | duration_ms=%s%s%s",
        request_id,
        node_name,
        status,
        duration_ms,
        f" | error_type={error_type}" if error_type else "",
        f" | {record['summary']}" if record["summary"] else "",
    )


def accumulate_usage(state: AgentState, usage: dict[str, Any] | None) -> None:
    """累计 LLM Token 用量到 state（可观测性 P2-2）。"""
    if not usage:
        return
    acc = dict(
        state.get("token_usage")
        or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    )
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        acc[k] = int(acc.get(k, 0)) + int(usage.get(k, 0) or 0)
    state["token_usage"] = acc
