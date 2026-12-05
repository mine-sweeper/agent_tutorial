"""非交互任务入口；不依赖 Harbor，复用现有 Session、指令与 ReAct。"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from agent.agent import Message, chat_once
from agent.cli import WORKSPACE_ROOT, _load_instructions, _memory_turn, _save_turn
from agent.context import ContextManager, ContextPolicy
from agent.runtime import RuntimeOptions, bind_runtime
from agent.sessions import Session
from agent.tools.web import checked_hosts


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def run_batch(instruction: str, output: Path, *, workspace: Path = WORKSPACE_ROOT,
              options: RuntimeOptions | None = None, window: int = 96_000,
              output_reserve: int = 4096) -> dict:
    if not instruction.strip():
        raise ValueError("任务不能为空。")
    policy = ContextPolicy(mode="full", window=window, output_reserve=output_reserve)
    options = options or RuntimeOptions(disable_subagents=True, max_rounds=40)
    if options.web_hosts is not None:
        checked_hosts(options.web_hosts)
    if output.exists() and any(output.iterdir()):
        raise ValueError("输出目录必须为空，避免混入上次评测结果。")
    output.mkdir(parents=True, exist_ok=True)
    session = Session.create(workspace)
    metrics = {"status": "running", "session_id": session.id, "model_requests": 0,
               "tool_calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
               "usage_complete": True, "delegated_usage": None}
    config = asdict(options)
    config["snapshot"] = str(options.snapshot) if options.snapshot else None
    write_json(output / "config.json", {"runtime": config, "context": asdict(policy)})
    write_json(output / "metrics.json", metrics)
    started = perf_counter()

    with (output / "trajectory.jsonl").open("w", encoding="utf-8") as trace:
        def event(item: dict):
            trace.write(json.dumps(item, ensure_ascii=False) + "\n")
            trace.flush()
            if item["event"] == "request":
                metrics["model_requests"] += 1
            elif item["event"] == "completion":
                for key in ("prompt_tokens", "completion_tokens"):
                    if item[key] is None:
                        metrics["usage_complete"] = False
                    else:
                        metrics[key] += item[key]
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
            with session.activate([]), bind_runtime(options):
                session.state["memory"] = {"user_id": "evaluation", "project_id": None}
                history = [Message("user", instruction)]
                context = ContextManager(policy)
                with _memory_turn(session, history):
                    reply = chat_once(history, instructions=_load_instructions(
                        None, (".",), False, options.disable_skills, session),
                        context=context, on_event=event)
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
    parser.add_argument("--max-tool-rounds", type=int, choices=range(1, 101), default=40)
    parser.add_argument("--enable-subagents", action="store_true")
    parser.add_argument("--context-window", type=int, default=96_000)
    parser.add_argument("--output-reserve", type=int, default=4096)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    options = RuntimeOptions(web_mode=args.web_mode, snapshot=args.snapshot,
                             disable_subagents=not args.enable_subagents,
                             max_rounds=args.max_tool_rounds,
                             web_hosts=checked_hosts(args.web_hosts) if args.web_hosts else None)
    run_batch(args.instruction_file.read_text(encoding="utf-8"), args.output_dir,
              options=options, window=args.context_window, output_reserve=args.output_reserve)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
