"""验证独立工作区、白名单、并发上限、部分失败与真实进程终止。"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from agent.sessions import Session
from agent.subagents import DispatchConfig, _run_child, bind_dispatch, dispatch_agents, validate_result
from agent.tools.policy import bind_tools
from agent.tools.registry import available_definitions, execute_tool
from agent.tools.web import WebConfig


class DispatchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "skills").mkdir()
        (self.workspace / "inputs").mkdir()
        self.session = Session.create(self.workspace)
        with self.session.locked():
            self.session.initialize([])
        (self.session.root / "inputs/note.md").write_text("主任务材料", encoding="utf-8")

    def task(self, label, inputs=None):
        return {"label": label, "task": f"独立调查 {label}，返回依据和缺口。", "inputs": inputs or []}

    def runner(self, child, timeout):
        (child.root / "artifacts/report.md").write_text(child.state["label"], encoding="utf-8")
        (child.control / "result.json").write_text(json.dumps({
            "status": "partial", "summary": "缺少部分价格。",
            "evidence": [{"source": "inputs/inputs/note.md", "detail": "来源只给起售价"}],
            "artifacts": ["artifacts/report.md"],
        }), encoding="utf-8")
        (child.control / "usage.json").write_text(json.dumps({
            "model_requests": 2, "completed_requests": 2, "prompt_tokens": 20,
            "completion_tokens": 10, "usage_complete": True,
        }))
        return "finished"

    def test_copies_only_selected_inputs_and_accepts_artifacts_explicitly(self):
        seen = []

        def run(child, timeout):
            seen.append(child)
            self.assertEqual((child.root / "inputs/inputs/note.md").read_text(), "主任务材料")
            self.assertEqual(child.state["history"], [])
            self.assertNotEqual(child.id, self.session.id)
            self.assertFalse((child.root / "inputs/secret.md").exists())
            with self.assertRaises(ValueError):
                child.scope.resolve(str(self.session.root / "artifacts/overwrite.md"), write=True)
            return self.runner(child, timeout)

        config = DispatchConfig(self.session, "必要规则")
        with bind_dispatch(config):
            report = json.loads(dispatch_agents({"tasks": [self.task("2022", ["inputs/note.md"])]}, runner=run))
        result = report["results"][0]
        self.assertFalse(report["all_completed"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["usage"]["prompt_tokens"], 20)
        self.assertEqual(self.session.scope.resolve(result["artifacts"][0]).read_text(), "2022")
        self.assertFalse((self.session.root / "artifacts/report.md").exists())
        self.assertTrue((self.session.control / f"dispatch-{report['batch_id']}.json").is_file())

    def test_concurrency_limit_and_failures_do_not_discard_success(self):
        active, peak = 0, 0
        lock = threading.Lock()

        def run(child, timeout):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(.04)
            with lock:
                active -= 1
            if child.state["label"] == "timeout":
                return "timed_out"
            if child.state["label"] == "error":
                raise OSError("模拟进程启动失败")
            return self.runner(child, timeout)

        with bind_dispatch(DispatchConfig(self.session, "规则", workers=2)):
            report = json.loads(dispatch_agents({"tasks": [self.task(n) for n in ("ok", "timeout", "error")]}, runner=run))
        self.assertEqual(peak, 2)
        self.assertEqual([r["status"] for r in report["results"]], ["partial", "timed_out", "failed"])
        self.assertTrue(report["results"][0]["artifacts"])
        self.assertFalse(report["results"][1]["usage"]["usage_complete"])

    def test_child_request_preserves_optional_web_hosts(self):
        for hosts in (None, ("store.steampowered.com", "thegameawards.com")):
            with self.subTest(hosts=hosts):
                def run(child, timeout):
                    request = json.loads((child.control / "request.json").read_text())
                    self.assertEqual(request["web_hosts"], list(hosts) if hosts is not None else None)
                    return self.runner(child, timeout)

                with bind_dispatch(DispatchConfig(self.session, "规则", WebConfig("online", hosts=hosts))):
                    report = json.loads(dispatch_agents({"tasks": [self.task("web")]}, runner=run))
                self.assertEqual(report["results"][0]["status"], "partial")

    def test_budget_and_invalid_inputs(self):
        config = DispatchConfig(self.session, "规则", max_tasks=1)
        with bind_dispatch(config):
            report = json.loads(dispatch_agents({"tasks": [self.task("bad", ["../secret"])]}, runner=self.runner))
            self.assertEqual(report["results"][0]["status"], "failed")
            with self.assertRaises(ValueError):
                dispatch_agents({"tasks": [self.task("again")]}, runner=self.runner)
        self.assertEqual(len(list((self.workspace / "sessions").iterdir())), 1)

    def test_symbolic_link_to_parent_is_rejected_in_output(self):
        outside = self.workspace / "private.md"
        outside.write_text("不能复制")
        (self.session.root / "artifacts/leak.md").symlink_to(outside)
        with self.assertRaises(ValueError):
            validate_result({"status": "completed", "summary": "声称完成", "evidence": [],
                             "artifacts": ["artifacts/leak.md"]}, self.session.scope)

    def test_worker_whitelist_enforced_even_if_model_invents_call(self):
        with bind_tools(["read_file", "write_file"]):
            names = [d["function"]["name"] for d in available_definitions()]
            self.assertNotIn("exec", names)
            self.assertNotIn("dispatch_agents", names)
            for name in ("exec", "dispatch_agents", "memory_add"):
                self.assertIn("error", json.loads(execute_tool(name, {})))

    def test_timeout_kills_process_before_late_write(self):
        child = Session.create(self.workspace)
        with child.locked():
            child.initialize([])
        marker = child.root / "artifacts/late.txt"
        real_popen = subprocess.Popen
        processes = []

        def start(*args, **kwargs):
            process = real_popen([sys.executable, "-c",
                "import time,pathlib,sys; time.sleep(.3); pathlib.Path(sys.argv[1]).write_text('late')", str(marker)], **kwargs)
            processes.append(process)
            return process

        with patch("agent.subagents.subprocess.Popen", side_effect=start):
            self.assertEqual(_run_child(child, .05), "timed_out")
        self.assertIsNotNone(processes[0].poll())
        time.sleep(.35)
        self.assertFalse(marker.exists())

    def test_real_worker_process_with_local_model_server_and_partial_timeout(self):
        """真实 SDK → 本地固定响应服务 → 文件/网页工具 → 结果收集，无外部模型。"""
        received = []
        source = json.loads((Path(__file__).resolve().parents[1] / "inputs/iphone-research/sources.json").read_text())["pages"][0]["url"]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append(request)
                if any("stall" in str(m.get("content")) for m in request["messages"] if m["role"] == "user"):
                    time.sleep(5)
                    return
                count = sum(m["role"] == "tool" for m in request["messages"])
                parent = any(m.get("content") == "orchestrator" for m in request["messages"])
                repairing = "tools" not in request
                needs_repair = any("repair" in str(m.get("content")) for m in request["messages"] if m["role"] == "user")
                record_only = any("record-only" in str(m.get("content")) for m in request["messages"] if m["role"] == "user")
                child_calls = [
                    ("read_file", {"path": "inputs/inputs/note.md"}),
                    ("web_read", {"url": source, "start": 0}),
                    ("write_file", {"path": "artifacts/report.md", "content": "核对起售价；其余未确认。"}),
                ]
                calls = [("dispatch_agents", {"tasks": [
                    {"label": label, "task": "检查材料并返回缺口。", "inputs": ["inputs/note.md"]}
                    for label in ("2022", "2023")]}),
                    ("write_file", {"path": "artifacts/final.md", "content": "两项调查均为 partial，缺少高容量价格。"})] if parent else child_calls
                if count < len(calls) and not repairing:
                    name, arguments = calls[count]
                    message = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": f"call-{count}", "type": "function", "function": {
                            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}]}
                    reason = "tool_calls"
                else:
                    final = "两项已汇总，价格仍有缺口。" if parent else json.dumps({
                        "status": "partial", "summary": "过长" * 1100 if needs_repair and not repairing else "起售价已核对，高容量价格缺证据。",
                        "evidence": [{"source": source, "detail": "只有起售价"}],
                        "artifacts": [] if record_only else ["artifacts/report.md"]}, ensure_ascii=False)
                    message = {"role": "assistant", "content": final}
                    reason = "stop"
                data = json.dumps({"id": "local-test", "object": "chat.completion", "created": 0,
                    "model": "local-test", "choices": [{"index": 0, "message": message, "finish_reason": reason}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("当前宿主环境不允许启动本地固定响应 HTTP 服务；请在教程容器运行。")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        snapshots = Path(__file__).resolve().parents[1] / "inputs/iphone-research/sources.json"
        try:
            with patch.dict("os.environ", {"OPENAI_API_KEY": "local-test", "OPENAI_MODEL": "local-test",
                            "OPENAI_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1"}), bind_dispatch(
                DispatchConfig(self.session, "必要规则", WebConfig("snapshot", snapshots), timeout=3)
            ):
                report = json.loads(dispatch_agents({"tasks": [
                    self.task("ok", ["inputs/note.md"]), self.task("stall")]}))
                # 同一固定响应服务下运行真正 CLI → 主循环 → 分派 → 子循环 → 主交付。
                (self.workspace / "inputs/note.md").write_text("公开教学材料", encoding="utf-8")
                snapshot_copy = self.workspace / "inputs/iphone-research/sources.json"
                snapshot_copy.parent.mkdir()
                snapshot_copy.write_bytes(snapshots.read_bytes())
                parent_run = subprocess.run([
                    sys.executable, "-c", "from pathlib import Path; import sys; from agent import cli; "
                    "cli.WORKSPACE_ROOT=Path(sys.argv[1]); "
                    "cli.main(['single','--web-mode','snapshot','--attachments','inputs/note.md'])",
                    str(self.workspace)], input="orchestrator\n", text=True, capture_output=True,
                    env=os.environ.copy(), timeout=15)
                self.assertEqual(parent_run.returncode, 0, parent_run.stderr[-1500:])
                repair_report = json.loads(dispatch_agents({"tasks": [self.task("repair", ["inputs/note.md"])]}))
                record_report = json.loads(dispatch_agents({"tasks": [self.task("record-only", ["inputs/note.md"])]}))
        finally:
            server.shutdown()
            server.server_close()
        first, second = report["results"]
        self.assertEqual(first["status"], "partial", first)
        self.assertEqual(first["usage"]["model_requests"], 4)
        self.assertEqual(first["usage"]["prompt_tokens"], 44)
        self.assertEqual(second["status"], "timed_out")
        self.assertFalse(second["usage"]["usage_complete"])
        self.assertTrue(self.session.scope.resolve(first["artifacts"][0]).is_file())
        repaired = repair_report["results"][0]
        self.assertEqual(repaired["status"], "partial", repaired)
        self.assertTrue(repaired["format_repaired"])
        self.assertEqual(repaired["usage"]["model_requests"], 5)
        self.assertEqual(repaired["usage"]["prompt_tokens"], 55)
        recorded = record_report["results"][0]
        self.assertEqual(recorded["status"], "partial", recorded)
        record = json.loads(self.session.scope.resolve(recorded["artifacts"][0]).read_text())
        self.assertEqual(record["kind"], "agent_output")
        self.assertIn("起售价", record["original_reply"])
        self.assertEqual(recorded["usage"]["model_requests"], 4)
        for request in received:
            if any(m.get("content") == "orchestrator" for m in request["messages"]):
                continue
            if "tools" not in request:
                continue
            names = {tool["function"]["name"] for tool in request["tools"]}
            self.assertEqual(names, {"read_file", "write_file", "web_search", "web_read"})
        finals = list((self.workspace / "sessions").glob("*/artifacts/final.md"))
        self.assertEqual(len(finals), 1)
        metrics = json.loads(next((self.workspace / ".session-state" / finals[0].parents[1].name).glob("turn-*.json")).read_text())
        self.assertEqual(metrics["model_requests"], 3)
        self.assertEqual(metrics["delegated_usage"]["tasks"], 2)
        self.assertEqual(metrics["delegated_usage"]["prompt_tokens"], 88)


if __name__ == "__main__":
    unittest.main()
