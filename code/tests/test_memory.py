"""文件记忆与真实工具链路；模型传输使用固定响应，不依赖在线模型。"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from agent import agent as agent_module
from agent import cli
from agent.memory import MemoryContext, MemoryFailure, MemoryStore, bind_memory, current_memory
from agent.sessions import Session
from agent.tools import execute_tool
from agent.tools import exec as exec_tools


def completion(calls=()):
    payload = {"role": "assistant", "tool_calls": list(calls)}
    message = SimpleNamespace(content="完成", tool_calls=[SimpleNamespace(
        id=c["id"], function=SimpleNamespace(**c["function"])) for c in calls],
        model_dump=lambda **kwargs: payload)
    return SimpleNamespace(id="memory-test", usage=None, choices=[SimpleNamespace(
        message=message, finish_reason="tool_calls" if calls else "stop")])


def call(name, **arguments):
    return {"id": str(uuid4()), "type": "function", "function": {
        "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}


class MemoryStoreTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.store = MemoryStore(self.workspace / "memory")
        self.context = MemoryContext("aning", "registration", str(uuid4()))
        self.source = {"kind": "user_message", "session_id": self.context.session_id,
                       "message_index": 0, "user_text": "记住测试命令，今天只看导入模块。"}

    def add(self, scope="project", key="test_command", content="测试使用 unittest"):
        return self.store.add(self.context, scope, key, content, self.source)["memory"]

    def test_persistence_scopes_and_source_are_distinct(self):
        record = self.add()
        raw_path = next(self.store.root.rglob("*.json"))
        raw = json.loads(raw_path.read_text())
        self.assertEqual(raw["source"]["user_text"], self.source["user_text"])
        self.assertIsNone(raw["session_id"])
        self.assertEqual(raw["source"]["session_id"], self.context.session_id)
        new = MemoryContext("aning", "registration", str(uuid4()))
        self.assertEqual(MemoryStore(self.store.root).search(new, "project", "测试")["memories"][0]["id"], record["id"])
        for other in (MemoryContext("aning", "other", str(uuid4())), MemoryContext("other", "registration", str(uuid4()))):
            with patch.object(self.store, "_read", wraps=self.store._read) as read:
                self.assertEqual(self.store.search(other, "project")["memories"], [])
                read.assert_not_called()
        self.add("user", "date_format", "日期用中文")
        self.add("session", "current_fact", "本会话事实")
        self.assertEqual(len(self.store.search(new, "user")["memories"]), 1)
        self.assertEqual(self.store.search(new, "session")["memories"], [])
        self.assertEqual(len(self.store.search(self.context, "session")["memories"]), 1)
        self.assertNotIn("user_text", self.store.search(new, "project")["memories"][0]["source"])

    def test_duplicate_conflict_update_and_delete(self):
        old = self.add()
        result = self.store.add(self.context, "project", "test_command", old["content"], self.source)
        self.assertFalse(result["created"])
        self.assertEqual(len(list(self.store.root.rglob("*.json"))), 1)
        with self.assertRaises(MemoryFailure) as error:
            self.add(content="改用 pytest")
        self.assertEqual(error.exception.result["error"], "key_conflict")
        new = self.store.update(self.context, "project", old["id"], "改用 pytest", 1, self.source)["memory"]
        self.assertEqual(new["id"], old["id"])
        self.assertEqual(new["created_at"], old["created_at"])
        self.assertEqual(new["revision"], 2)
        for operation in (lambda: self.store.update(self.context, "project", old["id"], "旧值", 1, self.source),
                          lambda: self.store.delete(self.context, "project", old["id"], 1)):
            with self.assertRaises(MemoryFailure) as error:
                operation()
            self.assertEqual(error.exception.result["error"], "revision_conflict")
        self.assertTrue(self.store.delete(self.context, "project", old["id"], 2)["deleted"])
        self.assertEqual(self.store.search(self.context, "project")["memories"], [])

    def test_concurrent_updates_only_one_revision_wins(self):
        record = self.add()
        barrier = threading.Barrier(2)

        def update(value):
            barrier.wait(timeout=5)
            try:
                self.store.update(self.context, "project", record["id"], value, 1, self.source)
                return "updated"
            except MemoryFailure as error:
                return error.result["error"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, ["命令甲", "命令乙"]))
        self.assertCountEqual(results, ["updated", "revision_conflict"])
        self.assertEqual(self.store.search(self.context, "project")["memories"][0]["revision"], 2)

    def test_atomic_failure_keeps_old_record_and_cleans_temporary(self):
        record = self.add()
        with patch("agent.memory.os.replace", side_effect=OSError("模拟磁盘故障")):
            with self.assertRaises(OSError):
                self.store.update(self.context, "project", record["id"], "新值", 1, self.source)
        result = self.store.search(self.context, "project")["memories"][0]
        self.assertEqual(result["content"], record["content"])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(list(self.store.root.rglob("*.tmp")), [])

    def test_pagination_keyword_and_budget(self):
        for index in range(15):
            self.add(key=f"topic_{index}", content="测试 " + "文" * 995)
        offset, ids = 0, set()
        while True:
            result = self.store.search(self.context, "project", "测试", 10, offset)
            self.assertLessEqual(len(json.dumps(result["memories"], ensure_ascii=False)), 12_100)
            page = {r["id"] for r in result["memories"]}
            self.assertFalse(ids & page)
            ids |= page
            if not result["has_more"]:
                break
            self.assertGreater(result["next_offset"], offset)
            offset = result["next_offset"]
        self.assertEqual(len(ids), 15)
        self.assertEqual(self.store.search(self.context, "project", "no_match")["memories"], [])

    def test_paths_symlinks_corruption_and_owner_checks(self):
        for identifier in ("../other", "/abs", "", "a/b"):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                MemoryContext(identifier, "registration", self.context.session_id)
        with self.assertRaises(ValueError):
            self.store.search(MemoryContext("aning", None, self.context.session_id), "project")
        record = self.add()
        directory = self.store.root / "users/aning/projects/registration"
        file = directory / f"{record['id']}.json"
        original = file.read_text()
        for text in ("broken", json.dumps({**json.loads(original), "user_id": "other"})):
            file.write_text(text)
            with self.assertRaises(MemoryFailure):
                self.store.search(self.context, "project")
        file.unlink()
        external = self.workspace / "external.json"
        external.write_text(original)
        file.symlink_to(external)
        with self.assertRaises(MemoryFailure):
            self.store.search(self.context, "project")
        with self.assertRaises(ValueError):
            self.store.delete(self.context, "project", "../escape", 1)
        alias = self.workspace / "alias"
        alias.symlink_to(self.store.root)
        with self.assertRaises(ValueError):
            MemoryStore(alias)
        with self.assertRaises(MemoryFailure) as error:
            self.store.delete(self.context, "user", record["id"], 1)
        self.assertEqual(error.exception.result["error"], "not_found")

    def test_root_directory_and_lock_symlinks_are_rejected(self):
        root = self.workspace / "outside"
        root.mkdir()
        for relative in ("users", "users/aning", "users/aning/memory.lock", "users/aning/projects"):
            with self.subTest(relative=relative):
                with tempfile.TemporaryDirectory(dir=self.workspace) as temp:
                    store = MemoryStore(Path(temp) / "memory")
                    link = store.root / relative
                    link.parent.mkdir(parents=True, exist_ok=True)
                    link.symlink_to(root)
                    with self.assertRaises((ValueError, OSError)):
                        store.search(self.context, "project")
        self.assertEqual(list(root.iterdir()), [])

    def test_invalid_parameters_and_no_unbound_or_forged_access(self):
        result = json.loads(execute_tool("memory_search", {"scope": "user", "query": ""}))
        self.assertIn("error", result)
        with bind_memory(self.store, self.context, self.source["user_text"], 0):
            for arguments in ({"scope": "user", "query": "", "user_id": "other"},
                              {"scope": "user", "query": "", "limit": True},
                              {"scope": "project", "query": "", "offset": -1}):
                self.assertIn("error", json.loads(execute_tool("memory_search", arguments)))
            for content in ("", "x" * 1001):
                self.assertIn("error", json.loads(execute_tool("memory_add", {
                    "scope": "project", "key": "test_command", "content": content})))
        with self.assertRaises(ValueError):
            current_memory()


class MemoryCLITest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "AGENTS.md").write_text("当前用户的本地配置", encoding="utf-8")
        patcher = patch.object(cli, "WORKSPACE_ROOT", self.workspace)
        patcher.start()
        self.addCleanup(patcher.stop)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def run_turn(self, flags, text, calls=()):
        snapshots = []
        responses = [completion(calls), completion()] if calls else [completion()]

        def model(messages, **kwargs):
            snapshots.append(json.loads(json.dumps(messages)))
            return responses.pop(0)

        with patch("builtins.input", return_value=text), patch.object(agent_module, "create_chat_completion", side_effect=model):
            cli.main(["single", *flags, "--trace-tools"])
        return snapshots

    def states(self):
        return [json.loads(p.read_text()) for p in (self.workspace / ".session-state").glob("*/state.json")]

    def test_search_injects_only_matching_records_into_next_model_context(self):
        flags = ["--memory-project", "registration", "--context-mode", "recent"]
        remembered = "项目测试命令为 python -m pytest tests -q"
        unrelated = "发布安排是每周五下午"
        self.run_turn(flags, "记住测试命令和发布安排", [
            call("memory_add", scope="project", key="test_command", content=remembered),
            call("memory_add", scope="project", key="release_schedule", content=unrelated),
        ])
        search = call("memory_search", scope="project", query="测试", limit=5, offset=0)
        requests = self.run_turn(flags, "帮我确认项目测试方式，不要执行命令", [search])
        self.assertEqual(len(requests), 2)
        self.assertNotIn(remembered, json.dumps(requests[0], ensure_ascii=False))
        self.assertEqual(requests[0][0], requests[1][0])  # 记忆不拼进固定 system 消息。
        result = requests[1][-1]
        self.assertEqual(result["role"], "tool")
        self.assertEqual(result["tool_call_id"], search["id"])
        self.assertEqual([r["content"] for r in json.loads(result["content"])["memories"]], [remembered])
        self.assertNotIn(unrelated, json.dumps(requests[1], ensure_ascii=False))
        self.assertEqual(len(self.states()), 2)

    def test_real_loop_cross_session_update_delete_and_resume(self):
        flags = ["--memory-user", "aning", "--memory-project", "registration"]
        self.run_turn(flags, "记住测试命令。今天只检查导入模块。", [call("memory_add", scope="project",
            key="test_command", content="测试用 unittest")])
        first_id = self.states()[0]["session_id"]
        snapshots = self.run_turn(flags, "查之前的命令，不执行", [call("memory_search", scope="project", query="测试", limit=5, offset=0)])
        tool_result = snapshots[1][-1]
        self.assertEqual(tool_result["role"], "tool")
        record = json.loads(tool_result["content"])["memories"][0]
        self.assertEqual(record["content"], "测试用 unittest")
        self.assertNotIn("今天只检查", json.dumps(snapshots))
        self.assertEqual(len(self.states()), 2)
        self.run_turn(["--resume", first_id], "把记忆里的命令更新成 pytest", [call("memory_update", scope="project",
            id=record["id"], content="测试用 pytest", expected_revision=1)])
        snapshots = self.run_turn(flags, "查当前记录", [call("memory_search", scope="project", query="测试", limit=5, offset=0)])
        updated = json.loads(snapshots[1][-1]["content"])["memories"][0]
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["source"]["message_index"], 2)
        self.run_turn(flags, "忘掉测试命令", [call("memory_delete", scope="project", id=record["id"], expected_revision=2)])
        snapshots = self.run_turn(flags, "再次查找", [call("memory_search", scope="project", query="测试", limit=5, offset=0)])
        self.assertEqual(json.loads(snapshots[1][-1]["content"])["memories"], [])

    def test_preview_identity_is_persisted_and_resume_cannot_switch(self):
        with patch("builtins.input") as read, patch.object(agent_module, "create_chat_completion") as model:
            cli.main(["single", "--memory-user", "alice", "--memory-project", "demo", "--print-system-prompt"])
            state = self.states()[0]
            self.assertEqual(state["memory"], {"user_id": "alice", "project_id": "demo"})
            for flags in (["--memory-user", "bob"], ["--memory-project", "other"]):
                with self.assertRaises(SystemExit):
                    cli.main(["single", "--resume", state["session_id"], *flags])
            read.assert_not_called()
            model.assert_not_called()
        self.assertFalse((self.workspace / "memory").exists())

    def test_failed_model_after_write_preserves_source_and_scope_resets(self):
        responses = [completion([call("memory_add", scope="project", key="test_command", content="测试用 unittest")]),
                     RuntimeError("模型请求失败")]
        text = "记住项目测试命令"
        with patch("builtins.input", return_value=text), patch.object(agent_module, "create_chat_completion", side_effect=responses):
            with self.assertRaises(SystemExit):
                cli.main(["single", "--memory-project", "registration"])
        record = json.loads(next((self.workspace / "memory").rglob("*.json")).read_text())
        self.assertEqual(record["source"]["user_text"], text)
        self.assertEqual(self.states()[0]["history"], [])
        with self.assertRaises(ValueError):
            current_memory()

    def test_disable_tools_does_not_read_memory_and_invalid_flags_create_nothing(self):
        with patch("builtins.input", side_effect=["普通问题", "/exit"]), \
                patch.object(agent_module, "create_chat_completion", return_value=completion()) as model, \
                patch.object(cli, "MemoryStore", side_effect=AssertionError("禁用工具时不访问记忆存储")):
            cli.main(["chat", "--disable-tools", "--memory-project", "demo"])
        self.assertNotIn("tools", model.call_args.kwargs)
        self.assertFalse((self.workspace / "memory").exists())
        before = len(self.states())
        with patch("builtins.input") as read, self.assertRaises(SystemExit):
            cli.main(["single", "--memory-user", "../bob"])
        read.assert_not_called()
        self.assertEqual(len(self.states()), before)

    def test_file_tools_and_sandbox_invocation_do_not_expose_memory(self):
        session = Session.create(self.workspace)
        with session.activate([]):
            for path in ("../../memory/users/aning/test.json", "memory/users/aning/test.json"):
                self.assertIn("error", json.loads(execute_tool("read_file", {"path": path})))
            with patch("agent.tools.exec.subprocess.Popen") as process:
                process.return_value.wait.return_value = 0
                process.return_value.returncode = 0
                exec_tools._run_sandbox("true")
                invocation = process.call_args.args[0]
                self.assertNotIn(str(self.workspace / "memory"), invocation)
                self.assertIn(str(session.root), invocation)


if __name__ == "__main__":
    unittest.main()
