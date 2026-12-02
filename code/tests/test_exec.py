"""exec 的成功、失败、超时和输出上限。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.tools import execute_tool
from agent.tools import exec as exec_module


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
        with patch.object(exec_module, "COMMAND_TIMEOUT_SECONDS", 0.1):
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


if __name__ == "__main__":
    unittest.main()
