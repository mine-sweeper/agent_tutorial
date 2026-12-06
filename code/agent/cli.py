"""命令行交互。以后增加 HTTP 服务时，保留 LLM 适配层即可复用模型调用。"""

from __future__ import annotations

import logging
import sys

from agent.llm import Message, chat_once


def run_single() -> None:
    user_text = input("你：").strip()
    if not user_text:
        print("请输入一些内容。")
        return

    reply = chat_once([Message(role="user", content=user_text)])
    print(f"助手：{reply.text}")
    print(
        f"\n[completion_id={reply.completion_id} finish_reason={reply.finish_reason} "
        f"prompt_tokens={reply.prompt_tokens} completion_tokens={reply.completion_tokens}]"
    )


def run_chat() -> None:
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
            reply = chat_once(history)
        except Exception:
            # 当前请求失败时删去尚未得到回答的用户消息，允许用户重试。
            history.pop()
            raise

        print(f"助手：{reply.text}")
        print(
            f"[本轮 completion_id={reply.completion_id} finish_reason={reply.finish_reason} "
            f"prompt_tokens={reply.prompt_tokens} completion_tokens={reply.completion_tokens}]"
        )
        history.append(Message(role="assistant", content=reply.text))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if len(sys.argv) != 2 or sys.argv[1] not in {"single", "chat"}:
        print("用法：python -m agent single | chat")
        raise SystemExit(2)

    try:
        if sys.argv[1] == "single":
            run_single()
        else:
            run_chat()
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
    except Exception as exc:
        logging.error("运行失败：%s", exc)
        raise SystemExit(1) from exc
