"""exec 的成功、失败、超时和输出上限。"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from agent.tools import execute_tool
from agent.tools import exec as exec_module
from agent.workspace import ToolScope, bind_scope


class ExecToolTest(unittest.TestCase):
    def setUp(self) -> None:
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        workspace = Path(self.workspace.name)
        workspace_patch = patch.object(exec_module, "WORKSPACE_DIR", workspace)
        workspace_patch.start()
        self.addCleanup(workspace_patch.stop)
        sandbox_patch = patch.object(exec_module, "EXEC_SANDBOX", False)
        sandbox_patch.start()
        self.addCleanup(sandbox_patch.stop)

    def call(self, command: str) -> dict:
        return json.loads(execute_tool("exec", {"command": command}))

    def test_runs_bash_and_python_in_workspace(self) -> None:
        result = self.call("printf 'print(6 * 7)\\n' > answer.py && python answer.py")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"], "42\n")
        self.assertEqual((Path(self.workspace.name) / "answer.py").read_text(), "print(6 * 7)\n")

    def test_reports_command_failure(self) -> None:
        result = self.call("printf 'bad command' >&2; exit 7")
        self.assertEqual(result["exit_code"], 7)
        self.assertEqual(result["stderr"], "bad command")

    def test_stops_command_on_timeout(self) -> None:
        with patch.dict("os.environ", {"EXEC_TIMEOUT_SECONDS": "0.1"}):
            result = self.call("sleep 3")
        self.assertTrue(result["timed_out"])
        self.assertIsNone(result["exit_code"])

    def test_marks_truncated_output(self) -> None:
        with patch.object(exec_module, "MAX_OUTPUT_BYTES", 4):
            result = self.call("printf abcdef")
        self.assertEqual(result["stdout"], "abcd")
        self.assertTrue(result["stdout_truncated"])

    def test_rejects_missing_or_extra_arguments(self) -> None:
        self.assertIn("error", json.loads(execute_tool("exec", {})))
        self.assertIn("error", json.loads(execute_tool("exec", {"command": "pwd", "x": 1})))

    def test_does_not_pass_model_key_to_child_environment(self) -> None:
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
            result = self.call("printf '%s' \"${OPENAI_API_KEY-unset}\"")
        self.assertEqual(result["stdout"], "unset")

    def test_explicit_environment_allowlist_does_not_copy_other_keys(self) -> None:
        with patch.dict("os.environ", {"EXEC_ENV_ALLOWLIST": "VLM_MODEL", "VLM_MODEL": "fixture",
                                      "OPENAI_API_KEY": "main-secret", "VLM_API_KEY": "vision-secret"}):
            result = self.call("python -c 'import os,json; print(json.dumps({k:os.getenv(k) for k in [\"VLM_MODEL\",\"OPENAI_API_KEY\",\"VLM_API_KEY\"]}))'")
        self.assertEqual(json.loads(result["stdout"]), {"VLM_MODEL": "fixture", "OPENAI_API_KEY": None, "VLM_API_KEY": None})

    def test_invalid_execution_configuration_fails_before_starting_process(self) -> None:
        for value in ("nan", "inf", "0", "301", "invalid"):
            with self.subTest(value=value), patch.dict("os.environ", {"EXEC_TIMEOUT_SECONDS": value}), \
                    patch.object(exec_module.subprocess, "Popen") as start:
                self.assertIn("error", self.call("true"))
                start.assert_not_called()

    @unittest.skipUnless(shutil.which("bwrap"), "需要已安装 bwrap 的教程容器")
    def test_sandbox_can_use_network_while_other_files_remain_hidden(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = b"sandbox-network-ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        try:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("当前环境不能启动本地 HTTP 测试服务")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root = Path(self.workspace.name)
        for directory in ("inputs", "artifacts", "tmp", "skills"):
            (root / directory).mkdir()
        try:
            with tempfile.TemporaryDirectory() as external:
                outside = Path(external) / "not-mounted.txt"
                outside.write_text("outside")
                command = (
                    "python - <<'PY'\nfrom pathlib import Path\nfrom urllib.request import urlopen\n"
                    f"assert not Path({str(outside)!r}).exists()\n"
                    f"print(urlopen('http://127.0.0.1:{server.server_port}/', timeout=5).read().decode())\nPY"
                )
                with bind_scope(ToolScope(root, root / "skills")), patch.object(exec_module, "EXEC_SANDBOX", True), \
                        patch.dict("os.environ", {"EXEC_NETWORK": "true"}):
                    result = self.call(command)
                self.assertEqual(result["exit_code"], 0, result)
                self.assertEqual(result["stdout"], "sandbox-network-ok\n")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
