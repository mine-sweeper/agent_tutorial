"""宿主机专项检查：真实 Harbor 接口、官方评分公式和裁判异常。"""

import asyncio
import ast
import csv
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from evals.harbor.adapter import TutorialAgent
    from harbor.models.agent.context import AgentContext
    from harbor.models.trial.config import AgentConfig, EnvironmentConfig
    from harbor.models.task.config import TaskConfig
except ModuleNotFoundError as exc:
    if exc.name != "harbor":
        raise
    TutorialAgent = None

HERE = Path(__file__).resolve().parent
TESTS = HERE / "tasks/ws_zh_033/tests"


class FakeEnvironment:
    default_user = None

    def __init__(self):
        self.commands = []
        self.files = {}

    async def exec(self, **kwargs):
        self.commands.append(kwargs)
        return SimpleNamespace(return_code=0, stdout="runtime-ready", stderr="")

    async def upload_file(self, source, target):
        self.files[str(target)] = Path(source).read_text()


class HarborIntegrationTest(unittest.TestCase):
    @unittest.skipIf(TutorialAgent is None, "Harbor host environment is not installed")
    def test_pinned_config_and_adapter_contract(self):
        TaskConfig.model_validate_toml((HERE / "tasks/ws_zh_033/task.toml").read_text())
        config = json.loads((HERE / "configs/widesearch.json").read_text())
        AgentConfig.model_validate(config["agents"][0])
        EnvironmentConfig.model_validate(config["environment"])
        with tempfile.TemporaryDirectory() as tmp:
            adapter = TutorialAgent(logs_dir=Path(tmp), model_name="openai/test-model",
                                    extra_env={"OPENAI_API_KEY": "test-key", "BRAVE_SEARCH_API_KEY": "search-key"})
            env = FakeEnvironment()
            asyncio.run(adapter.setup(env))
            instruction = "包含 $HOME 和 `id` 的原题\n第二行"
            asyncio.run(adapter.run(instruction, env, AgentContext()))
            self.assertEqual(env.files["/workspace/inputs/evaluation.md"], instruction)
            call = env.commands[-1]
            self.assertNotIn(instruction, call["command"])
            self.assertNotIn("test-key", call["command"])
            self.assertEqual(call["env"]["OPENAI_MODEL"], "test-model")
            self.assertNotIn("BRAVE_SEARCH_API_KEY", call["env"])
            command = shlex.split(call["command"])
            self.assertEqual(command[command.index("--web-mode") + 1], "snapshot")
            self.assertEqual(command[command.index("--snapshot") + 1],
                             "/workspace/inputs/web-snapshot.json")
            self.assertIn("agent.batch", call["command"])

    @unittest.skipIf(TutorialAgent is None, "Harbor host environment is not installed")
    def test_explicit_online_mode_forwards_search_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter = TutorialAgent(logs_dir=Path(tmp), model_name="openai/test-model",
                                    web_mode="online", extra_env={"OPENAI_API_KEY": "test-key",
                                                                 "BRAVE_SEARCH_API_KEY": "search-key"})
            env = FakeEnvironment()
            asyncio.run(adapter.run("任务", env, AgentContext()))
            call = env.commands[-1]
            command = shlex.split(call["command"])
            self.assertEqual(command[command.index("--web-mode") + 1], "online")
            self.assertNotIn("--snapshot", command)
            self.assertEqual(call["env"]["BRAVE_SEARCH_API_KEY"], "search-key")

    def test_task_snapshot_reads_without_network_or_search_key(self):
        from agent.tools.web import WebConfig, bind_web, web_search, web_read
        config = json.loads((HERE / "configs/widesearch.json").read_text())
        kwargs = config["agents"][0]["kwargs"]
        self.assertEqual(kwargs["web_mode"], "snapshot")
        source = HERE / "tasks/ws_zh_033/environment/sources.json"
        pages = json.loads(source.read_text())["pages"]
        with patch("agent.tools.web._download", side_effect=AssertionError("network")), \
                patch("agent.tools.web.socket.getaddrinfo", side_effect=AssertionError("DNS")), \
                patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": ""}), \
                bind_web(WebConfig("snapshot", source, tuple(kwargs["web_hosts"]))):
            results = json.loads(web_search({"query": "2024 Platinum"}))["results"]
            self.assertTrue(results)
            for page in pages:
                result = json.loads(web_read({"url": page["url"], "start": 0}))
                self.assertIn(page["text"], result["text"])
            with self.assertRaisesRegex(ValueError, "快照没有"):
                web_read({"url": "https://thegameawards.com/not-in-snapshot", "start": 0})

    def test_official_scorer_diagnostic_and_broken_judge(self):
        spec = importlib.util.spec_from_file_location("tutorial_grade", TESTS / "grade.py")
        grader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(grader)
        with (TESTS / "gold.csv").open(encoding="utf-8-sig") as stream:
            rows = list(csv.reader(stream))
        def table(data):
            return "```markdown\n" + "\n".join("| " + " | ".join(row) + " |" for row in [
                rows[0], ["---"] * len(rows[0]), *data]) + "\n```"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            answer = root / "answer.md"
            answer.write_text(table(rows[1:]))
            perfect = grader.grade(answer, root / "perfect", mode="exact-diagnostic")
            self.assertEqual(perfect["f1_by_row"], 1)
            self.assertFalse((root / "perfect/reward.json").exists())
            def judged(**kwargs):
                prompt = kwargs["messages"][0]["content"]
                if prompt.startswith("Your task is to align"):
                    values = ast.literal_eval(prompt.split("The vocabulary to be aligned is as follows:\n", 1)[1].split("\n\n", 1)[0])
                    scores = {s: s for s in values}
                else:
                    pairs = ast.literal_eval(prompt.split("====== response-start ======\n", 1)[1].split("\n====== response-end", 1)[0])
                    scores = {key: int(value["response"] == value["target"]) for key, value in pairs.items()}
                return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(
                    content="```json\n" + json.dumps(scores) + "\n```"))], usage=None)
            fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=judged)))
            with patch.dict(os.environ, {"WIDESEARCH_JUDGE_API_KEY": "test", "WIDESEARCH_JUDGE_MODEL": "test"}), \
                    patch("openai.OpenAI", return_value=fake_client):
                formal = grader.grade(answer, root / "formal")
            self.assertEqual(formal["score"], 1)
            self.assertEqual(json.loads((root / "formal/reward.json").read_text())["reward"], 1)
            answer.write_text(table(rows[1:-1]))
            missing = grader.grade(answer, root / "missing", mode="exact-diagnostic")
            self.assertEqual(missing["precision_by_row"], 1)
            self.assertLess(missing["recall_by_row"], 1)
            damaged = [list(row) for row in rows[1:]]
            damaged[0][1] = "错误发行商"
            answer.write_text(table(damaged))
            corrupt = grader.grade(answer, root / "corrupt", mode="exact-diagnostic")
            self.assertLess(corrupt["f1_by_row"], 1)
            with patch.dict(os.environ, {"WIDESEARCH_JUDGE_API_KEY": "test", "WIDESEARCH_JUDGE_MODEL": "test"}), \
                    patch("openai.OpenAI", side_effect=TimeoutError("test")):
                with self.assertRaises(RuntimeError):
                    grader.grade(answer, root / "judge-error")
            self.assertTrue((root / "judge-error/error.json").exists())
            self.assertFalse((root / "judge-error/reward.json").exists())
            # 即使旧 reward 存在，新一轮评分失败也必须清除，不能沿用成功结果。
            (root / "judge-error/reward.json").write_text('{"reward": 1}')
            with patch.dict(os.environ, {"WIDESEARCH_JUDGE_API_KEY": "", "WIDESEARCH_JUDGE_MODEL": ""}):
                with self.assertRaises(RuntimeError):
                    grader.grade(answer, root / "judge-error")
            self.assertFalse((root / "judge-error/reward.json").exists())


if __name__ == "__main__":
    unittest.main()
