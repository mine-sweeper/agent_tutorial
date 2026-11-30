"""与模型 API 交互的最小适配层。

终端、未来的 HTTP 路由等入口都可以调用 chat_once；入口本身不负责拼 API 请求。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Sequence

from openai import OpenAI

logger = logging.getLogger(__name__)
SYSTEM_PROMPT_PATH = Path(__file__).with_name("prompts") / "knowledge_assistant.md"


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class ModelReply:
    text: str
    completion_id: str
    finish_reason: str | None
    prompt_tokens: int | None
    completion_tokens: int | None


def load_system_prompt() -> str:
    """读取随代码版本管理的长期工作规则。"""
    prompt = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not prompt:
        raise RuntimeError(f"system prompt 为空：{SYSTEM_PROMPT_PATH}")
    return prompt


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


def chat_once(messages: Sequence[Message], instructions: str | None = None) -> ModelReply:
    """把稳定指令和本轮对话分别交给模型，返回文本、状态和用量。"""
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not model:
        raise RuntimeError("没有配置 OPENAI_MODEL。请在 code/.env 中填写模型名称。")
    if not messages:
        raise ValueError("messages 不能为空。")
    system_prompt = instructions if instructions is not None else load_system_prompt()
    if not system_prompt.strip():
        raise ValueError("system prompt 不能为空。")

    # Chat Completions 用 system 消息承载长期规则，其余消息保留本轮对话顺序。
    request_messages = [
        {"role": "system", "content": system_prompt},
        *({"role": message.role, "content": message.content} for message in messages),
    ]

    # 日志只记录结构和长度，不记录 API Key 或对话原文。
    logger.info(
        "model_request model=%s message_count=%d roles=%s content_chars=%d system_prompt_chars=%d",
        model,
        len(request_messages),
        [message["role"] for message in request_messages],
        sum(len(message["content"]) for message in request_messages),
        len(system_prompt),
    )

    started_at = perf_counter()
    completion = _client().chat.completions.create(
        model=model,
        messages=request_messages,
    )
    elapsed_ms = round((perf_counter() - started_at) * 1000)
    if not completion.choices:
        raise RuntimeError("模型响应中没有候选回答。")

    choice = completion.choices[0]
    usage = completion.usage
    prompt_tokens = usage.prompt_tokens if usage else None
    completion_tokens = usage.completion_tokens if usage else None

    logger.info(
        "model_completion completion_id=%s finish_reason=%s elapsed_ms=%d prompt_tokens=%s completion_tokens=%s",
        completion.id,
        choice.finish_reason,
        elapsed_ms,
        prompt_tokens,
        completion_tokens,
    )

    return ModelReply(
        text=choice.message.content or "",
        completion_id=completion.id,
        finish_reason=choice.finish_reason,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
