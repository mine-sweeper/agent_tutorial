"""轨迹记录、来源约束和候选 Skill 接回实际加载流程的检查。"""

import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent import cli
from agent import agent as agent_module
from agent.learning import generate_skill, load_trajectory
from agent.sessions import Session
from agent.skills import discover_skills
from agent.tools.files import read_file
from agent.trajectory import MAX_EVENT_CHARS, bounded, record_turn, redact


def completion(text, calls=(), finish=None):
    message = SimpleNamespace(content=text, tool_calls=[SimpleNamespace(
        id=c["id"], function=SimpleNamespace(**c["function"])) for c in calls],
        model_dump=lambda **kwargs: {"role": "assistant", "tool_calls": list(calls)})
    return SimpleNamespace(id="test-completion", usage=None, choices=[SimpleNamespace(
        message=message, finish_reason=finish or ("tool_calls" if calls else "stop"))])


class LearningTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "AGENTS.md").write_text("使用中文", encoding="utf-8")
        self.session = Session.create(self.workspace)

    def record(self):
        with record_turn(self.session, "这次请在 Semantic Scholar 检索。", True) as recorder:
            recorder({"event": "tool", "name": "exec", "call_id": "search-1",
                      "arguments": json.dumps({"command": "curl -s -m 25 'https://api.semanticscholar.org/graph/v1/paper/search?query=agent%20memory&limit=3'"}),
                      "result": json.dumps({"exit_code": 0, "stdout": '{"data": []}',
                                            "stderr": "", "timed_out": False})})
            recorder.answer("这次没有取得匹配结果。")

    def candidate(self, events):
        return {"description": "检索学术论文时可采用的来源限定流程。",
                "lessons": [{"lesson": "在指定来源内检索；未找到须说明。", "scope": "论文检索，尚未确认成功取得结果。",
                             "evidence": [events[0]["id"], events[1]["id"]]}],
                "body": "# 论文检索\n\n搜索与读取限于 Semantic Scholar。找不到就说明；当前用户明确要求优先。"}

    def test_cli_records_correction_and_tools_in_order_and_resumes_without_repeating_history(self):
        call = {"id": "read-1", "type": "function", "function": {
            "name": "read_file", "arguments": '{"path":"inputs/task.md"}'}}
        source = self.workspace / "inputs/task.md"
        source.parent.mkdir()
        source.write_text("一份任务材料", encoding="utf-8")
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input", side_effect=["先读取任务", "这次在 Semantic Scholar 检索。", "/exit"]), \
                patch.object(agent_module, "create_chat_completion", side_effect=[completion(None, [call]),
                    completion("已读取"), completion("尚未检索")]), contextlib.redirect_stdout(io.StringIO()):
            cli.main(["chat", "--record-trajectory", "--disable-subagents", "--attachments", "inputs/task.md"])
        session_id = next((self.workspace / ".session-state").iterdir()).name
        path = self.workspace / ".session-state" / session_id / "trajectory.jsonl"
        events, _ = load_trajectory(path, session_id)
        self.assertEqual([e["event"] for e in events],
                         ["user", "tool", "assistant", "turn_end", "user", "assistant", "turn_end"])
        self.assertEqual(events[1]["result"]["content"], "一份任务材料")
        self.assertEqual(events[4]["content"], "这次在 Semantic Scholar 检索。")
        self.assertEqual(events[-1]["status"], "answered")
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input", return_value="继续"), \
                patch.object(agent_module, "create_chat_completion", return_value=completion("完成")), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(["single", "--resume", session_id, "--record-trajectory", "--disable-subagents"])
        resumed, _ = load_trajectory(path, session_id)
        self.assertEqual(len(resumed), len(events) + 3)
        self.assertEqual(len({e["id"] for e in resumed}), len(resumed))

    def test_recording_is_opt_in_and_preserves_failure(self):
        with self.session.activate([]):
            with record_turn(self.session, "不记录") as recorder:
                self.assertIsNone(recorder)
            path = self.session.control / "trajectory.jsonl"
            self.assertFalse(path.exists())
            with self.assertRaises(RuntimeError), record_turn(self.session, "尝试检索", True) as recorder:
                recorder({"event": "tool", "name": "web_search", "call_id": "fail",
                          "arguments": "{}", "result": '{"error":"超时"}'})
                raise RuntimeError("不应泄露的异常内容")
            events, _ = load_trajectory(path, self.session.id)
            self.assertEqual(events[-1]["status"], "failed")
            self.assertEqual(events[1]["result"]["error"], "超时")
            self.assertNotIn("不应泄露", path.read_text())

    def test_common_secrets_are_redacted_before_truncation(self):
        result = redact({'authorization': 'Bearer private', 'text': 'token=private mail@example.com',
                         'nested': '{"api_key":"private"}'})
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("mail@example.com", json.dumps(result))
        clipped = bounded("x" * MAX_EVENT_CHARS + " password=private")
        self.assertTrue(clipped["truncated"])
        self.assertNotIn("private", json.dumps(clipped))

    def test_curl_exit_zero_and_http_error_body_are_both_preserved(self):
        with self.session.activate([]):
            with record_turn(self.session, "检索论文", True) as recorder:
                recorder({"event": "tool", "name": "exec", "call_id": "curl-1",
                          "arguments": '{"command":"curl -s https://api.semanticscholar.org/graph/v1/paper/search?query=memory"}',
                          "result": json.dumps({"exit_code": 0, "stdout": '{"message":"Too Many Requests","code":"429"}'})})
                recorder.answer("接口返回限流，未取得论文数据。")
            events, _ = load_trajectory(self.session.control / "trajectory.jsonl", self.session.id)
        self.assertEqual(events[1]["result"]["exit_code"], 0)
        self.assertEqual(events[1]["result"]["stdout"]["code"], "429")
        self.assertEqual(events[-1]["status"], "answered")

    def test_generation_is_source_based_candidate_only_and_loads_after_manual_copy(self):
        import shutil
        with self.session.activate([]):
            self.record()
            source = self.session.control / "trajectory.jsonl"
            original = source.read_bytes()
            events, source_hash = load_trajectory(source, self.session.id)
            value = self.candidate(events)
            with patch("agent.learning.create_chat_completion", return_value=completion(json.dumps(value))) as model:
                directory = generate_skill(self.session, "paper-search")
            messages = model.call_args.args[0]
            self.assertIn("这次请在 Semantic Scholar", messages[1]["content"])
            self.assertNotIn("Semantic Scholar", messages[0]["content"])
            self.assertNotIn("tools", model.call_args.kwargs)
            self.assertEqual(source.read_bytes(), original)
            manifest = json.loads((directory / "source.json").read_text())
            self.assertEqual(manifest["status"], "candidate")
            self.assertEqual(manifest["source_sha256"], source_hash)
            self.assertEqual(discover_skills(self.workspace), [])
            shutil.copytree(directory, self.workspace / "skills/paper-search")
            with patch("agent.learning.create_chat_completion") as model, self.assertRaisesRegex(ValueError, "已存在"):
                generate_skill(self.session, "paper-search")
            model.assert_not_called()
        # 新会话通过现有公共 Skill 别名读取；不继承旧历史或候选生成输入。
        with Session.create(self.workspace).activate([]):
            self.assertEqual(discover_skills(self.workspace)[0]["name"], "paper-search")
            self.assertIn("Semantic Scholar", read_file("skills/paper-search/SKILL.md"))

    def test_invalid_or_truncated_model_output_never_installs_a_candidate(self):
        with self.session.activate([]):
            self.record()
            events, _ = load_trajectory(self.session.control / "trajectory.jsonl", self.session.id)
            value = self.candidate(events)
            value["lessons"][0]["evidence"] = ["invented-id"]
            for answer in (completion("{}"), completion(json.dumps(value)), completion("partial", finish="length")):
                with self.subTest(answer=answer.choices[0].finish_reason), \
                        patch("agent.learning.create_chat_completion", return_value=answer), self.assertRaises(ValueError):
                    generate_skill(self.session, "paper-search")
            self.assertFalse((self.session.root / "artifacts/learned-skills/paper-search/v1").exists())

    def test_source_requires_actual_tools_and_rejects_malformed_or_foreign_events(self):
        with self.session.activate([]):
            path = self.session.control / "trajectory.jsonl"
            with record_turn(self.session, "仅聊天", True) as recorder:
                recorder.answer("答复")
            with self.assertRaisesRegex(ValueError, "实际工具"):
                load_trajectory(path, self.session.id)
            self.record()
            with self.assertRaisesRegex(ValueError, "归属"):
                load_trajectory(path, "another-session")
            with path.open("a") as stream:
                stream.write('{"partial":')
            with self.assertRaisesRegex(ValueError, "完整"):
                load_trajectory(path, self.session.id)

    def test_output_symlink_cannot_escape_artifacts(self):
        with self.session.activate([]):
            self.record()
            outside = self.workspace / "outside"
            outside.mkdir()
            (self.session.root / "artifacts/learned-skills").symlink_to(outside, target_is_directory=True)
            with patch("agent.learning.create_chat_completion") as model, self.assertRaises(ValueError):
                generate_skill(self.session, "paper-search")
            model.assert_not_called()

    def test_cli_learn_keeps_chat_history_and_creates_new_revision(self):
        with self.session.activate([]):
            self.record()
            events, _ = load_trajectory(self.session.control / "trajectory.jsonl", self.session.id)
            value = self.candidate(events)
            self.session.state["history"] = [{"role": "user", "content": "旧问题"}]
            self.session.save()
        saved = (self.session.control / "state.json").read_bytes()
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input", side_effect=AssertionError("learn 不应读取聊天输入")), \
                patch("agent.learning.create_chat_completion", return_value=completion(json.dumps(value))) as model, \
                contextlib.redirect_stdout(io.StringIO()):
            for revision in (1, 2):
                cli.main(["learn", "--session", self.session.id, "--name", "paper-search", "--revision", str(revision)])
        self.assertEqual(model.call_count, 2)
        self.assertEqual((self.session.control / "state.json").read_bytes(), saved)
        for revision in (1, 2):
            self.assertTrue((self.session.root / f"artifacts/learned-skills/paper-search/v{revision}/SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
