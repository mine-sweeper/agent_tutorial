"""真实 bwrap → Skill 脚本 → 本地视觉服务；路径、配置与完整结果记录。"""

import base64
import copy
import importlib.util
import json
import os
import shlex
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from agent import agent as agent_module
from agent.tools import exec as exec_module
from agent.tools.registry import execute_tool
from agent.workspace import ToolScope, bind_scope

CODE = Path(__file__).resolve().parents[1]
SCRIPT = CODE / "skills/image-understanding/scripts/understand.py"
spec = importlib.util.spec_from_file_location("image_skill", SCRIPT)
vision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vision)


class VisionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("inputs", "artifacts", "tmp"):
            (self.root / name).mkdir()
        Image.new("RGB", (24, 16), (90, 110, 130)).save(self.root / "inputs/photo.png")
        self.scope = ToolScope(self.root, CODE / "skills")
        environment = patch.dict(os.environ, {
            "EXEC_NETWORK": "true", "EXEC_TIMEOUT_SECONDS": "15",
            "EXEC_ENV_ALLOWLIST": "VLM_BASE_URL,VLM_API_KEY,VLM_MODEL", "NO_PROXY": "127.0.0.1",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def server(self, *, usage=True, finish="stop", status=200, analysis="固定响应，仅用于验证链路。", delay=0):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                time.sleep(delay)
                reply = {"id": "vision-fixture", "object": "chat.completion", "created": 0,
                         "model": "vision-fixture", "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": analysis}}]}
                if status != 200:
                    reply = {"error": {"message": "secret-do-not-echo", "type": "invalid_request_error"}}
                if usage:
                    reply["usage"] = {"prompt_tokens": 21, "completion_tokens": 9, "total_tokens": 30}
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except BrokenPipeError:
                    pass

        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("宿主不允许本地 HTTP 服务，请在教程容器运行。")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = {"VLM_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1", "VLM_API_KEY": "fixture",
               "VLM_MODEL": "vision-fixture"}
        return env, requests, server.server_port

    def command(self, query="有什么？"):
        return shlex.join([sys.executable, str(SCRIPT), "--path", "inputs/photo.png", "--query", query])

    def execute(self, command=None, *, sandbox=True):
        if sandbox and not shutil.which("bwrap"):
            self.skipTest("需要 bwrap，请在教程容器运行。")
        with bind_scope(self.scope), patch.object(exec_module, "EXEC_SANDBOX", sandbox):
            return json.loads(execute_tool("exec", {"command": command or self.command()}))

    def test_real_sandbox_script_sends_exact_image_and_persists_full_usage(self):
        env, requests, _ = self.server()
        with patch.dict(os.environ, env):
            execution = self.execute()
        self.assertEqual(execution["exit_code"], 0, execution)
        result = json.loads(execution["stdout"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"]["model_requests"], 1)
        record = json.loads((self.root / result["result_path"]).read_text())
        self.assertEqual(record["query"], "有什么？")
        self.assertEqual(record["usage"]["prompt_tokens"], 21)
        self.assertNotIn("base64", json.dumps(record))
        self.assertEqual(len(requests), 1)
        parts = requests[0]["messages"][1]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "有什么？"})
        self.assertEqual(base64.b64decode(parts[1]["image_url"]["url"].split(",", 1)[1]),
                         (self.root / "inputs/photo.png").read_bytes())

    def test_skill_read_then_exec_result_returns_to_main_with_matching_call_id(self):
        env, requests, _ = self.server()
        seen = []

        def model(messages, **options):
            seen.append(copy.deepcopy(messages))
            actions = [("read_file", {"path": "skills/image-understanding/SKILL.md"}),
                       ("exec", {"command": self.command()})]
            index = len(seen) - 1
            calls = []
            if index < len(actions):
                name, arguments = actions[index]
                calls = [{"id": f"call_{index}", "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments)}}]
            payload = {"role": "assistant", "tool_calls": calls}
            message = SimpleNamespace(content="根据分析回答", tool_calls=[SimpleNamespace(
                id=c["id"], function=SimpleNamespace(**c["function"])) for c in calls], model_dump=lambda **kw: payload)
            return SimpleNamespace(id="main-fixture", usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                                   choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if calls else "stop")])

        with patch.dict(os.environ, env), bind_scope(self.scope), patch.object(exec_module, "EXEC_SANDBOX", True), \
                patch.object(agent_module, "create_chat_completion", side_effect=model):
            reply = agent_module.chat_once([agent_module.Message("user", "看这张图片")], trace_tools=True)
        self.assertEqual(reply.tool_calls, ("read_file", "exec"))
        self.assertIn("理解图片", seen[1][-1]["content"])
        self.assertEqual(seen[2][-1]["tool_call_id"], "call_1")
        self.assertIn("固定响应", seen[2][-1]["content"])
        self.assertEqual(reply.prompt_tokens, 30)  # 主模型单独统计，视觉用量在执行记录中。
        self.assertEqual(len(requests), 1)

    def test_allowlist_passes_only_selected_variables_without_secret_in_argv(self):
        command = "python -c 'import os,json; print(json.dumps({k:os.getenv(k) for k in [\"VLM_MODEL\",\"OPENAI_API_KEY\",\"VLM_API_KEY\"]}))'"
        with patch.dict(os.environ, {"EXEC_ENV_ALLOWLIST": "VLM_MODEL", "VLM_MODEL": "fixture",
                                    "OPENAI_API_KEY": "main-secret", "VLM_API_KEY": "vision-secret"}):
            result = self.execute(command)
        self.assertEqual(result["exit_code"], 0, result)
        self.assertEqual(json.loads(result["stdout"]), {"VLM_MODEL": "fixture", "OPENAI_API_KEY": None, "VLM_API_KEY": None})
        # 验证环境通过 Popen.env 传递，密钥不拼进 bwrap 命令行。
        real_start = exec_module.subprocess.Popen
        calls = []

        def capture(*args, **kwargs):
            calls.append((args, kwargs))
            return real_start(*args, **kwargs)

        with patch.dict(os.environ, {"EXEC_ENV_ALLOWLIST": "VLM_API_KEY", "VLM_API_KEY": "vision-secret"}), \
                patch.object(exec_module.subprocess, "Popen", side_effect=capture):
            result = self.execute("true")
        self.assertEqual(result["exit_code"], 0, result)
        self.assertNotIn("vision-secret", repr(calls[0][0]))
        self.assertEqual(calls[0][1]["env"]["VLM_API_KEY"], "vision-secret")

    def test_network_off_blocks_service_and_does_not_expose_other_session(self):
        _, requests, port = self.server()
        code = f"import socket; s=socket.socket(); s.settimeout(.5); print(s.connect_ex(('127.0.0.1',{port})))"
        with patch.dict(os.environ, {"EXEC_NETWORK": "false"}):
            result = self.execute(shlex.join([sys.executable, "-c", code]))
        self.assertEqual(result["exit_code"], 0, result)
        self.assertNotEqual(result["stdout"].strip(), "0")
        self.assertEqual(requests, [])
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        secret = Path(other.name) / "other.txt"
        secret.write_text("another session")
        result = self.execute(shlex.join(["cat", str(secret)]))
        self.assertNotEqual(result["exit_code"], 0)
        self.assertNotIn("another session", result["stdout"])

    def test_missing_config_unknown_usage_and_failed_provider_response(self):
        with patch.dict(os.environ, {"VLM_API_KEY": "", "VLM_BASE_URL": "", "VLM_MODEL": ""}):
            result = self.execute()
        self.assertNotEqual(result["exit_code"], 0)
        self.assertIn("VLM_API_KEY", result["stdout"])
        self.assertEqual(json.loads(result["stdout"])["usage"]["model_requests"], 0)
        env, _, _ = self.server(usage=False)
        with patch.dict(os.environ, env):
            result = json.loads(self.execute()["stdout"])
        self.assertIsNone(result["usage"]["prompt_tokens"])
        self.assertFalse(result["usage"]["usage_complete"])
        for options in ({"finish": "length"}, {"status": 401}):
            with self.subTest(options=options):
                env, _, _ = self.server(**options)
                with patch.dict(os.environ, env):
                    execution = self.execute()
                self.assertNotEqual(execution["exit_code"], 0)
                result = json.loads(execution["stdout"])
                self.assertNotIn("analysis", result)
                self.assertNotIn("secret-do-not-echo", execution["stdout"] + execution["stderr"])

    def test_long_analysis_has_short_preview_and_readable_full_record(self):
        env, _, _ = self.server(analysis="图" * 5000)
        with patch.dict(os.environ, env):
            execution = self.execute()
        self.assertEqual(execution["exit_code"], 0, execution)
        self.assertFalse(execution["stdout_truncated"])
        result = json.loads(execution["stdout"])
        self.assertTrue(result["analysis_truncated"])
        with bind_scope(self.scope):
            record = json.loads(json.loads(execute_tool("read_file", {"path": result["result_path"]}))["content"])
        self.assertEqual(record["analysis"], "图" * 5000)

    def test_timeout_leaves_explicitly_incomplete_record(self):
        env, _, _ = self.server(delay=5)
        with patch.dict(os.environ, {**env, "EXEC_TIMEOUT_SECONDS": "2.5"}):
            execution = self.execute()
        self.assertTrue(execution["timed_out"], execution)
        records = list((self.root / "artifacts/image-analysis").glob("*.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text())
        self.assertEqual(record["status"], "running")
        self.assertFalse(record["usage"]["usage_complete"])

    def test_paths_corrupt_bytes_oversized_pixels_and_animation(self):
        another = tempfile.TemporaryDirectory()
        self.addCleanup(another.cleanup)
        outside = Path(another.name) / "outside-photo.png"
        Image.new("RGB", (10, 10)).save(outside)
        (self.root / "inputs/link.png").symlink_to(outside)
        (self.root / "inputs/bad.png").write_text("不是图片")
        for path in ("../outside.png", "/etc/passwd", "skills/demo.png", "inputs/link.png", "inputs/bad.png"):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                vision.image_content(self.root, path)
        with patch.object(vision, "MAX_IMAGE_PIXELS", 100), self.assertRaisesRegex(ValueError, "像素"):
            vision.image_content(self.root, "inputs/photo.png")
        with patch.object(vision, "MAX_IMAGE_BYTES", 10), self.assertRaisesRegex(ValueError, "8 MB"):
            vision.image_content(self.root, "inputs/photo.png")
        Image.new("RGB", (10, 10), "red").save(self.root / "inputs/animated.png", save_all=True,
            append_images=[Image.new("RGB", (10, 10), "blue")], duration=100)
        with self.assertRaisesRegex(ValueError, "动画"):
            vision.image_content(self.root, "inputs/animated.png")
