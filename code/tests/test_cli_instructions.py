"""验证现有 single/chat 入口加载分级规则，保留附件与禁用工具模式。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from agent.sessions import Session
from agent.tools.policy import current_round_limit

# 只替代模型传输模块，CLI 和实际指令加载器参与测试。
fake_llm = types.ModuleType("agent.llm")
fake_llm.create_chat_completion = lambda *args, **kwargs: None
previous_llm = sys.modules.get("agent.llm")
sys.modules["agent.llm"] = fake_llm
try:
    from agent import cli
    from agent import agent as agent_module
finally:
    if previous_llm is None:
        del sys.modules["agent.llm"]
    else:
        sys.modules["agent.llm"] = previous_llm


def reply():
    return SimpleNamespace(
        text="完成", tool_calls=(), tool_trace=(), completion_id="test",
        finish_reason="stop", prompt_tokens=1, completion_tokens=1,
    )


def payload(instructions):
    return json.loads(instructions.split("# 本轮工作区与项目指令\n", 1)[1])


class CLIInstructionsTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "AGENTS.md").write_text("通用用户偏好", encoding="utf-8")
        (self.workspace / "inputs").mkdir()
        for name in ("a.md", "b.md"):
            (self.workspace / "inputs" / name).write_text("测试附件", encoding="utf-8")
        self.project = self.workspace / "artifacts/demo"
        (self.project / "src").mkdir(parents=True)
        (self.project / "AGENTS.md").write_text("项目测试要求", encoding="utf-8")
        workspace_patch = patch.object(cli, "WORKSPACE_ROOT", self.workspace)
        workspace_patch.start()
        self.addCleanup(workspace_patch.stop)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_single_loads_root_by_default_and_keeps_attachments(self) -> None:
        with patch("builtins.input", return_value="普通问题"), patch.object(
            cli, "chat_once", return_value=reply()
        ) as model:
            cli.run_single(["inputs/a.md", "inputs/b.md"], trace_tools=True)
        kwargs = model.call_args.kwargs
        self.assertTrue(kwargs["instructions"].startswith(cli.load_system_prompt()))
        self.assertEqual([r["kind"] for r in payload(kwargs["instructions"])["instructions"]], ["workspace"])
        self.assertEqual(kwargs["attachments"], ["inputs/a.md", "inputs/b.md"])
        self.assertTrue(kwargs["trace_tools"])

    def test_context_flags_keep_root_only_and_reuse_manager_across_turns(self) -> None:
        with patch("builtins.input", side_effect=["预算180元", "改成150元", "/exit"]), patch.object(
            cli, "chat_once", return_value=reply()
        ) as model:
            cli.main(["chat", "--context-mode", "summary", "--keep-turns", "1", "--summary-tokens", "1024", "--trace-context"])
        self.assertEqual(model.call_count, 2)
        first, second = [call.kwargs for call in model.call_args_list]
        self.assertIs(first["context"], second["context"])
        self.assertEqual(first["context"].policy.keep_turns, 1)
        self.assertEqual(first["context"].policy.summary_tokens, 1024)
        self.assertTrue(first["context"].trace)
        self.assertEqual([r["kind"] for r in payload(first["instructions"])["instructions"]], ["workspace"])

    def test_invalid_context_policy_stops_before_input(self) -> None:
        with patch("builtins.input") as read, patch.object(cli, "chat_once") as model:
            with self.assertRaises(SystemExit):
                cli.main(["single", "--context-mode", "summary", "--context-window", "10"])
        read.assert_not_called()
        model.assert_not_called()

    def test_project_mode_and_root_only_comparison(self) -> None:
        for root_only, expected in ((False, ["workspace", "project"]), (True, ["workspace"])):
            with self.subTest(root_only=root_only), patch("builtins.input", return_value="项目任务"), patch.object(
                cli, "chat_once", return_value=reply()
            ) as model:
                cli.run_single([], project_dir="artifacts/demo", target_dirs=("src",), root_only=root_only)
            context = payload(model.call_args.kwargs["instructions"])
            self.assertEqual(context["project_dir"], "artifacts/demo")
            self.assertEqual([r["kind"] for r in context["instructions"]], expected)

    def test_chat_reloads_root_and_project_between_user_turns(self) -> None:
        snapshots = []

        def model(messages, **kwargs):
            snapshots.append(kwargs["instructions"])
            (self.workspace / "AGENTS.md").write_text("更新后的用户偏好", encoding="utf-8")
            (self.project / "AGENTS.md").write_text("更新后的项目要求", encoding="utf-8")
            return reply()

        with patch("builtins.input", side_effect=["第一轮", "第二轮", "/exit"]), patch.object(
            cli, "chat_once", side_effect=model
        ):
            cli.run_chat([], project_dir="artifacts/demo", target_dirs=("src",))
        self.assertEqual(len(snapshots), 2)
        before = payload(snapshots[0])["instructions"]
        after = payload(snapshots[1])["instructions"]
        self.assertEqual([r["content"] for r in before], ["通用用户偏好", "项目测试要求"])
        self.assertEqual([r["content"] for r in after], ["更新后的用户偏好", "更新后的项目要求"])

    def test_disable_tools_keeps_multiline_input_and_loads_rules(self) -> None:
        readline = SimpleNamespace(parse_and_bind=lambda setting: None)
        with patch.dict(sys.modules, {"readline": readline}), patch(
            "builtins.input", side_effect=["第一行\n第二行", "/exit"]
        ), patch.object(cli, "chat_text_only", return_value=reply()) as text_model, patch.object(
            cli, "chat_once"
        ) as tool_model:
            cli.run_chat([], disable_tools=True)
        tool_model.assert_not_called()
        self.assertEqual(text_model.call_args.args[0][0].content, "第一行\n第二行")
        self.assertEqual(payload(text_model.call_args.kwargs["instructions"])["project_dir"], None)

    def test_invalid_scope_fails_before_model_request(self) -> None:
        with patch("builtins.input", return_value="任务"), patch.object(cli, "chat_once") as model:
            with self.assertRaises(ValueError):
                cli.run_single([], project_dir="../outside")
        model.assert_not_called()

    def test_parser_preserves_old_flags_and_forwards_new_options(self) -> None:
        with patch.object(cli, "run_chat") as run:
            cli.main([
                "chat", "--attachments", "inputs/a.md", "inputs/b.md",
                "--disable-tools", "--trace-tools", "--project-dir", "artifacts/demo",
                "--target-dirs", "src", "--root-only",
            ])
        self.assertEqual(run.call_args.args[0], ["inputs/a.md", "inputs/b.md"])
        kwargs = dict(run.call_args.kwargs)
        self.assertIsInstance(kwargs.pop("session"), Session)
        self.assertEqual(kwargs, {
            "disable_tools": True, "trace_tools": True, "project_dir": "artifacts/demo",
            "target_dirs": ("src",), "root_only": True,
        })

    def test_all_cli_entries_accept_and_bind_hundred_rounds(self):
        for command in ("single", "chat", "goal"):
            observed = []
            with self.subTest(command=command), patch.object(cli, f"run_{command}", side_effect=lambda *args, **kwargs:
                    observed.append(current_round_limit())):
                cli.main([command, "--max-tool-rounds", "100"])
            self.assertEqual(observed, [100])
        for value in ("0", "101"):
            with self.subTest(value=value), patch("builtins.input") as read, \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(["goal", "--max-tool-rounds", value])
            read.assert_not_called()

    def test_preview_matches_actual_system_message_without_input_or_api_call(self) -> None:
        cases = [
            ["single"],
            ["single", "--project-dir", "artifacts/demo", "--target-dirs", "src", "--root-only"],
            ["single", "--project-dir", "artifacts/demo", "--target-dirs", "src", "--attachments", "inputs/a.md"],
            ["chat", "--disable-tools", "--project-dir", "artifacts/demo", "--target-dirs", "src", "--attachments", "inputs/a.md"],
        ]
        completion = SimpleNamespace(
            id="preview-test",
            choices=[SimpleNamespace(
                message=SimpleNamespace(content="完成", tool_calls=[]), finish_reason="stop",
            )],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
        )
        for index, flags in enumerate(cases):
            session_id = str(uuid4())
            session = Session(self.workspace, session_id)
            with session.activate(["inputs/a.md"] if "--attachments" in flags else []):
                project = session.root / "artifacts/demo/src"
                project.mkdir(parents=True)
                (project.parent / "AGENTS.md").write_text("项目测试要求", encoding="utf-8")
            flags = [*flags, "--resume", session_id]
            with self.subTest(flags=flags), patch.object(
                agent_module, "create_chat_completion", return_value=completion
            ) as model:
                preview = io.StringIO()
                with patch("builtins.input", side_effect=AssertionError("预览不应读取输入")), contextlib.redirect_stdout(preview):
                    cli.main([*flags, "--print-system-prompt"])
                model.assert_not_called()
                inputs = ["本轮任务", "/exit"] if flags[0] == "chat" else ["本轮任务"]
                readline = SimpleNamespace(parse_and_bind=lambda setting: None)
                with patch.dict(sys.modules, {"readline": readline}), patch("builtins.input", side_effect=inputs):
                    cli.main(flags)
                model.assert_called_once()
                self.assertEqual(preview.getvalue(), model.call_args.args[0][0]["content"])
                self.assertIn("通用用户偏好", preview.getvalue())
                if "--attachments" in flags:
                    self.assertIn("inputs/a.md", preview.getvalue())
                if "--disable-tools" in flags:
                    self.assertNotIn("tools", model.call_args.kwargs)

    def test_preview_reloads_changed_rules(self) -> None:
        with patch("builtins.input", side_effect=AssertionError("预览不应读取输入")):
            first, second = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(first):
                cli.main(["single", "--print-system-prompt"])
            (self.workspace / "AGENTS.md").write_text("更新后的预览规则", encoding="utf-8")
            with contextlib.redirect_stdout(second):
                cli.main(["single", "--print-system-prompt"])
        self.assertIn("通用用户偏好", first.getvalue())
        self.assertIn("更新后的预览规则", second.getvalue())
        self.assertNotEqual(first.getvalue(), second.getvalue())


if __name__ == "__main__":
    unittest.main()
