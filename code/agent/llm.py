"""Chat Completions API 适配层，只负责发送请求并返回模型响应。"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any, Sequence

from openai import OpenAI

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _client() -> OpenAI:
    """延迟创建并复用客户端。"""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("没有配置 OPENAI_API_KEY。请在 code/.env 中填写 API Key。")

    options: dict[str, str] = {"api_key": api_key}
    base_url = os.getenv("OPENAI_BASE_URL", "").strip()
    if base_url:
        options["base_url"] = base_url
    # 子任务有程序层截止时间；传输层不再自动重试，避免隐藏额外等待与调用。
    return OpenAI(**options, max_retries=0, timeout=60)


def create_chat_completion(
    messages: Sequence[dict[str, Any]], **request_options: Any
):
    """发送 Chat Completions 请求；其他 API 参数由调用方提供。"""
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not model:
        raise RuntimeError("没有配置 OPENAI_MODEL。请在 code/.env 中填写模型名称。")
    if not messages:
        raise ValueError("messages 不能为空。")

    logger.info(
        "model_request model=%s message_count=%d roles=%s content_chars=%d",
        model,
        len(messages),
        [message.get("role") for message in messages],
        sum(len(str(message.get("content") or "")) for message in messages),
    )
    completion = _client().chat.completions.create(
        model=model,
        messages=list(messages),
        **request_options,
    )
    usage = completion.usage
    choice = completion.choices[0] if completion.choices else None
    logger.info(
        "model_completion completion_id=%s finish_reason=%s prompt_tokens=%s completion_tokens=%s",
        completion.id,
        choice.finish_reason if choice else None,
        usage.prompt_tokens if usage else None,
        usage.completion_tokens if usage else None,
    )
    return completion
