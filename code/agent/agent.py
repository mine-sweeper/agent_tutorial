"""组织模型请求、工具执行和最终回答。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Sequence

from agent.llm import create_chat_completion
from agent.tools import TOOL_DEFINITIONS, execute_tool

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
    tool_calls: tuple[str, ...] = ()
    tool_trace: tuple[dict[str, Any], ...] = ()


def load_system_prompt() -> str:
    """读取随代码版本管理的长期工作规则。"""
    prompt = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not prompt:
        raise RuntimeError(f"system prompt 为空：{SYSTEM_PROMPT_PATH}")
    return prompt


def build_system_prompt(
    instructions: str | None = None,
    attachments: Sequence[str] = (),
    tool_catalog_in_prompt: bool = False,
) -> str:
    """生成实际请求使用的 system 内容，也供 CLI 在调用模型前预览。"""
    system_prompt = instructions if instructions is not None else load_system_prompt()
    if attachments:
        available_paths = "\n".join(f"- {path}" for path in attachments)
        if tool_catalog_in_prompt:
            attachment_instruction = (
                "本轮用户提供的附件路径如下。需要材料内容时，请依据用户给出的工具清单"
                "请求读取对应文件；path 使用清单中的完整相对路径。"
            )
        else:
            attachment_instruction = (
                "本轮用户提供的附件路径如下。只有问题需要材料内容时才调用 read_file，"
                "path 必须使用清单中的完整相对路径。用户没有明确要求保存结果时，不要调用 write_file；"
                "用户指定文件名时按该名称写入 artifacts/，未指定时再选择清楚的名称。"
            )
        system_prompt += f"\n\n{attachment_instruction}\n{available_paths}"
    if not system_prompt.strip():
        raise ValueError("system prompt 不能为空。")
    return system_prompt


def _build_request_messages(
    messages: Sequence[Message],
    instructions: str | None,
    attachments: Sequence[str],
    tool_catalog_in_prompt: bool,
) -> list[dict[str, Any]]:
    if not messages:
        raise ValueError("messages 不能为空。")
    system_prompt = build_system_prompt(
        instructions, attachments, tool_catalog_in_prompt
    )
    return [
        {"role": "system", "content": system_prompt},
        *({"role": message.role, "content": message.content} for message in messages),
    ]


def _model_reply(completion, tool_calls: Sequence[str] = ()) -> ModelReply:
    if not completion.choices:
        raise RuntimeError("模型响应中没有候选回答。")
    choice = completion.choices[0]
    usage = completion.usage
    return ModelReply(
        text=choice.message.content or "",
        completion_id=completion.id,
        finish_reason=choice.finish_reason,
        prompt_tokens=usage.prompt_tokens if usage else None,
        completion_tokens=usage.completion_tokens if usage else None,
        tool_calls=tuple(tool_calls),
    )


def chat_text_only(
    messages: Sequence[Message],
    instructions: str | None = None,
    attachments: Sequence[str] = (),
) -> ModelReply:
    """只发送普通对话，不向 API 提供函数工具定义。"""
    request_messages = _build_request_messages(
        messages, instructions, attachments, tool_catalog_in_prompt=True
    )
    completion = create_chat_completion(request_messages)
    return _model_reply(completion)


def chat_once(
    messages: Sequence[Message],
    instructions: str | None = None,
    attachments: Sequence[str] = (),
    trace_tools: bool = False,
) -> ModelReply:
    """运行一轮 Agent，并自动执行 API 返回的工具调用。"""
    request_messages = _build_request_messages(
        messages, instructions, attachments, tool_catalog_in_prompt=False
    )
    called_tools: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    prompt_tokens_total = 0
    completion_tokens_total = 0
    have_usage = False
    started_at = perf_counter()

    for round_number in range(9):
        completion = create_chat_completion(request_messages, tools=TOOL_DEFINITIONS)
        if not completion.choices:
            raise RuntimeError("模型响应中没有候选回答。")

        if completion.usage:
            have_usage = True
            prompt_tokens_total += completion.usage.prompt_tokens
            completion_tokens_total += completion.usage.completion_tokens

        choice = completion.choices[0]
        tool_calls = choice.message.tool_calls or []
        if not tool_calls:
            break
        if round_number == 8:
            raise RuntimeError("工具调用超过 8 轮，已停止以避免无限循环。")

        # 保留模型提出的调用消息，后续才能把对应的工具结果发回去。
        request_messages.append(choice.message.model_dump(exclude_none=True))
        for call in tool_calls:
            name = call.function.name
            called_tools.append(name)
            try:
                arguments = json.loads(call.function.arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数必须是 JSON 对象。")
                result = execute_tool(name, arguments)
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                result = json.dumps({"error": str(exc)}, ensure_ascii=False)
            if trace_tools:
                tool_trace.append(
                    {
                        "round": round_number + 1,
                        "call_id": call.id,
                        "name": name,
                        "arguments": call.function.arguments,
                        "result": result,
                    }
                )
            request_messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": result}
            )
        logger.info(
            "tool_round call_count=%d names=%s",
            len(tool_calls),
            [call.function.name for call in tool_calls],
        )
    else:  # pragma: no cover - loop exits through final response or explicit limit
        raise RuntimeError("工具调用超过 8 轮，已停止以避免无限循环。")

    elapsed_ms = round((perf_counter() - started_at) * 1000)
    logger.info("agent_turn elapsed_ms=%d tool_calls=%s", elapsed_ms, called_tools)
    usage_values = (
        (prompt_tokens_total, completion_tokens_total) if have_usage else (None, None)
    )
    return ModelReply(
        text=choice.message.content or "",
        completion_id=completion.id,
        finish_reason=choice.finish_reason,
        prompt_tokens=usage_values[0],
        completion_tokens=usage_values[1],
        tool_calls=tuple(called_tools),
        tool_trace=tuple(tool_trace),
    )
