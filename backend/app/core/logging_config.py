"""日志配置（阶段 3，手册第 6 章措施 9：日志脱敏）。

统一日志格式，并提供脱敏工具：确保日志中不记录 API Key、密码等敏感信息。

原则：
- 只记录 request_id、节点名、耗时、状态等可观测信息。
- 绝不记录密钥、密码、完整的 SQL 明文中的敏感值（如有需要仅记录脱敏后的摘要）。
"""
from __future__ import annotations

import logging
import re

# 需要脱敏的敏感字段名（含大小写不敏感匹配）
SENSITIVE_KEYS = (
    "api_key", "apikey", "password", "passwd", "secret", "token",
    "authorization", "llm_api_key",
)

# 用于匹配 "key=value" / "key: value" 形式的正则，替换 value 为 ***
_SENSITIVE_PATTERN = re.compile(
    r"(?i)((?:api[_-]?key|password|passwd|secret|token|authorization)"
    r"[\"'=:\s]+)([^,;\s\"']+)"
)


def _mask_value(key: str, value: str) -> str:
    """对敏感字段的值做脱敏（仅保留前几位提示，其余替换为 *）。"""
    key_lower = key.lower()
    if any(k in key_lower for k in SENSITIVE_KEYS):
        if len(value) <= 6:
            return "***"
        return value[:3] + "***"
    return value


def mask_secrets(text: str) -> str:
    """对文本中的敏感键值对做脱敏，返回脱敏后的文本。"""
    if not text:
        return text
    return _SENSITIVE_PATTERN.sub(
        lambda m: f"{m.group(1)}{_mask_value(m.group(1), m.group(2))}",
        text,
    )


def setup_logging(level: int = logging.INFO) -> None:
    """配置根日志器：统一格式、标准输出。

    供应用启动时调用一次。业务模块通过 logging.getLogger(__name__)
    获取 logger，日志会走这里配置的 handler。
    """
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
    )
    root = logging.getLogger()
    root.setLevel(level)
    # 避免重复添加 handler（多次调用 setup 时去重）
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        root.addHandler(handler)
