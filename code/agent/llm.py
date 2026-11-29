"""与模型 API 交互的最小适配层。

终端、未来的 HTTP 路由等入口都可以调用 chat_once；入口本身不负责拼 API 请求。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from time import perf_counter
from typing import Sequence

from openai import OpenAI

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class ModelReply:
    text: str
    response_id: str
    status: str
    input_tokens: int | None
    output_tokens: int | None


@lru_cache(maxsize=1)
def _client() -> OpenAI:
    """延迟创建并复用客户端，避免每一轮对话都重新建连接池。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("没有配置 OPENAI_API_KEY。请在 code/.env 中填写 API Key。")

    options: dict[str, str] = {"api_key": api_key}
    base_url = os.getenv("OPENAI_BASE_URL", "").strip()
    if base_url:
        options["base_url"] = base_url
    return OpenAI(**options)


def chat_once(messages: Sequence[Message]) -> ModelReply:
    """把一组消息发给模型，返回文本、响应状态和本次用量。"""
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not model:
        raise RuntimeError("没有配置 OPENAI_MODEL。请在 code/.env 中填写模型名称。")
    if not messages:
        raise ValueError("messages 不能为空。")

    # OpenAI Responses API 接收一组带 role 的输入消息。
    # 日志只记录结构和长度，不记录 API Key 或对话原文。
    logger.info(
        "model_request model=%s message_count=%d roles=%s content_chars=%d",
        model,
        len(messages),
        [message.role for message in messages],
        sum(len(message.content) for message in messages),
    )

    started_at = perf_counter()
    response = _client().responses.create(
        model=model,
        input=[{"role": message.role, "content": message.content} for message in messages],
    )
    elapsed_ms = round((perf_counter() - started_at) * 1000)
    usage = response.usage
    input_tokens = usage.input_tokens if usage else None
    output_tokens = usage.output_tokens if usage else None

    logger.info(
        "model_response response_id=%s status=%s elapsed_ms=%d input_tokens=%s output_tokens=%s",
        response.id,
        response.status,
        elapsed_ms,
        input_tokens,
        output_tokens,
    )

    return ModelReply(
        text=response.output_text,
        response_id=response.id,
        status=response.status,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
