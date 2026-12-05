"""命令行交互入口。"""

from __future__ import annotations

import argparse
import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from dataclasses import asdict
from uuid import uuid4

from agent.agent import Message, build_system_prompt, chat_once, chat_text_only, load_system_prompt
from agent.context import ContextManager, ContextPolicy
from agent.project_instructions import build_instructions
from agent.skills import render_skill_catalog
from agent.sessions import Session
from agent.memory import MemoryContext, MemoryStore, bind_memory, checked_identifier
from agent.runtime import RuntimeOptions, bind_runtime, runtime_prompt, runtime_turn
from agent.tools.web import checked_hosts
from agent.goal import GoalRunner, PROMPTS
from agent.tools.policy import MAX_TOOL_ROUNDS, bind_round_limit
from agent.request_trace import trace_contents
from agent.trajectory import record_turn

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]


def _memory_context(session: Session) -> MemoryContext:
    selection = session.state.get("memory", {"user_id": "aning", "project_id": None})
    return MemoryContext(**selection, session_id=session.id)


@contextmanager
def _memory_turn(session: Session | None, history: list[Message], record_trajectory=False):
    if session is None:
        if record_trajectory:
            raise ValueError("记录 trajectory 需要 Session。")
        yield
        return
    with runtime_turn(session), bind_memory(MemoryStore(session.workspace / "memory"), _memory_context(session),
                                          history[-1].content, len(history) - 1), \
            record_turn(session, history[-1].content, record_trajectory) as recorder:
        yield recorder


def _load_instructions(
    project_dir: str | None,
    target_dirs: tuple[str, ...],
    root_only: bool,
    disable_skills: bool = False,
    session: Session | None = None,
) -> str:
    base_prompt = load_system_prompt()
    base_prompt += "\n\n" + runtime_prompt()
    if not disable_skills:
        catalog = render_skill_catalog(WORKSPACE_ROOT)
        if catalog:
            base_prompt += "\n\n" + catalog
    if session is not None:
        base_prompt += "\n\n" + session.scope.prompt()
        base_prompt += "\n\n" + _memory_context(session).prompt()
    return build_instructions(
        base_prompt, session.root if session is not None else WORKSPACE_ROOT, project_dir, target_dirs,
        include_project_rules=not root_only,
        workspace_config_root=WORKSPACE_ROOT if session is not None else None,
    )


def _save_turn(session: Session | None, history: list[Message], context: ContextManager | None) -> None:
    if session is not None:
        session.state["history"] = [{"role": m.role, "content": m.content} for m in history]
        session.state["context"] = context.to_state() if context is not None else None
        session.save()
        logging.info("session_save session_id=%s history_messages=%d", session.id, len(history))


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
    if getattr(reply, "model_requests", 0):
        print(f"[主 Agent 请求={reply.model_requests} 本轮总耗时={reply.elapsed_seconds}s]")
    if getattr(reply, "delegated_usage", None):
        print("[子任务用量] " + json.dumps(reply.delegated_usage, ensure_ascii=False))


def _save_metrics(session, reply):
    if session is not None and getattr(reply, "model_requests", 0):
        metrics = {key: asdict(reply)[key] for key in (
            "model_requests", "elapsed_seconds", "prompt_tokens", "completion_tokens", "delegated_usage")}
        (session.control / f"turn-{uuid4()}.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")


def run_single(
    attachments: list[str],
    trace_tools: bool = False,
    project_dir: str | None = None,
    target_dirs: tuple[str, ...] = (".",),
    root_only: bool = False,
    context: ContextManager | None = None,
    disable_skills: bool = False,
    session: Session | None = None,
    router_model: str | None = None,
    router_thinking: str = "default",
    record_trajectory: bool = False,
) -> None:
    user_text = input("你：").strip()
    if not user_text:
        print("请输入一些内容。")
        return

    context_options = {"context": context} if context is not None else {}
    history = [Message(**m) for m in session.state["history"]] if session is not None else []
    history.append(Message(role="user", content=user_text))
    with _memory_turn(session, history, record_trajectory) as recorder:
        request_turn = chat_once
        routing_options = {}
        if recorder is not None:
            routing_options["on_event"] = recorder
        if router_model:
            from agent.routing import routed_chat_once
            request_turn = routed_chat_once
            routing_options.update({"router_model": router_model, "router_thinking": router_thinking,
                                    "allow_direct": project_dir is None})
        reply = request_turn(
            history,
            instructions=_load_instructions(project_dir, target_dirs, root_only, disable_skills, session),
            attachments=attachments,
            trace_tools=trace_tools,
            **context_options,
            **routing_options,
        )
        if recorder is not None:
            recorder.answer(reply.text)
    history.append(Message(role="assistant", content=reply.text))
    _save_turn(session, history, context)
    _save_metrics(session, reply)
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
    session: Session | None = None,
    router_model: str | None = None,
    router_thinking: str = "default",
    record_trajectory: bool = False,
) -> None:
    history = [Message(**m) for m in session.state["history"]] if session is not None else []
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
                project_dir, target_dirs, root_only, disable_skills or disable_tools, session
            )
            request_turn = chat_text_only if disable_tools else chat_once
            context_options = {"context": context} if context is not None else {}
            with _memory_turn(None if disable_tools else session, history, record_trajectory) as recorder:
                if disable_tools:
                    reply = request_turn(history, instructions=instructions, attachments=attachments, **context_options)
                else:
                    routing_options = {}
                    if recorder is not None:
                        routing_options["on_event"] = recorder
                    if router_model:
                        from agent.routing import routed_chat_once
                        request_turn = routed_chat_once
                        routing_options.update({"router_model": router_model, "router_thinking": router_thinking,
                                                "allow_direct": project_dir is None})
                    reply = request_turn(
                        history, instructions=instructions,
                        attachments=attachments, trace_tools=trace_tools, **context_options, **routing_options
                    )
                if recorder is not None:
                    recorder.answer(reply.text)
        except Exception:
            # 当前请求失败时删去尚未得到回答的用户消息，允许用户重试。
            history.pop()
            raise

        history.append(Message(role="assistant", content=reply.text))
        _save_turn(session, history, context)
        _save_metrics(session, reply)
        _show_reply(reply)


def run_goal(session: Session, instructions: str, *, context=None, trace_tools=False,
             limits=None, feedback=None):
    """确认的是 Markdown 计划；之后由阶段调度循环继续推进。"""
    from agent.tools import exec as exec_tools
    if not exec_tools.EXEC_SANDBOX:
        raise ValueError("Goal 需要 EXEC_SANDBOX=true，以保护输入和独立验收的只读范围。")
    runner = GoalRunner(session, instructions, context=context, trace_tools=trace_tools, limits=limits)
    if runner.state is None:
        if feedback:
            raise ValueError("--goal-feedback 需要当前 Session 已有 Goal。")
        runner.start(input("目标：").strip())
    elif feedback:
        runner.revise(feedback)
    while True:
        state = runner.state
        if state["status"] == "done":
            print("助手：" + state["last_verify"]["summary"])
            for path in (state["last_exec"] or {}).get("artifacts", []):
                print(f"[交付文件：{session.root / path}]")
            print("[Goal 已通过验收] " + json.dumps({"used": state["used"], "usage": state["usage"]}, ensure_ascii=False))
            return
        if state["status"] == "awaiting_confirmation":
            print(f"\n[待确认计划：{runner.directory / state['plan_file']}]")
            print(runner.plan())
            choice = input("输入“确认”执行；或输入修改意见重新规划；/exit 退出：").strip()
            if choice in {"/exit", "/quit"}:
                return
            if choice == "确认":
                runner.approve()
            elif choice:
                runner.revise(choice)
            continue
        print(f"[Goal 阶段：{state['phase']}；累计阶段 {state['used']['stages']}/{state['limits']['stages']}]")
        runner.advance()
        if runner.state["status"] in {"blocked", "budget_exhausted"}:
            print(f"[Goal 未完成：{runner.state['status']}] {runner.state['reason']}")
            if runner.state["last_record"]:
                print(f"[阶段记录：{runner.directory / runner.state['last_record']}]")
            return


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="教程中的个人助手")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("single", "chat", "goal"):
        command_parser = subparsers.add_parser(command)
        if command != "goal":
            command_parser.add_argument("--record-trajectory", action="store_true",
                help="记录本轮用户消息、工具参数与结果、最终回答，供 learn 总结；包含任务材料")
            command_parser.add_argument("--route", action="store_true", help="用低成本模型分类，简单独立问题直接回答")
            command_parser.add_argument("--router-model", default=None, help="分类与简单回答的模型；默认取 ROUTER_MODEL")
            command_parser.add_argument("--router-thinking", choices=("default", "off"),
                default=os.getenv("ROUTER_THINKING", "default"), help="分类思考策略；简单回答固定关闭，需 Qwen 扩展")
        command_parser.add_argument("--resume", metavar="UUID", help="继续已有会话；未提供时由 Harness 新建会话并生成 UUID")
        command_parser.add_argument("--web-mode", choices=("off", "snapshot", "online"), default="off",
                                    help="网页工具模式；snapshot 只查固定材料，online 读取公开站点")
        command_parser.add_argument("--web-hosts", nargs="+", default=None,
                                    help="允许读取的明确主机名；默认仍为 Apple 站点")
        command_parser.add_argument("--browser-mode", choices=("off", "demo", "online"), default="off",
                                    help="浏览器工具；demo 使用本地示例网页，online 访问允许的公开站点")
        command_parser.add_argument("--browser-hosts", nargs="+", default=["docs.python.org"],
                                    help="浏览器允许的明确主机名；默认 docs.python.org，不支持通配符")
        command_parser.add_argument("--browser-timeout-ms", type=int, default=8000,
                                    help="单次浏览器等待上限，100—30000 毫秒")
        command_parser.add_argument("--disable-subagents", action="store_true", help="关闭分派工具，进行单 Agent 对照")
        command_parser.add_argument("--subagent-workers", type=int, choices=(1, 2, 3), default=3)
        command_parser.add_argument("--subagent-timeout", type=float, default=180, help="每项子任务运行上限秒数，不含排队")
        command_parser.add_argument("--subagent-context-window", type=int, default=96_000,
                                    help="每项子任务的本地上下文窗口，不能超过服务实际容量")
        command_parser.add_argument("--max-tool-rounds", type=int, default=8, choices=range(1, MAX_TOOL_ROUNDS + 1),
                                    metavar="N", help=f"主 Agent 最多执行的工具轮数，默认 8，上限 {MAX_TOOL_ROUNDS}")
        command_parser.add_argument("--memory-user", metavar="USER", help="本地记忆用户标识；新会话默认 aning，恢复时沿用原值；不是登录凭证")
        command_parser.add_argument("--memory-project", metavar="PROJECT", help="稳定的记忆项目标识，例如 registration；独立于当前会话文件路径")
        command_parser.add_argument(
            "--context-mode", choices=("full", "recent", "summary"),
            help="启用上下文预算；full 保留全文，recent 裁剪旧轮次，summary 整理任务笔记",
        )
        command_parser.add_argument("--context-window", type=int, default=32_000, help="本地上下文预算窗口，不能超过模型实际容量")
        command_parser.add_argument("--output-reserve", type=int, default=2_048, help="每次主请求的最大输出 token 数")
        command_parser.add_argument("--context-margin", type=int, default=1_024, help="预算安全余量")
        command_parser.add_argument("--keep-turns", type=int, default=2, help="整理后保留的完整历史轮数，不含当前任务")
        command_parser.add_argument("--summary-tokens", type=int, help="与 --context-mode 一起设置摘要输出上限；默认 min(768, output-reserve)")
        command_parser.add_argument("--trace-context", action="store_true", help="显式显示完整请求与摘要输入，可能包含个人配置和材料正文")
        command_parser.add_argument(
            "--disable-skills", action="store_true",
            help="不向模型提供 Skill 目录；保留原有文件和命令工具",
        )
        command_parser.add_argument(
            "--project-dir",
            metavar="PATH",
            help="本轮项目目录，相对当前会话工作区；未指定时沿用会话设置或只加载通用根规则",
        )
        command_parser.add_argument(
            "--target-dirs",
            nargs="+",
            default=None,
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
            help="新会话从原始 inputs/ 复制的附件，例如 inputs/a.md inputs/b.md；已有会话沿用副本",
        )
        if command == "chat":
            command_parser.add_argument(
                "--disable-tools",
                action="store_true",
                help="禁用 Agent 工具调用；prompt 可手动提供工具清单，并支持粘贴多行内容",
            )
        if command == "goal":
            command_parser.add_argument("--max-goal-stages", type=int, help="整个 Goal 的累计阶段预算，默认 12")
            command_parser.add_argument("--max-goal-requests", type=int, help="累计主模型请求预算，默认 80")
            command_parser.add_argument("--max-goal-tools", type=int, help="累计工具调用预算，默认 120")
            command_parser.add_argument("--goal-feedback", help="为已有 Goal 补充要求，生成新计划并重新等待确认")
            command_parser.add_argument("--prompt-stage", choices=("plan", "exec", "verify"), default="plan",
                                        help="配合 --print-system-prompt 查看某个阶段的最终提示词")
    lifecycle = subparsers.add_parser("session", help="归档或取消归档已有 Session")
    lifecycle.add_argument("action", choices=("archive", "unarchive"))
    lifecycle.add_argument("session_id")
    learning = subparsers.add_parser("learn", help="从已记录的会话轨迹生成候选 Skill，不自动安装")
    learning.add_argument("--session", required=True, metavar="UUID", help="包含 trajectory 的已有会话")
    learning.add_argument("--name", required=True, help="候选 Skill 的目录名，例如 paper-search")
    learning.add_argument("--revision", type=int, default=1, help="候选版本号，1—999；不覆盖已有版本")
    args = parser.parse_args(argv)
    if args.command == "learn":
        from agent.learning import generate_skill
        try:
            session = Session.resume(WORKSPACE_ROOT, args.session)
            with session.activate([]):
                directory = generate_skill(session, args.name, args.revision)
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        print(f"候选 Skill：{directory / 'SKILL.md'}")
        print(f"经验与来源：{directory / 'reflection.md'}")
        print("尚未安装。查看候选文件后，可将该版本目录复制到公共 skills/ 下。")
        return
    if args.command == "session":
        try:
            Session(WORKSPACE_ROOT, args.session_id).archive(args.action == "archive")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(f"Session {args.session_id}: {args.action}")
        return
    for path in args.attachments:
        relative_path = Path(path)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            parser.error("--attachments 只接受工作区内的相对路径。")

    try:
        router_model = None
        if getattr(args, "record_trajectory", False) and getattr(args, "disable_tools", False):
            raise ValueError("--record-trajectory 用于带工具的任务，不能与 --disable-tools 同用。")
        if args.browser_mode != "off" and (args.command == "goal" or getattr(args, "route", False)
                                            or getattr(args, "disable_tools", False)):
            raise ValueError("Browser Use 仅用于普通 single/chat，不能与 Goal、--route 或 --disable-tools 同用。")
        if args.command != "goal" and args.route:
            router_model = args.router_model or os.getenv("ROUTER_MODEL", "").strip()
            if not router_model or getattr(args, "disable_tools", False):
                raise ValueError("--route 需要配置低成本模型，且不能与 --disable-tools 同时使用。")
        web_hosts = checked_hosts(args.web_hosts) if args.web_hosts else RuntimeOptions().web_hosts
        if args.command == "goal" and any(value is not None and value <= 0 for value in (
                args.max_goal_stages, args.max_goal_requests, args.max_goal_tools)):
            raise ValueError("Goal 预算必须为正整数。")
        if not 0 < args.subagent_timeout <= 600 or args.subagent_context_window < 8192:
            raise ValueError("子任务超时须大于 0 且不超过 600 秒，上下文窗口至少为 8192。")
        for identifier in (args.memory_user, args.memory_project):
            if identifier is not None:
                checked_identifier(identifier)
        # 先校验预算，再创建会话；明确指定 mode 时使用新策略重建上下文选择状态。
        context = None
        if args.context_mode is not None:
            context = ContextManager(ContextPolicy(
                mode=args.context_mode, window=args.context_window, output_reserve=args.output_reserve,
                safety_margin=args.context_margin, keep_turns=args.keep_turns,
                summary_tokens=args.summary_tokens if args.summary_tokens is not None else min(768, args.output_reserve),
            ), trace=args.trace_context)
        options = RuntimeOptions(
            args.web_mode, WORKSPACE_ROOT / "inputs/iphone-research/sources.json",
            args.disable_subagents or args.command == "goal", args.subagent_workers, args.subagent_timeout,
            args.subagent_context_window, args.disable_skills or getattr(args, "disable_tools", False), args.trace_context,
            args.max_tool_rounds,
            web_hosts,
            args.browser_mode, checked_hosts(args.browser_hosts), args.browser_timeout_ms,
        )
        session = Session.resume(WORKSPACE_ROOT, args.resume) if args.resume is not None else Session.create(WORKSPACE_ROOT)
        with session.activate(args.attachments), bind_runtime(options), bind_round_limit(args.max_tool_rounds), trace_contents(args.trace_context):
            selection = session.state.get("memory")
            if selection is None:
                selection = {"user_id": args.memory_user or "aning", "project_id": args.memory_project}
            elif ((args.memory_user is not None and args.memory_user != selection["user_id"])
                  or (args.memory_project is not None and args.memory_project != selection["project_id"])):
                raise ValueError("恢复会话时不能更换记忆用户或项目；请新建会话。")
            MemoryContext(**selection, session_id=session.id)
            session.state["memory"] = selection
            if args.context_mode is None and session.state["context"] is not None:
                context = ContextManager.from_state(session.state["context"], trace=args.trace_context)
            if args.trace_context and context is None:
                parser.error("--trace-context 需要指定 --context-mode，或继续已有上下文策略的 Session。")
            project = session.state["project"] or {
                "project_dir": None, "target_dirs": ["."], "root_only": False}
            if args.project_dir is not None:
                project = {"project_dir": args.project_dir, "target_dirs": args.target_dirs or ["."],
                           "root_only": args.root_only}
            else:
                if args.target_dirs is not None:
                    if project["project_dir"] is None:
                        raise ValueError("没有项目时不能指定项目内的任务目录。")
                    project = {**project, "target_dirs": args.target_dirs}
                if args.root_only:
                    project = {**project, "root_only": True}
            session.state["project"] = project
            session.save()
            instruction_options = {
                "project_dir": project["project_dir"], "target_dirs": tuple(project["target_dirs"]),
                "root_only": project["root_only"], "session": session,
            }
            if args.disable_skills:
                instruction_options["disable_skills"] = True
            if context is not None:
                instruction_options["context"] = context
            if router_model:
                instruction_options["router_model"] = router_model
                instruction_options["router_thinking"] = args.router_thinking
            if getattr(args, "record_trajectory", False):
                instruction_options["record_trajectory"] = True
            attachments = session.state["attachments"]
            if args.print_system_prompt:
                instructions = _load_instructions(
                    project["project_dir"], tuple(project["target_dirs"]), project["root_only"],
                    args.disable_skills or getattr(args, "disable_tools", False), session,
                )
                if args.command == "goal":
                    instructions += "\n\n" + (PROMPTS / f"goal_{args.prompt_stage}.md").read_text(encoding="utf-8")
                print(build_system_prompt(
                    instructions=instructions, attachments=attachments,
                    tool_catalog_in_prompt=getattr(args, "disable_tools", False),
                ), end="")
                return
            print(f"[Session: {session.id} 工作区: {session.root}]")
            if args.command == "goal":
                instructions = _load_instructions(
                    project["project_dir"], tuple(project["target_dirs"]), project["root_only"],
                    args.disable_skills, session,
                )
                limits = {key: value for key, value in {"stages": args.max_goal_stages,
                    "requests": args.max_goal_requests, "tools": args.max_goal_tools}.items() if value is not None}
                run_goal(session, instructions, context=context, trace_tools=args.trace_tools,
                         limits=limits, feedback=args.goal_feedback)
            elif args.command == "single":
                run_single(attachments, trace_tools=args.trace_tools, **instruction_options)
            else:
                run_chat(attachments, disable_tools=args.disable_tools,
                         trace_tools=args.trace_tools, **instruction_options)
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
    except Exception as exc:
        logging.error("运行失败：%s", exc)
        raise SystemExit(1) from exc
