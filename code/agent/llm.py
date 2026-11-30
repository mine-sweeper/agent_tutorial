"""与模型 API 交互的最小适配层。

终端、未来的 HTTP 路由等入口都可以调用 chat_once；入口本身不负责拼 API 请求。
"""

from __future__ import annotations

import logging
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Sequence

from openai import OpenAI
from agent.files import execute_file_tool

logger = logging.getLogger(__name__)
SYSTEM_PROMPT_PATH = Path(__file__).with_name("prompts") / "knowledge_assistant.md"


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
    tool_calls: tuple[str, ...] = ()


FILE_TOOLS = [
    {
        "type": "function",
        "name": "read_file",
        "description": "读取 /workspace 下的 UTF-8 文本文件；path 使用相对路径。",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "write_file",
        "description": "将文本写到 /workspace/artifacts/ 下；path 必须以 artifacts/ 开头。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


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


def chat_once(
    messages: Sequence[Message],
    instructions: str | None = None,
    attachments: Sequence[str] = (),
) -> ModelReply:
    """调用模型并执行它请求的文件工具，直到模型给出最终答复。"""
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not model:
        raise RuntimeError("没有配置 OPENAI_MODEL。请在 code/.env 中填写模型名称。")
    if not messages:
        raise ValueError("messages 不能为空。")
    system_prompt = instructions if instructions is not None else load_system_prompt()
    if attachments:
        available_paths = "\n".join(f"- {path}" for path in attachments)
        system_prompt += (
            "\n\n本轮用户提供的附件路径如下。只有问题需要材料内容时才调用 read_file，"
            "path 必须使用清单中的完整相对路径。用户没有明确要求保存结果时，不要调用 write_file；"
            "用户指定文件名时按该名称写入 artifacts/，未指定时再选择清楚的名称。\n"
            f"{available_paths}"
        )
    if not system_prompt.strip():
        raise ValueError("system prompt 不能为空。")

    # OpenAI Responses API 接收一组带 role 的输入消息。
    # 日志只记录结构和长度，不记录 API Key 或对话原文。
    logger.info(
        "model_request model=%s message_count=%d roles=%s content_chars=%d instructions_chars=%d",
        model,
        len(messages),
        [message.role for message in messages],
        sum(len(message.content) for message in messages),
        len(system_prompt),
    )

    model_input = [
        {"role": message.role, "content": message.content} for message in messages
    ]
    started_at = perf_counter()
    response = _client().responses.create(
        model=model,
        instructions=system_prompt,
        input=model_input,
        tools=FILE_TOOLS,
    )
    called_tools: list[str] = []
    for _ in range(8):
        function_calls = [item for item in response.output if item.type == "function_call"]
        if not function_calls:
            break

        tool_outputs = []
        for call in function_calls:
            called_tools.append(call.name)
            try:
                arguments = json.loads(call.arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数必须是 JSON 对象。")
                result = execute_file_tool(call.name, arguments)
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                result = json.dumps({"error": str(exc)}, ensure_ascii=False)
            tool_outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": result,
                }
            )
        logger.info("tool_round call_count=%d names=%s", len(tool_outputs), [c.name for c in function_calls])
        response = _client().responses.create(
            model=model,
            instructions=system_prompt,
            previous_response_id=response.id,
            input=tool_outputs,
            tools=FILE_TOOLS,
        )
    if any(item.type == "function_call" for item in response.output):
        raise RuntimeError("工具调用超过 8 轮，已停止以避免无限循环。")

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
        tool_calls=tuple(called_tools),
    )
