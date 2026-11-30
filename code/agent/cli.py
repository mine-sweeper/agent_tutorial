"""命令行交互。以后增加 HTTP 服务时，保留 LLM 适配层即可复用模型调用。"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from agent.llm import Message, chat_once


def _show_reply(reply) -> None:
    print(f"助手：{reply.text}")
    if reply.tool_calls:
        print(f"[本轮工具调用：{', '.join(reply.tool_calls)}]")
    print(
        f"[response_id={reply.response_id} status={reply.status} "
        f"input_tokens={reply.input_tokens} output_tokens={reply.output_tokens}]"
    )


def run_single(attachments: list[str]) -> None:
    user_text = input("你：").strip()
    if not user_text:
        print("请输入一些内容。")
        return

    reply = chat_once([Message(role="user", content=user_text)], attachments=attachments)
    _show_reply(reply)


def run_chat(attachments: list[str]) -> None:
    # 本地变量是本次终端会话的对话历史；程序退出后它就消失。
    history: list[Message] = []
    print("多轮对话已开始。输入 /exit 结束。")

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
            reply = chat_once(history, attachments=attachments)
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
            "--attachments",
            nargs="+",
            default=[],
            metavar="PATH",
            help="本轮可读取的工作区相对路径，例如 inputs/weekend-events.md",
        )
    args = parser.parse_args()
    for path in args.attachments:
        relative_path = Path(path)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            parser.error("--attachments 只接受工作区内的相对路径。")

    try:
        if args.command == "single":
            run_single(args.attachments)
        else:
            run_chat(args.attachments)
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
    except Exception as exc:
        logging.error("运行失败：%s", exc)
        raise SystemExit(1) from exc
