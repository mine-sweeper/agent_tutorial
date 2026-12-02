"""会话先后运行、恢复、路径权限、互斥和沙盒挂载的回归检查。"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from agent import agent as agent_module
from agent import cli
from agent.context import ContextManager, ContextPolicy
from agent.sessions import Session
from agent.tools import execute_tool
from agent.tools import exec as exec_tools
from agent.workspace import current_scope


def session_uuid(label):
    return str(uuid5(NAMESPACE_URL, "agent-tutorial-test/" + label))


def completion(text="完成", calls=()):
    payload = {"role": "assistant", "tool_calls": list(calls)}
    message = SimpleNamespace(
        content=text, tool_calls=[SimpleNamespace(id=c["id"], function=SimpleNamespace(**c["function"])) for c in calls],
        model_dump=lambda **kwargs: payload,
    )
    return SimpleNamespace(id="session-test", usage=None, choices=[SimpleNamespace(
        message=message, finish_reason="tool_calls" if calls else "stop")])


def call(name, **arguments):
    return {"id": name, "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}


class SessionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "AGENTS.md").write_text("默认中文", encoding="utf-8")
        for name, text in (("garden", "花园活动，12人，180元"), ("reading", "读书活动，8人，64元")):
            source = self.workspace / f"inputs/{name}/report.md"
            source.parent.mkdir(parents=True)
            source.write_text(text, encoding="utf-8")
        skill = self.workspace / "skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: demo\ndescription: 演示方法\n---\n公共步骤", encoding="utf-8")

    def test_copies_only_selected_attachments_and_reopen_preserves_snapshot(self):
        session = Session(self.workspace, session_uuid("garden"))
        with session.activate(["inputs/garden/report.md"]):
            self.assertEqual({p.name for p in session.root.iterdir()}, {"inputs", "artifacts", "tmp"})
            self.assertFalse((session.root / "inputs/reading").exists())
            self.assertFalse((session.root / "state.json").exists())
        (self.workspace / "inputs/garden/report.md").write_text("原始附件已变化", encoding="utf-8")
        with session.activate(["inputs/garden/report.md"]):
            self.assertEqual((session.root / "inputs/garden/report.md").read_text(), "花园活动，12人，180元")
        with self.assertRaisesRegex(ValueError, "不重新导入"), session.activate(["inputs/reading/report.md"]):
            pass

    def test_sequential_sessions_have_independent_same_named_outputs(self):
        for name, text in (("garden", "花园总结"), ("reading", "读书总结")):
            with Session(self.workspace, session_uuid(name)).activate([f"inputs/{name}/report.md"]):
                self.assertNotIn("error", json.loads(execute_tool("write_file", {
                    "path": "artifacts/summary.md", "content": text})))
        for name, text in (("garden", "花园总结"), ("reading", "读书总结")):
            with Session(self.workspace, session_uuid(name)).activate([]):
                result = json.loads(execute_tool("read_file", {"path": "artifacts/summary.md"}))
                self.assertEqual(result["content"], text)
        self.assertIsNone(current_scope())

    def test_file_tools_reject_other_sessions_control_files_and_symlinks(self):
        other = Session(self.workspace, session_uuid("other"))
        with other.activate(["inputs/reading/report.md"]):
            pass
        with Session(self.workspace, session_uuid("mine")).activate(["inputs/garden/report.md"]) as mine:
            (mine.root / "inputs/leak").symlink_to(other.root / "inputs/reading/report.md")
            (mine.root / "artifacts/leak").symlink_to(self.workspace / "skills/demo/SKILL.md")
            for path in (f"../{other.id}/inputs/reading/report.md", str(other.root / "inputs/reading/report.md"),
                         "inputs/leak", f"../../.session-state/{other.id}/state.json"):
                with self.subTest(path=path):
                    self.assertIn("error", json.loads(execute_tool("read_file", {"path": path})))
            for path in ("inputs/new.md", "tmp/new.md", "skills/demo/SKILL.md", "artifacts/leak"):
                with self.subTest(path=path):
                    self.assertIn("error", json.loads(execute_tool("write_file", {"path": path, "content": "bad"})))
            public = json.loads(execute_tool("read_file", {"path": "skills/demo/SKILL.md"}))
            self.assertIn("公共步骤", public["content"])
            (self.workspace / "skills/demo/leak").symlink_to(other.root / "inputs/reading/report.md")
            self.assertIn("error", json.loads(execute_tool("read_file", {"path": "skills/demo/leak"})))

    def test_invalid_id_attachment_and_symlink_parent_fail_before_creation(self):
        for name in (None, "garden", "reading", "../escape", "", "/abs", "a/b", "a\nb", "x" * 65, str(uuid4()).replace("-", "")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Session(self.workspace, name)
        for path in ("AGENTS.md", "inputs/../AGENTS.md", "/etc/passwd", "inputs/missing.md"):
            session = Session(self.workspace, session_uuid("invalid"))
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)), session.activate([path]):
                pass
            self.assertFalse(session.root.exists())
        (self.workspace / "inputs/leak.md").symlink_to(self.workspace / "AGENTS.md")
        with self.assertRaises(ValueError), Session(self.workspace, session_uuid("invalid")).activate(["inputs/leak.md"]):
            pass
        (self.workspace / "sessions").mkdir(exist_ok=True)
        (self.workspace / f"sessions/{session_uuid('alias')}").symlink_to(self.workspace / "inputs", target_is_directory=True)
        with self.assertRaises(ValueError):
            Session(self.workspace, session_uuid("alias"))

    def test_busy_session_archive_unarchive_and_exception_release(self):
        session = Session(self.workspace, session_uuid("locked"))
        with session.activate([]):
            with self.assertRaisesRegex(ValueError, "另一个进程"), Session(self.workspace, session_uuid("locked")).activate([]):
                pass
            with self.assertRaisesRegex(ValueError, "另一个进程"):
                Session(self.workspace, session_uuid("locked")).archive(True)
        session.archive(True)
        with self.assertRaisesRegex(ValueError, "已归档"), session.activate([]):
            pass
        session.archive(False)
        with self.assertRaises(RuntimeError), session.activate([]):
            raise RuntimeError("模拟退出")
        with session.activate([]):
            self.assertFalse(session.state["archived"])
        self.assertIsNone(current_scope())

    def test_context_notes_and_compacted_prefix_continue_after_reload(self):
        records = [{"role": "user", "content": "预算180"}, {"role": "assistant", "content": "收到"}]
        notes = {"goal": "花园活动", "constraints": ["预算180"], "facts": [], "decisions": [], "open_questions": []}
        manager = ContextManager(ContextPolicy(mode="summary", keep_turns=0))
        manager.prepare([{"role": "system", "content": "规则"}, *records,
                         {"role": "user", "content": "改成150"}], (), lambda *a, **k: completion(json.dumps(notes)))
        records += [{"role": "user", "content": "改成150"}, {"role": "assistant", "content": "新预算150"}]
        session = Session(self.workspace, session_uuid("notes"))
        with session.activate([]):
            session.state["history"] = records
            session.state["context"] = manager.to_state()
            session.save()
        with Session(self.workspace, session_uuid("notes")).activate([]) as restored:
            context = ContextManager.from_state(restored.state["context"])
            seen = []

            def summarize(messages, **options):
                seen.append(json.loads(messages[1]["content"]))
                return completion(json.dumps({**notes, "constraints": ["预算150"]}))

            selected = context.prepare([{"role": "system", "content": "规则"}, *restored.state["history"],
                                        {"role": "user", "content": "保留人数"}], (), summarize)
            self.assertEqual(seen[0]["previous_notes"], notes)
            self.assertEqual(context.removed, 4)
            self.assertIn("预算150", selected[1]["content"])
        with Session(self.workspace, session_uuid("fresh")).activate([]) as fresh:
            self.assertEqual(fresh.state["history"], [])
            self.assertIsNone(fresh.state["context"])

    def test_cli_real_tools_sequential_sessions_and_return_to_first(self):
        snapshots = []
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), contextlib.redirect_stdout(io.StringIO()):
            for name, text in (("garden", "花园总结：12人，180元"), ("reading", "读书总结：8人，64元")):
                with Session(self.workspace, session_uuid(name)).activate([f"inputs/{name}/report.md"]):
                    pass
                responses = [completion(None, [call("read_file", path=f"inputs/{name}/report.md")]),
                             completion(None, [call("write_file", path="artifacts/summary.md", content=text)]),
                             completion(text)]

                def model(messages, **options):
                    snapshots.append(copy.deepcopy(messages))
                    return responses.pop(0)

                with patch("builtins.input", return_value="整理本次材料并保存"), \
                        patch.object(agent_module, "create_chat_completion", side_effect=model):
                    cli.main(["single", "--resume", session_uuid(name), "--attachments", f"inputs/{name}/report.md", "--trace-tools"])
            with patch("builtins.input", return_value="上一项活动有多少人？"), \
                    patch.object(agent_module, "create_chat_completion", return_value=completion("12人")) as model:
                cli.main(["single", "--resume", session_uuid("garden")])
                request = model.call_args.args[0]
                self.assertIn("花园总结", request[2]["content"])
                self.assertNotIn("读书总结", json.dumps(request, ensure_ascii=False))
        for name in ("garden", "reading"):
            self.assertIn(session_uuid(name), (self.workspace / f".session-state/{session_uuid(name)}/trace.log").read_text())
        self.assertIn("读书活动，8人，64元", snapshots[4][-1]["content"])
        self.assertNotIn("花园总结", json.dumps(snapshots[3], ensure_ascii=False))

    def test_preview_matches_live_session_prompt_and_never_calls_model(self):
        with Session(self.workspace, session_uuid("preview")).activate(["inputs/garden/report.md"]):
            pass
        flags = ["single", "--resume", session_uuid("preview"), "--attachments", "inputs/garden/report.md"]
        output = io.StringIO()
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch.object(agent_module, "create_chat_completion", return_value=completion()) as model:
            with patch("builtins.input", side_effect=AssertionError("不应读取输入")), contextlib.redirect_stdout(output):
                cli.main([*flags, "--print-system-prompt"])
            model.assert_not_called()
            with patch("builtins.input", return_value="整理"), contextlib.redirect_stdout(io.StringIO()):
                cli.main(flags)
            self.assertEqual(output.getvalue(), model.call_args.args[0][0]["content"])
            self.assertIn(str(self.workspace / "sessions" / session_uuid("preview")), output.getvalue())
            self.assertIn("skills/demo/SKILL.md", output.getvalue())

    def test_cli_rejects_target_dirs_without_project_before_reading_input(self):
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input") as read, patch.object(agent_module, "create_chat_completion") as model:
            with self.assertRaises(SystemExit):
                cli.main(["single", "--target-dirs", "src"])
            read.assert_not_called()
            model.assert_not_called()

    def test_new_commands_generate_and_display_distinct_uuid_sessions(self):
        created = set()
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch.object(agent_module, "create_chat_completion", return_value=completion()) as model:
            for flags, inputs in ((["single"], ["问题"]), (["chat"], ["问题", "/exit"]),
                                  (["single", "--print-system-prompt"], [])):
                output = io.StringIO()
                with self.subTest(flags=flags), patch("builtins.input", side_effect=inputs), contextlib.redirect_stdout(output):
                    cli.main(flags)
                identifiers = {p.name for p in (self.workspace / "sessions").iterdir()}
                new = identifiers - created
                self.assertEqual(len(new), 1)
                session_id = new.pop()
                self.assertEqual(UUID(session_id).version, 4)
                self.assertIn(session_id, output.getvalue())
                state = json.loads((self.workspace / ".session-state" / session_id / "state.json").read_text())
                self.assertEqual(state["session_id"], session_id)
                self.assertEqual(len(state["history"]), 0 if not inputs else 2)
                created = identifiers
            self.assertEqual(model.call_count, 2)

    def test_resume_unknown_uuid_fails_without_creating_state_or_reading_input(self):
        session_id = str(uuid4())
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input") as read, patch.object(agent_module, "create_chat_completion") as model:
            with self.assertRaises(SystemExit):
                cli.main(["single", "--resume", session_id])
            read.assert_not_called()
            model.assert_not_called()
            self.assertFalse((self.workspace / "sessions").exists())
            self.assertFalse((self.workspace / ".session-state").exists())

    def test_invalid_resume_id_is_rejected_before_input_or_state_creation(self):
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input") as read, patch.object(agent_module, "create_chat_completion") as model:
            for session_id in ("garden", ""):
                with self.subTest(session_id=session_id), self.assertRaises(SystemExit):
                    cli.main(["single", "--resume", session_id])
            read.assert_not_called()
            model.assert_not_called()
            self.assertFalse((self.workspace / "sessions").exists())

    def test_sandbox_mounts_only_current_session_and_readonly_skills_without_outer_proc(self):
        session = Session(self.workspace, session_uuid("mounts"))
        process = SimpleNamespace(pid=1, returncode=0, wait=lambda **kwargs: 0)
        with session.activate([]), patch.object(exec_tools.subprocess, "Popen", return_value=process) as popen:
            result = json.loads(exec_tools._run_sandbox("pwd"))
        invocation = popen.call_args.args[0]
        binds = [(invocation[i], invocation[i + 1], invocation[i + 2]) for i in range(len(invocation))
                 if invocation[i] in ("--bind", "--ro-bind")]
        self.assertIn(("--bind", str(session.root), str(session.root)), binds)
        self.assertIn(("--ro-bind", str(self.workspace / "skills"), str(self.workspace / "skills")), binds)
        sources = {source for _, source, _ in binds}
        self.assertNotIn(str(self.workspace), sources)
        self.assertNotIn(str(self.workspace / "sessions"), sources)
        self.assertNotIn(str(self.workspace / "inputs"), sources)
        self.assertNotIn("/proc", sources)
        self.assertEqual(result["cwd"], str(session.root))


if __name__ == "__main__":
    unittest.main()
