"""可选的低成本问题路由；不确定、失败或需要会话材料时保留原有工具循环。"""

import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from agent.agent import chat_once, chat_text_only
from agent.context import ContextManager, ContextPolicy, request_size
from agent.llm import create_chat_completion
from agent.request_trace import observe_requests, request_purpose, summarize_requests

ROUTER_PROMPT_PATH = Path(__file__).with_name("prompts") / "route.md"
SIMPLE_PROMPT_PATH = Path(__file__).with_name("prompts") / "simple_answer.md"


def load_router_prompt():
    prompt = ROUTER_PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError("路由分类的 system prompt 不能为空。")
    return prompt


def load_simple_prompt():
    prompt = SIMPLE_PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError("简单回答的 system prompt 不能为空。")
    return prompt


def routed_chat_once(messages, *, router_model, router_thinking="default", allow_direct=True, on_event=None, **kwargs):
    started = perf_counter()
    if not router_model or not router_model.strip():
        raise ValueError("启用路由需要指定 ROUTER_MODEL 或 --router-model。")
    if router_thinking not in ("default", "off"):
        raise ValueError("router_thinking 必须为 default 或 off。")
    # 先保留会话、附件和项目语义；本章的轻量路由只处理独立的新问题。
    eligible = allow_direct and len(messages) == 1 and not kwargs.get("attachments")
    events = []
    def observed(item):
        events.append(item)
    route, reason = "agent", "context_required"
    with observe_requests(observed):
        if eligible:
            try:
                classifier = [{"role": "system", "content": load_router_prompt()},
                              {"role": "user", "content": messages[-1].content}]
                if request_size(classifier) > 16_000:
                    reason = "classifier_input_too_large"
                else:
                    with request_purpose("route"):
                        options = {"model": router_model, "max_tokens": 256}
                        if router_thinking == "off":
                            options["extra_body"] = {"enable_thinking": False}
                        response = create_chat_completion(classifier, **options)
                    choice = response.choices[0]
                    value = json.loads(choice.message.content or "")
                    if choice.finish_reason == "stop" and not choice.message.tool_calls and value == {"route": "direct"}:
                        route, reason = "direct", "classified"
                    else:
                        reason = "agent_or_invalid_classification"
            except Exception:
                reason = "classification_failed"
        if route == "direct":
            try:
                # 简单分支独立组装输入，不发送完整 Harness 规则或 Skill 目录。
                simple_instructions = load_simple_prompt()
                policy = ContextPolicy(mode="full", window=32_000, output_reserve=2048)
                full = [{"role": "system", "content": simple_instructions},
                        {"role": "user", "content": messages[0].content}]
                if request_size(full) > policy.input_limit:
                    raise ValueError("直接回答输入超出低成本路径预算。")
                with request_purpose("direct"):
                    reply = chat_text_only(messages, instructions=simple_instructions,
                                           context=ContextManager(policy),
                                           request_options={"model": router_model,
                                                            "extra_body": {"enable_thinking": False}})
                if reply.finish_reason != "stop" or not reply.text.strip():
                    raise ValueError("直接回答未完整结束。")
            except Exception:
                route, reason = "agent", "direct_failed"
        if route == "agent":
            reply = chat_once(messages, on_event=on_event, **kwargs)
    if on_event:
        on_event({"event": "route", "route": route, "reason": reason, "thinking": router_thinking})
    totals = summarize_requests(events)
    # 这里包含分类、直接回答和失败后回退，不能只报告最后一次成功响应。
    return replace(reply, model_requests=totals["model_requests"],
                   elapsed_seconds=round(perf_counter() - started, 3),
                   prompt_tokens=totals["prompt_tokens"] if totals["usage_complete"] else None,
                   completion_tokens=totals["completion_tokens"] if totals["usage_complete"] else None)
