"""命令行交互入口。"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from agent.agent import Message, chat_once, chat_text_only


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


def run_single(attachments: list[str], trace_tools: bool = False) -> None:
    user_text = input("你：").strip()
    if not user_text:
        print("请输入一些内容。")
        return

    reply = chat_once(
        [Message(role="user", content=user_text)],
        attachments=attachments,
        trace_tools=trace_tools,
    )
    _show_reply(reply)


def run_chat(
    attachments: list[str], disable_tools: bool = False, trace_tools: bool = False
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
            request_turn = chat_text_only if disable_tools else chat_once
            if disable_tools:
                reply = request_turn(history, attachments=attachments)
            else:
                reply = request_turn(
                    history, attachments=attachments, trace_tools=trace_tools
                )
        except Exception:
            # 当前请求失败时删去尚未得到回答的用户消息，允许用户重试。
            history.pop()
            raise

        _show_reply(reply)
        history.append(Message(role="assistant", content=reply.text))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="教程中的个人助手")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("single", "chat"):
        command_parser = subparsers.add_parser(command)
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
    args = parser.parse_args()
    for path in args.attachments:
        relative_path = Path(path)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            parser.error("--attachments 只接受工作区内的相对路径。")

    try:
        if args.command == "single":
            run_single(args.attachments, trace_tools=args.trace_tools)
        else:
            run_chat(
                args.attachments,
                disable_tools=args.disable_tools,
                trace_tools=args.trace_tools,
            )
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
    except Exception as exc:
        logging.error("运行失败：%s", exc)
        raise SystemExit(1) from exc
