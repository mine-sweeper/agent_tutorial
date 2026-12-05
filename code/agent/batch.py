"""非交互任务入口；不依赖 Harbor，复用现有 Session、指令与 ReAct。"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import os
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from agent.agent import Message, chat_once
from agent.cli import WORKSPACE_ROOT, _load_instructions, _memory_turn, _save_turn
from agent.context import ContextManager, ContextPolicy
from agent.runtime import RuntimeOptions, bind_runtime
from agent.sessions import Session
from agent.tools.web import checked_hosts
from agent.request_trace import observe_requests, summarize_requests, trace_contents, fingerprint


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def run_batch(instruction: str, output: Path, *, workspace: Path = WORKSPACE_ROOT,
              options: RuntimeOptions | None = None, window: int = 96_000,
              output_reserve: int = 4096, attachments: list[str] | None = None,
              router_model: str | None = None, router_thinking: str = "default", reading_mode: str | None = None,
              trace_context: bool = False) -> dict:
    if not instruction.strip():
        raise ValueError("任务不能为空。")
    policy = ContextPolicy(mode="full", window=window, output_reserve=output_reserve)
    options = options or RuntimeOptions(disable_subagents=True, max_rounds=40)
    if options.browser_mode != "off" and router_model:
        raise ValueError("Browser Use 不能与路由同用。")
    if options.web_hosts is not None:
        checked_hosts(options.web_hosts)
    if router_thinking not in ("default", "off"):
        raise ValueError("router_thinking 必须为 default 或 off。")
    if reading_mode not in (None, "full", "retrieval"):
        raise ValueError("reading_mode 必须为 full 或 retrieval。")
    if output.exists() and any(output.iterdir()):
        raise ValueError("输出目录必须为空，避免混入上次评测结果。")
    output.mkdir(parents=True, exist_ok=True)
    session = Session.create(workspace)
    metrics = {"status": "running", "session_id": session.id, "model_requests": 0,
               "tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
               "usage_complete": True, "delegated_usage": None}
    config = asdict(options)
    config["snapshot"] = str(options.snapshot) if options.snapshot else None
    write_json(output / "config.json", {"runtime": config, "context": asdict(policy),
        "model": os.getenv("OPENAI_MODEL"), "router_model": router_model,
        "router_thinking": router_thinking, "reading_mode": reading_mode,
        "instruction": fingerprint(instruction), "attachments": attachments or []})
    write_json(output / "metrics.json", metrics)
    started = perf_counter()
    requests = []

    with (output / "trajectory.jsonl").open("w", encoding="utf-8") as trace:
        def event(item: dict):
            trace.write(json.dumps(item, ensure_ascii=False) + "\n")
            trace.flush()
            if item["event"] in {"llm_request", "llm_result"}:
                requests.append(item)
                metrics.update(summarize_requests(requests))
            elif item["event"] == "route":
                metrics["routing"] = {"route": item["route"], "reason": item["reason"], "thinking": item["thinking"]}
            elif item["event"] == "tool":
                metrics["tool_calls"] += 1
                if item["name"] == "dispatch_agents":
                    children = json.loads(item["result"]).get("results", [])
                    totals = metrics["delegated_usage"] or {
                        "model_requests": 0, "prompt_tokens": 0,
                        "completion_tokens": 0, "usage_complete": True}
                    for child in children:
                        usage = child.get("usage", {})
                        for key in ("model_requests", "prompt_tokens", "completion_tokens"):
                            totals[key] += usage.get(key, 0) or 0
                        totals["usage_complete"] &= usage.get("usage_complete", False)
                    metrics["delegated_usage"] = totals
            write_json(output / "metrics.json", metrics)

        try:
            with session.activate(attachments or []), bind_runtime(options), observe_requests(event), trace_contents(trace_context):
                session.state["memory"] = {"user_id": "evaluation", "project_id": None}
                history = [Message("user", instruction)]
                context = ContextManager(policy, trace=trace_context)
                instructions = _load_instructions(None, (".",), False, options.disable_skills, session)
                if reading_mode:
                    instructions += "\n\n" + {
                        "full": "本次对照采用全文读取：先用 read_file 逐份读取用户附件全文，再完成任务。",
                        "retrieval": "本次对照采用按需检索：用 exec 的 rg -n 在列出的 inputs/ 附件中定位，再用 nl -ba 和 sed 分段读取；必要时补读，不预先读取所有全文。",
                    }[reading_mode]
                request_turn = chat_once
                routing_options = {}
                if router_model:
                    from agent.routing import routed_chat_once
                    request_turn = routed_chat_once
                    routing_options["router_model"] = router_model
                    routing_options["router_thinking"] = router_thinking
                with _memory_turn(session, history):
                    reply = request_turn(history, instructions=instructions,
                        attachments=session.state["attachments"], context=context, on_event=event, **routing_options)
                history.append(Message("assistant", reply.text))
                _save_turn(session, history, context)
                # 原样提交最终答复；不从多个候选或工具输出中挑选最像标准答案的一份。
                (output / "answer.md").write_text(reply.text, encoding="utf-8")
                event({"event": "final", "text": reply.text, "finish_reason": reply.finish_reason})
                metrics["status"] = "completed"
                write_json(output / "session.json", session.state)
        except BaseException as exc:
            metrics["status"] = "error"
            metrics["error_type"] = type(exc).__name__
            metrics["usage_complete"] = False
            raise
        finally:
            request_path = session.control / "requests.jsonl"
            if request_path.exists():
                shutil.copyfile(request_path, output / "requests.jsonl")
            metrics["elapsed_seconds"] = round(perf_counter() - started, 3)
            if metrics["delegated_usage"]:
                metrics["usage_complete"] &= metrics["delegated_usage"]["usage_complete"]
            write_json(output / "metrics.json", metrics)
    return metrics


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="运行一次任务并保存原始答复、轨迹和用量")
    parser.add_argument("--instruction-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--web-mode", choices=("off", "online", "snapshot"), default="off")
    parser.add_argument("--web-hosts", nargs="+", help="可选的网页工具站点范围；未提供时允许公开站点")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--browser-mode", choices=("off", "demo", "online"), default="off")
    parser.add_argument("--browser-hosts", nargs="+", default=["docs.python.org"])
    parser.add_argument("--browser-timeout-ms", type=int, default=8000)
    parser.add_argument("--max-tool-rounds", type=int, choices=range(1, 101), default=40)
    parser.add_argument("--enable-subagents", action="store_true")
    parser.add_argument("--context-window", type=int, default=96_000)
    parser.add_argument("--output-reserve", type=int, default=4096)
    parser.add_argument("--attachments", nargs="+", default=[])
    parser.add_argument("--route", action="store_true")
    parser.add_argument("--router-model", default=None)
    parser.add_argument("--router-thinking", choices=("default", "off"), default=os.getenv("ROUTER_THINKING", "default"),
                        help="分类思考策略；简单回答固定关闭思考，需服务支持 Qwen 扩展")
    parser.add_argument("--reading-mode", choices=("full", "retrieval"))
    parser.add_argument("--trace-context", action="store_true", help="保存请求全文，可能包含用户资料")
    args = parser.parse_args(argv)
    router_model = (args.router_model or os.getenv("ROUTER_MODEL", "").strip()) if args.route else None
    if args.route and not router_model:
        parser.error("--route 需要 --router-model 或 ROUTER_MODEL。")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    options = RuntimeOptions(web_mode=args.web_mode, snapshot=args.snapshot,
                             disable_subagents=not args.enable_subagents,
                             max_rounds=args.max_tool_rounds,
                             web_hosts=checked_hosts(args.web_hosts) if args.web_hosts else None,
                             browser_mode=args.browser_mode, browser_hosts=checked_hosts(args.browser_hosts),
                             browser_timeout_ms=args.browser_timeout_ms)
    run_batch(args.instruction_file.read_text(encoding="utf-8"), args.output_dir,
              options=options, window=args.context_window, output_reserve=args.output_reserve,
              attachments=args.attachments, router_model=router_model, router_thinking=args.router_thinking,
              reading_mode=args.reading_mode,
              trace_context=args.trace_context)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
