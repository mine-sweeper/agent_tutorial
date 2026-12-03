"""目标闭环：用户批准、独立验收、失败路由和累计预算。"""

import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent import agent as agent_module, cli
from agent.agent import ModelReply
from agent.goal import GoalRunner, parse_plan, parse_stage_report
from agent.sessions import Session
from agent.tools import exec as exec_tools
from agent.tools.registry import execute_tool

CODE = Path(__file__).resolve().parents[1]
PLAN = """# 任务计划
## 目标
交付两项内容完整的报告。
## 范围与约束
只写 artifacts/；inputs/ 保持不变。
## 执行计划
1. 读取材料，写报告，再检查。
## 验收标准
- [ ] A1 [用户] 报告同时有甲和乙；检查：读取 artifacts/result.md 核对两项内容。
- [ ] A2 [Plan] 报告保留材料来源；检查：读取 artifacts/result.md 核对来源路径。
"""


def plan_report(markdown=PLAN):
    return {"status": "ready", "summary": "计划待确认", "plan_markdown": markdown}


def exec_report(status="ready_for_verify"):
    return {"status": status, "summary": "完成本阶段，提交验收", "artifacts": []}


def verify_report(status="pass", evidence="verify-read"):
    return {"status": status, "summary": "两项已满足" if status == "pass" else "仍缺乙，需要修复",
            "checks": [{"id": name, "passed": status == "pass", "evidence": [evidence] if status == "pass" else []}
                       for name in ("A1", "A2")]}


def completion(report=None, *, call=None):
    if call:
        name, args, identifier = call
        tool = SimpleNamespace(id=identifier, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
        dump = {"role": "assistant", "tool_calls": [{"id": identifier, "type": "function",
                "function": {"name": name, "arguments": tool.function.arguments}}]}
        message = SimpleNamespace(content=None, tool_calls=[tool], model_dump=lambda **kw: dump)
    else:
        message = SimpleNamespace(content=json.dumps(report, ensure_ascii=False), tool_calls=[])
    return SimpleNamespace(id="fixture", choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if call else "stop")],
                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


class GoalTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        (self.workspace / "skills").mkdir()
        (self.workspace / "inputs").mkdir()
        (self.workspace / "inputs/source.md").write_text("甲、乙；来源为本文件。", encoding="utf-8")
        (self.workspace / "AGENTS.md").write_text("# 规则\n用中文。", encoding="utf-8")
        self.session = Session.create(self.workspace)
        self.activation = self.session.activate(["inputs/source.md"])
        self.activation.__enter__()
        self.addCleanup(self.activation.__exit__, None, None, None)
        self.runner = GoalRunner(self.session, "共同规则：依据材料，不伪造结果。")
        self.runner.start("报告必须同时有甲和乙。")

    def advance(self, report, *, events=()):
        def stage(*args, **kwargs):
            event = kwargs["on_event"]
            event({"event": "request"})
            event({"event": "completion", "prompt_tokens": 10, "completion_tokens": 5})
            for item in events:
                event({"event": "before_tool", "name": item["name"], "call_id": item["call_id"]})
                event({"event": "tool", **item})
            return ModelReply(json.dumps(report, ensure_ascii=False), "fixture", "stop", 10, 5)
        with patch("agent.goal.chat_once", side_effect=stage) as run:
            self.runner.advance()
        return run

    def approve(self):
        self.advance(plan_report())
        self.runner.approve()

    def verification_event(self, result=None):
        return {"call_id": "verify-read", "name": "read_file", "arguments": '{"path":"artifacts/result.md"}',
                "result": json.dumps(result or {"content": "甲、乙，来源 inputs/source.md"})}

    def test_markdown_plan_waits_for_explicit_approval(self):
        with patch.object(agent_module, "create_chat_completion", return_value=completion()) as model:
            response = completion()
            response.choices[0].message.content = PLAN
            model.return_value = response
            self.runner.advance()
        self.assertEqual(self.runner.state["status"], "awaiting_confirmation")
        path = self.runner.directory / self.runner.state["plan_file"]
        self.assertEqual(path.read_text(), PLAN)
        with patch("agent.goal.chat_once") as model:
            self.runner.advance()
        model.assert_not_called()
        self.assertIsNone(self.runner.state["approved_sha256"])
        self.runner.approve()
        self.assertEqual(self.runner.state["phase"], "exec")

    def test_complete_markdown_with_preamble_reaches_confirmation_without_extra_request(self):
        # 来自实际失败记录的开头：旧的 startswith('#') 会将整份计划误当成 JSON。
        text = "已读取全部材料，任务要求明确。现在输出计划。\n\n" + PLAN
        response = completion()
        response.choices[0].message.content = text
        with patch.object(agent_module, "create_chat_completion", return_value=response) as model:
            self.runner.advance()
        self.assertEqual(model.call_count, 1)
        self.assertEqual(self.runner.state["status"], "awaiting_confirmation")
        self.assertEqual(self.runner.plan(), text)
        self.assertIsNone(self.runner.state["approved_sha256"])
        self.assertEqual(list((self.session.root / "artifacts").iterdir()), [])

    def test_stage_parser_accepts_outer_fences_and_preserves_plan_checks(self):
        variants = (PLAN, "\ufeff \n" + PLAN, "[阶段说明] 已读取材料。\n\n" + PLAN,
                    "{分析完成}\n\n" + PLAN, "```markdown\n" + PLAN + "```",
                    "~~~md\n" + PLAN + "~~~")
        for text in variants:
            with self.subTest(text=text[:24]):
                report = parse_stage_report("plan", text)
                self.assertEqual(parse_plan(report["plan_markdown"])["criteria"], parse_plan(PLAN)["criteria"])
        for phase, report in (("plan", {"status": "blocked", "summary": "缺少目标版本", "plan_markdown": ""}),
                              ("exec", exec_report()), ("verify", verify_report("retry"))):
            with self.subTest(phase=phase):
                self.assertEqual(parse_stage_report(phase, "```json\n" + json.dumps(report) + "\n```"), report)
        # 容许包装变化，不补全坏 JSON，也不将不完整计划当成待批准的有效计划。
        for text in ("", "{broken", '```json\n{"status":"pass"\n```', "[]"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "阶段"):
                parse_stage_report("verify", text)
        self.advance(plan_report("已经分析完毕。\n\n## 目标\n升级依赖。"))
        self.assertEqual(self.runner.state["status"], "blocked")
        self.assertIsNone(self.runner.state["plan_file"])

    def test_real_tool_loop_detects_missing_content_and_repairs_before_done(self):
        responses = [completion(plan_report()),
            completion(call=("write_file", {"path": "artifacts/result.md", "content": "甲"}, "write1")),
            completion(exec_report()),
            completion(call=("read_file", {"path": "artifacts/result.md"}, "read1")),
            completion(verify_report("retry")),
            completion(call=("write_file", {"path": "artifacts/result.md", "content": "甲、乙；来源 inputs/source.md"}, "write2")),
            completion(exec_report()),
            completion(call=("read_file", {"path": "artifacts/result.md"}, "read2")),
            completion(verify_report(evidence="V1"))]
        snapshots = []

        def model(messages, **options):
            snapshots.append((copy.deepcopy(messages), copy.deepcopy(options)))
            return responses.pop(0)

        with patch.object(agent_module, "create_chat_completion", side_effect=model):
            self.runner.advance()
            self.runner.approve()
            for expected in ("verify", "exec", "verify", "done"):
                self.runner.advance()
                self.assertEqual(self.runner.state["phase"], expected)
        self.assertEqual(self.runner.state["status"], "done")
        self.assertEqual(self.runner.state["used"], {"stages": 5, "requests": 9, "tools": 4})
        self.assertEqual(self.runner.state["usage"]["prompt_tokens"], 90)
        self.assertTrue(self.runner.state["usage"]["usage_complete"])
        self.assertIn("乙", (self.session.root / "artifacts/result.md").read_text())
        # 每个新阶段从 system + 一个独立 user 输入开始，不继承前阶段的工具消息。
        for index in (0, 1, 3, 5, 7):
            self.assertEqual([m["role"] for m in snapshots[index][0]], ["system", "user"])
        self.assertIn("只负责独立验收", snapshots[3][0][0]["content"])
        self.assertIn("Verify 返回的未通过项", snapshots[5][0][0]["content"])
        verify_tools = [d["function"]["name"] for d in snapshots[3][1]["tools"]]
        self.assertEqual(verify_tools, ["read_file", "exec"])
        self.assertIn('"content": "甲"', snapshots[4][0][-1]["content"])
        self.assertEqual(json.loads(snapshots[4][0][-1]["content"])["goal_evidence_id"], "V1")

    def test_plan_cannot_execute_commands_even_if_model_requests_them(self):
        replies = [completion(call=("exec", {"command": "touch artifacts/unauthorized"}, "forbidden")),
                   completion(plan_report())]
        with patch.object(agent_module, "create_chat_completion", side_effect=replies), \
                patch.object(exec_tools, "run_command") as run:
            self.runner.advance()
        run.assert_not_called()
        self.assertFalse((self.session.root / "artifacts/unauthorized").exists())

    def test_verify_rejects_missing_items_fake_or_failed_evidence(self):
        self.approve()
        self.advance(exec_report())
        variants = []
        missing = verify_report()
        missing["checks"].pop()
        variants.append((missing, [self.verification_event()]))
        variants.append((verify_report(evidence="invented"), [self.verification_event()]))
        variants.append((verify_report(), [self.verification_event({"error": "文件不存在"})]))
        variants.append((verify_report(), []))
        failure = self.verification_event({"exit_code": 1, "stdout": "失败"})
        failure["name"] = "exec"
        variants.append((verify_report(), [failure]))
        truncated = self.verification_event({"exit_code": 0, "stdout_truncated": True})
        truncated["name"] = "exec"
        variants.append((verify_report(), [truncated]))
        missing_status = self.verification_event({"stdout": "缺少命令退出状态"})
        missing_status["name"] = "exec"
        variants.append((verify_report(), [missing_status]))
        for report, events in variants:
            with self.subTest(report=report, events=events):
                self.advance(report, events=events)
                self.assertEqual(self.runner.state["status"], "blocked")
                self.assertEqual(self.runner.state["phase"], "verify")

    def test_verify_receives_actual_exec_commands_and_reports_omitted_evidence(self):
        self.approve()
        event = {"call_id": "install", "name": "exec", "arguments": '{"command":"pip install --no-index"}',
                 "result": '{"exit_code":0,"stdout":"installed 2.0.0"}'}
        self.advance(exec_report(), events=[event])
        payload = self.runner._payload("verify")
        evidence = payload["exec_evidence"]
        self.assertTrue(evidence["complete"])
        self.assertEqual(evidence["entries"][0]["exec_call_id"], "install")
        self.assertIn("--no-index", evidence["entries"][0]["arguments"])
        with patch("agent.goal.MAX_EVIDENCE_BYTES", 10):
            limited = self.runner._payload("verify")["exec_evidence"]
        self.assertFalse(limited["complete"])
        self.assertEqual(limited["omitted_commands"], 1)
        self.assertEqual(limited["entries"], [])

    def test_verify_rechecks_failed_command_once_instead_of_passing_or_stopping_early(self):
        self.approve()
        self.advance(exec_report())
        responses = [completion(call=("exec", {"command": "mixed-check"}, "failed")),
                     completion(verify_report(evidence="V1")),
                     completion(call=("exec", {"command": "separate-check"}, "rechecked")),
                     completion(verify_report(evidence="V2"))]
        results = [json.dumps({"exit_code": 1, "stdout": "部分检查通过", "stderr": "baseline missing"}),
                   json.dumps({"exit_code": 0, "stdout": "完整检查通过"})]
        snapshots = []

        def model(messages, **options):
            snapshots.append(copy.deepcopy(messages))
            return responses.pop(0)

        with patch.object(agent_module, "create_chat_completion", side_effect=model), \
                patch.object(exec_tools, "run_command", side_effect=results):
            self.runner.advance()
        self.assertEqual(self.runner.state["status"], "done")
        self.assertEqual(self.runner.state["used"], {"stages": 3, "requests": 6, "tools": 2})
        first = json.loads(snapshots[1][-1]["content"])
        self.assertFalse(first["goal_evidence_usable"])
        self.assertIn("exit_code=1", first["goal_evidence_error"])
        correction = json.loads(snapshots[2][1]["content"])
        self.assertEqual(len(snapshots[2]), 2)  # 新调用仍完整包含一个当前任务。
        self.assertEqual(correction["original_task"], self.runner.state["task"])
        self.assertIn("A1", correction["verification_feedback"]["validation_error"])
        self.assertIn("V1", correction["verification_feedback"]["validation_error"])
        self.assertFalse(correction["verification_feedback"]["current_verify_evidence"][0]["usable"])
        record = json.loads((self.runner.directory / self.runner.state["last_record"]).read_text())
        self.assertEqual(record["correction_attempts"], 1)
        self.assertEqual(json.loads(record["rejected_reply"]["text"])["checks"][0]["evidence"], ["V1"])

    def test_verify_report_correction_is_bounded_and_cannot_make_bad_evidence_pass(self):
        self.approve()
        self.advance(exec_report())
        with patch.object(agent_module, "create_chat_completion", return_value=completion(
                verify_report(evidence="invented"))) as model:
            self.runner.advance()
        self.assertEqual(model.call_count, 2)
        self.assertEqual(self.runner.state["status"], "blocked")
        self.assertEqual(self.runner.state["phase"], "verify")
        self.assertIn("A1 引用未知证据 invented", self.runner.state["reason"])
        self.assertIsNone(self.runner.state["last_verify"])

    def test_verify_correction_does_not_bypass_request_budget(self):
        self.approve()
        self.advance(exec_report())
        self.runner.state["limits"]["requests"] = 3  # Plan 和 Exec 已各用一次。
        with patch.object(agent_module, "create_chat_completion", return_value=completion(
                verify_report(evidence="invented"))) as model:
            self.runner.advance()
        self.assertEqual(model.call_count, 1)
        self.assertEqual(self.runner.state["status"], "budget_exhausted")
        self.assertEqual(self.runner.state["used"]["requests"], 3)

    def test_automatic_replan_preserves_contract_and_changes_require_confirmation(self):
        self.approve()
        self.advance(exec_report("replan"))
        self.advance(plan_report(PLAN.replace("1. 读取材料，写报告，再检查。", "1. 先核对缺口，再补写并检查。")))
        self.assertEqual(self.runner.state["phase"], "exec")
        self.assertEqual(self.runner.state["approvals"][-1]["source"], "inherited")
        self.advance(exec_report("replan"))
        self.advance(plan_report(PLAN.replace("报告同时有甲和乙", "报告只有甲")))
        self.assertEqual(self.runner.state["status"], "awaiting_confirmation")
        self.assertNotEqual(self.runner.state["plan_sha256"], self.runner.state["approved_sha256"])

    def test_plan_tampering_is_detected_before_any_execution(self):
        self.approve()
        path = self.runner.directory / self.runner.state["plan_file"]
        path.write_text(PLAN.replace("甲和乙", "甲"))
        with patch("agent.goal.chat_once") as model:
            self.runner.advance()
        model.assert_not_called()
        self.assertEqual(self.runner.state["status"], "blocked")
        self.assertIn("被修改", self.runner.state["reason"])
        self.runner.revise("按原始任务重建计划，不使用被改写的内容。")
        self.advance(plan_report())
        self.assertEqual(self.runner.state["status"], "awaiting_confirmation")

    def test_request_budget_stops_before_starting_an_additional_model_request(self):
        self.approve()
        self.runner.state["limits"]["requests"] = 1
        self.advance(exec_report())
        self.assertEqual(self.runner.state["status"], "budget_exhausted")
        self.assertEqual(self.runner.state["used"]["requests"], 1)

    def test_stage_and_tool_budgets_stop_before_additional_work(self):
        self.approve()
        self.runner.state["limits"]["stages"] = 1
        with patch("agent.goal.chat_once") as model:
            self.runner.advance()
        model.assert_not_called()
        self.assertEqual(self.runner.state["status"], "budget_exhausted")
        self.runner.state["limits"]["stages"] = 12
        self.runner.state["used"]["tools"] = self.runner.state["limits"]["tools"]
        with patch.object(agent_module, "create_chat_completion", return_value=completion(
                call=("write_file", {"path": "artifacts/no.txt", "content": "不应写入"}, "over"))):
            self.runner.advance()
        self.assertFalse((self.session.root / "artifacts/no.txt").exists())
        self.assertEqual(self.runner.state["status"], "budget_exhausted")

    def test_cli_exit_does_not_approve_or_execute_the_plan(self):
        # 另用 CLI 自建的 Session，已有的测试 Session 不被接管。
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch.object(agent_module, "create_chat_completion", return_value=completion(plan_report())), \
                patch("builtins.input", side_effect=["生成完整报告", "/exit"]), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(["goal", "--disable-skills"])
        ids = [p.name for p in (self.workspace / ".session-state").iterdir() if p.name != self.session.id]
        self.assertEqual(len(ids), 1)
        path = self.workspace / ".session-state" / ids[0] / "state.json"
        self.assertEqual(json.loads(path.read_text())["goal"]["status"], "awaiting_confirmation")

    def test_goal_prompt_preview_matches_actual_plan_prompt_with_attachments(self):
        output = io.StringIO()
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input", side_effect=AssertionError("预览不能读取输入")), \
                patch.object(agent_module, "create_chat_completion") as model, contextlib.redirect_stdout(output):
            cli.main(["goal", "--print-system-prompt", "--attachments", "inputs/source.md"])
        model.assert_not_called()
        identifiers = [p.name for p in (self.workspace / ".session-state").iterdir() if p.name != self.session.id]
        self.assertEqual(len(identifiers), 1)
        with patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                patch("builtins.input", side_effect=["写报告", "/exit"]), \
                patch.object(agent_module, "create_chat_completion", return_value=completion(plan_report())) as model, \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(["goal", "--resume", identifiers[0]])
        self.assertEqual(output.getvalue(), model.call_args.args[0][0]["content"])

    def test_verify_sandbox_blocks_writes_and_hides_control_files(self):
        if not shutil.which("bwrap"):
            self.skipTest("需要 bwrap，请在教程容器中运行。")
        (self.session.root / "artifacts/result.md").write_text("原始结果")
        (self.session.root / "tmp/inputs.sha256").write_text("baseline retained\n")
        self.approve()
        self.advance(exec_report())
        control = self.runner.directory / self.runner.state["plan_file"]
        command = ("test ! -e " + str(control) + " && "
                   "test -z \"${GOAL_TEST_SECRET:-}\" && "
                   "! printf changed > artifacts/result.md && "
                   "! printf changed > inputs/source.md && "
                   "test \"$(cat tmp/inputs.sha256)\" = 'baseline retained' && "
                   "! printf changed > tmp/inputs.sha256 && "
                   "printf scratch > /tmp/check.txt && printf verified")
        responses = [completion(call=("exec", {"command": command}, "verify-command")),
                     completion(verify_report(evidence="V1"))]
        with patch.object(agent_module, "create_chat_completion", side_effect=responses), \
                patch.object(exec_tools, "WORKSPACE_DIR", CODE), \
                patch.dict(os.environ, {"EXEC_NETWORK": "true", "EXEC_ENV_ALLOWLIST": "GOAL_TEST_SECRET",
                                        "GOAL_TEST_SECRET": "fixture-secret"}):
            self.runner.advance()
        self.assertEqual(self.runner.state["status"], "done", self.runner.state["reason"])
        self.assertEqual((self.session.root / "artifacts/result.md").read_text(), "原始结果")
        self.assertEqual((self.session.root / "tmp/inputs.sha256").read_text(), "baseline retained\n")
        self.assertFalse((self.session.root / "tmp/check.txt").exists())

    def test_plan_format_and_explicit_user_feedback(self):
        for invalid in (PLAN.replace("## 目标", "## 说明"), PLAN.replace("检查：", "方式："),
                        PLAN + "- [ ] A1 [用户] 重复；检查：读取文件。\n"):
            with self.assertRaises(ValueError):
                parse_plan(invalid)
        self.approve()
        self.runner.revise("新增丙，保留原来的甲和乙。")
        self.assertEqual(self.runner.state["phase"], "plan")
        self.assertIsNone(self.runner.state["approved_contract"])
        self.advance(plan_report())
        self.assertEqual(self.runner.state["status"], "awaiting_confirmation")


class OfflineUpgradeTest(unittest.TestCase):
    def test_real_local_wheels_require_api_migration_and_preserve_original_tests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            shutil.copytree(CODE / "inputs/goal-demo/project", root)

            def run(args, success=True):
                result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=60)
                if success:
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)
                return result

            run([sys.executable, "build_wheels.py"])
            run([sys.executable, "-m", "venv", ".venv"])
            python = str(root / ".venv/bin/python")
            install = [python, "-m", "pip", "install", "--no-index", "--find-links", "dist", "-r", "requirements.txt"]
            run(install)
            tests = [python, "-m", "unittest", "discover", "-s", "tests", "-v"]
            run(tests)
            (root / "requirements.txt").write_text("course-money==2.0.0\n")
            run(install)
            run(tests, success=False)
            (root / "app.py").write_text("from decimal import Decimal\nfrom course_money import format_money\n"
                "def display_total(cents):\n    return format_money(Decimal(cents) / Decimal(100), currency='CNY')\n")
            result = run(tests)
            self.assertIn("Ran 3 tests", result.stderr)
            self.assertEqual((root / "tests/test_app.py").read_bytes(),
                             (CODE / "inputs/goal-demo/project/tests/test_app.py").read_bytes())
