"""批处理走实际循环，检查提交唯一答案、逐次用量和错误留痕。"""

import json
import importlib
from contextlib import contextmanager
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import Mock

from agent import agent as loop
from agent.batch import run_batch
from agent.compare_usage import compare
from agent.runtime import RuntimeOptions, bind_runtime, runtime_turn
from agent.sessions import Session
from agent.tools.web import checked_hosts, web_read


def completion(text, usage=True, tool=None):
    message = SimpleNamespace(content=text, tool_calls=[tool] if tool else [],
                              model_dump=lambda **kw: {"role": "assistant", "content": text})
    return SimpleNamespace(id="test", choices=[SimpleNamespace(message=message, finish_reason="stop")],
                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2) if usage else None)


class BatchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "skills").mkdir()
        (self.workspace / "inputs").mkdir()
        (self.workspace / "AGENTS.md").write_text("测试规则")

    def run_task(self, output, **kwargs):
        with patch("agent.batch._load_instructions", return_value="测试规则"):
            return run_batch("公开任务", output, workspace=self.workspace, **kwargs)

    @contextmanager
    def model(self, **kwargs):
        llm = importlib.import_module("agent.llm")
        create = Mock(**kwargs)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch.object(llm, "_client", return_value=client), \
                patch.object(loop, "create_chat_completion", llm.create_chat_completion), \
                patch.dict("os.environ", {"OPENAI_MODEL": "test-model"}):
            yield create

    def test_original_answer_and_new_session_on_each_trial(self):
        answer = "```markdown\n| 游戏 | 公司 |\n|---|---|\n| A | B |\n```"
        with self.model(return_value=completion(answer)):
            first = self.run_task(self.workspace / "out1")
            second = self.run_task(self.workspace / "out2")
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertEqual((self.workspace / "out1/answer.md").read_text(), answer)
        self.assertEqual(first["model_requests"], 1)
        self.assertEqual(first["prompt_tokens"], 10)
        self.assertTrue(first["usage_complete"])
        with self.assertRaisesRegex(ValueError, "输出目录"):
            self.run_task(self.workspace / "out1")

    def test_missing_usage_and_error_are_not_zero_cost_success(self):
        with self.model(return_value=completion("结果", usage=False)):
            result = self.run_task(self.workspace / "unknown")
        self.assertFalse(result["usage_complete"])
        with self.model(side_effect=TimeoutError("test")):
            with self.assertRaises(TimeoutError):
                self.run_task(self.workspace / "failed")
        failed = json.loads((self.workspace / "failed/metrics.json").read_text())
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["model_requests"], 1)
        self.assertFalse((self.workspace / "failed/answer.md").exists())

    def test_excess_tool_round_retains_completed_calls(self):
        tool = SimpleNamespace(id="call", function=SimpleNamespace(name="read_file", arguments='{"path":"x"}'))
        with self.model(return_value=completion(None, tool=tool)), \
                patch.object(loop, "execute_tool", return_value="data"):
            with self.assertRaisesRegex(RuntimeError, "超过"):
                self.run_task(self.workspace / "limited", options=RuntimeOptions(
                    disable_subagents=True, max_rounds=1))
        metrics = json.loads((self.workspace / "limited/metrics.json").read_text())
        self.assertEqual(metrics["model_requests"], 2)
        self.assertEqual(metrics["tool_calls"], 1)
        self.assertEqual(metrics["prompt_tokens"], 20)

    def test_router_classification_is_counted_once_in_batch(self):
        with self.model(side_effect=[completion('{"route":"direct"}'), completion("回答")]):
            result = self.run_task(self.workspace / "routed", router_model="cheap")
        self.assertEqual(result["model_requests"], 2)
        self.assertEqual(result["prompt_tokens"], 20)
        self.assertEqual(result["routing"]["route"], "direct")
        self.assertFalse(result["cache_usage_complete"])

    def test_hello_compares_baseline_and_routing_including_classification(self):
        baseline, routed = self.workspace / "hello-plain", self.workspace / "hello-route"
        with self.model(side_effect=[completion("你好！"), completion('{"route":"direct"}'), completion("你好！")]) as calls, \
                patch("agent.batch._load_instructions", return_value="测试规则"):
            plain = run_batch("你好", baseline, workspace=self.workspace, window=32_000, output_reserve=2048)
            via_route = run_batch("你好", routed, workspace=self.workspace, window=32_000,
                                  output_reserve=2048, router_model="cheap")
        self.assertEqual([c.kwargs["model"] for c in calls.call_args_list], ["test-model", "cheap", "cheap"])
        self.assertEqual([plain["model_requests"], via_route["model_requests"]], [1, 2])
        self.assertEqual([plain["tool_calls"], via_route["tool_calls"]], [0, 0])
        self.assertEqual(via_route["prompt_tokens"], 2 * plain["prompt_tokens"])
        self.assertTrue(all(c.kwargs["messages"][-1]["content"] == "你好" for c in calls.call_args_list))
        self.assertIn("tools", calls.call_args_list[0].kwargs)
        self.assertTrue(all("tools" not in c.kwargs for c in calls.call_args_list[1:]))
        for path in (baseline, routed):
            self.assertEqual((path / "answer.md").read_text(), "你好！")
        table = compare([baseline, routed])
        self.assertIn("总耗时（秒）", table)
        self.assertIn("不使用路由", table)
        self.assertIn("路由→直接回答", table)

    def test_explicit_hosts_flow_to_runtime_and_child_dispatch(self):
        hosts = checked_hosts(["STORE.STEAMPOWERED.COM", "thegameawards.com"])
        session = Session.create(self.workspace)
        captured = []
        from contextlib import contextmanager
        @contextmanager
        def dispatch(config):
            captured.append(config.web.hosts)
            yield
        with session.activate([]), bind_runtime(RuntimeOptions(web_mode="online", web_hosts=hosts)), \
                patch("agent.runtime.bind_dispatch", dispatch), runtime_turn(session), \
                patch("agent.tools.web._download", return_value=(b"<p>game</p>", "https://store.steampowered.com/")):
            result = json.loads(web_read({"url": "https://store.steampowered.com/", "start": 0}))
        self.assertEqual(result["text"], "game")
        self.assertEqual(captured, [hosts])
        for value in ("https://example.com", "*.example.com", "127.0.0.1", "localhost", "example.com:443"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                checked_hosts([value])


if __name__ == "__main__":
    unittest.main()
