"""命令行交互入口。"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from agent.agent import Message, build_system_prompt, chat_once, chat_text_only, load_system_prompt
from agent.context import ContextManager, ContextPolicy
from agent.project_instructions import build_instructions
from agent.skills import render_skill_catalog

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]


def _load_instructions(
    project_dir: str | None,
    target_dirs: tuple[str, ...],
    root_only: bool,
    disable_skills: bool = False,
) -> str:
    base_prompt = load_system_prompt()
    if not disable_skills:
        catalog = render_skill_catalog(WORKSPACE_ROOT)
        if catalog:
            base_prompt += "\n\n" + catalog
    return build_instructions(
        base_prompt, WORKSPACE_ROOT, project_dir, target_dirs,
        include_project_rules=not root_only,
    )


def _show_reply(reply) -> None:
    print(f"助手：{reply.text}")
    if reply.tool_calls:
        print(f"[本轮工具调用：{', '.join(reply.tool_calls)}]")
    for step in reply.tool_trace:
        print("[工具步骤] " + json.dumps(step, ensure_ascii=False))
    print(
        f"[completion_id={reply.completion_id} finish_reason={reply.finish_reason} "
        f"prompt_tokens={reply.prompt_tokens} completion_tokens={reply.completion_tokens}]"
    )


def run_single(
    attachments: list[str],
    trace_tools: bool = False,
    project_dir: str | None = None,
    target_dirs: tuple[str, ...] = (".",),
    root_only: bool = False,
    context: ContextManager | None = None,
    disable_skills: bool = False,
) -> None:
    user_text = input("你：").strip()
    if not user_text:
        print("请输入一些内容。")
        return

    context_options = {"context": context} if context is not None else {}
    reply = chat_once(
        [Message(role="user", content=user_text)],
        instructions=_load_instructions(project_dir, target_dirs, root_only, disable_skills),
        attachments=attachments,
        trace_tools=trace_tools,
        **context_options,
    )
    _show_reply(reply)


def run_chat(
    attachments: list[str],
    disable_tools: bool = False,
    trace_tools: bool = False,
    project_dir: str | None = None,
    target_dirs: tuple[str, ...] = (".",),
    root_only: bool = False,
    context: ContextManager | None = None,
    disable_skills: bool = False,
) -> None:
    # 本地变量是本次终端会话的对话历史；程序退出后它就消失。
    history: list[Message] = []
    print("多轮对话已开始。输入 /exit 结束。")
    if disable_tools:
        try:
            import readline
        except ImportError as exc:
            raise RuntimeError("当前终端不支持多行粘贴输入。") from exc
        readline.parse_and_bind("set enable-bracketed-paste on")
        print("可以粘贴多行消息，粘贴完成后按一次回车发送。")

    while True:
        try:
            user_text = input("\n你：").strip()
        except EOFError:
            print()
            break

        if user_text.lower() in {"/exit", "/quit"}:
            break
        if not user_text:
            continue

        history.append(Message(role="user", content=user_text))
        try:
            instructions = _load_instructions(
                project_dir, target_dirs, root_only, disable_skills or disable_tools
            )
            request_turn = chat_text_only if disable_tools else chat_once
            context_options = {"context": context} if context is not None else {}
            if disable_tools:
                reply = request_turn(history, instructions=instructions, attachments=attachments, **context_options)
            else:
                reply = request_turn(
                    history, instructions=instructions,
                    attachments=attachments, trace_tools=trace_tools, **context_options
                )
        except Exception:
            # 当前请求失败时删去尚未得到回答的用户消息，允许用户重试。
            history.pop()
            raise

        _show_reply(reply)
        history.append(Message(role="assistant", content=reply.text))


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="教程中的个人助手")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("single", "chat"):
        command_parser = subparsers.add_parser(command)
        command_parser.add_argument(
            "--context-mode", choices=("full", "recent", "summary"),
            help="启用上下文预算；full 保留全文，recent 裁剪旧轮次，summary 整理任务笔记",
        )
        command_parser.add_argument("--context-window", type=int, default=32_000, help="本地上下文预算窗口，不能超过模型实际容量")
        command_parser.add_argument("--output-reserve", type=int, default=2_048, help="每次主请求的最大输出 token 数")
        command_parser.add_argument("--context-margin", type=int, default=1_024, help="预算安全余量")
        command_parser.add_argument("--keep-turns", type=int, default=2, help="整理后保留的完整历史轮数，不含当前任务")
        command_parser.add_argument("--trace-context", action="store_true", help="显式显示完整请求与摘要输入，可能包含个人配置和材料正文")
        command_parser.add_argument(
            "--disable-skills", action="store_true",
            help="不向模型提供 Skill 目录；保留原有文件和命令工具",
        )
        command_parser.add_argument(
            "--project-dir",
            metavar="PATH",
            help="本轮项目目录，相对工作区；未指定时只加载通用根规则",
        )
        command_parser.add_argument(
            "--target-dirs",
            nargs="+",
            default=["."],
            metavar="DIR",
            help="相对项目根的任务目录；加载它们的祖先和局部 AGENTS.md",
        )
        command_parser.add_argument(
            "--root-only", action="store_true",
            help="实验：保留项目路径，但只自动注入工作区根规则",
        )
        command_parser.add_argument(
            "--print-system-prompt", action="store_true",
            help="完整打印最终 system prompt 后退出，不读取任务或调用模型",
        )
        command_parser.add_argument(
            "--trace-tools",
            action="store_true",
            help="在终端显示每次工具调用的参数和结果；可能包含敏感内容",
        )
        command_parser.add_argument(
            "--attachments",
            nargs="+",
            default=[],
            metavar="PATH",
            help="本轮可读取的一个或多个工作区相对路径，例如 inputs/a.md inputs/b.md",
        )
        if command == "chat":
            command_parser.add_argument(
                "--disable-tools",
                action="store_true",
                help="禁用 Agent 工具调用；prompt 可手动提供工具清单，并支持粘贴多行内容",
            )
    args = parser.parse_args(argv)
    if args.trace_context and args.context_mode is None:
        parser.error("--trace-context 需要同时指定 --context-mode。")
    for path in args.attachments:
        relative_path = Path(path)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            parser.error("--attachments 只接受工作区内的相对路径。")

    try:
        if args.print_system_prompt:
            instructions = _load_instructions(
                args.project_dir, tuple(args.target_dirs), args.root_only,
                args.disable_skills or getattr(args, "disable_tools", False),
            )
            print(build_system_prompt(
                instructions=instructions,
                attachments=args.attachments,
                tool_catalog_in_prompt=getattr(args, "disable_tools", False),
            ), end="")
            return
        instruction_options = {
            "project_dir": args.project_dir,
            "target_dirs": tuple(args.target_dirs),
            "root_only": args.root_only,
        }
        if args.disable_skills:
            instruction_options["disable_skills"] = True
        if args.context_mode is not None:
            instruction_options["context"] = ContextManager(ContextPolicy(
                mode=args.context_mode, window=args.context_window,
                output_reserve=args.output_reserve, safety_margin=args.context_margin,
                keep_turns=args.keep_turns,
                summary_tokens=min(768, args.output_reserve),
            ), trace=args.trace_context)
        if args.command == "single":
            run_single(
                args.attachments, trace_tools=args.trace_tools, **instruction_options
            )
        else:
            run_chat(
                args.attachments,
                disable_tools=args.disable_tools,
                trace_tools=args.trace_tools,
                **instruction_options,
            )
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
    except Exception as exc:
        logging.error("运行失败：%s", exc)
        raise SystemExit(1) from exc
