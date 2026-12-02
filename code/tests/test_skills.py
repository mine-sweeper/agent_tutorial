"""验证目录发现与隔离，以及普通 read_file 的逐步加载链路。"""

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

from agent import agent as agent_module
from agent import cli
from agent.context import ContextManager, ContextPolicy
from agent.skills import discover_skills, render_skill_catalog
from agent.tools import TOOL_DEFINITIONS
from agent.tools import files as file_tools


class SkillsTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        (self.workspace / "AGENTS.md").write_text("通用规则", encoding="utf-8")

    def skill(self, name="code-review", description="审查代码改动", body="固定审查步骤") -> Path:
        path = self.workspace / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", encoding="utf-8")
        return path

    def test_catalog_discloses_entry_without_body_and_ignores_nested_inputs(self) -> None:
        self.skill()
        nested = self.workspace / "inputs/untrusted/skills/other/SKILL.md"
        nested.parent.mkdir(parents=True)
        nested.write_text("---\nname: other\ndescription: 不应被发现\n---\n", encoding="utf-8")
        catalog = discover_skills(self.workspace)
        self.assertEqual(catalog, [{"name": "code-review", "description": "审查代码改动",
                                   "path": "skills/code-review/SKILL.md"}])
        rendered = render_skill_catalog(self.workspace)
        self.assertIn("read_file", rendered)
        self.assertIn("skills/code-review/SKILL.md", rendered)
        self.assertNotIn("固定审查步骤", rendered)
        self.assertNotIn("不应被发现", rendered)

    def test_missing_directory_and_removed_entry_have_no_catalog(self) -> None:
        self.assertEqual(render_skill_catalog(self.workspace), "")
        path = self.skill()
        self.assertEqual(len(discover_skills(self.workspace)), 1)
        path.rename(path.with_name("SKILL.md.disabled"))
        self.assertEqual(render_skill_catalog(self.workspace), "")

    def test_malformed_or_mismatched_metadata_skipped_without_leaking_text(self) -> None:
        valid = self.skill()
        invalid = self.skill("broken")
        invalid.write_text("---\nname: [PRIVATE_MARKER\n---\n", encoding="utf-8")
        mismatch = self.skill("mismatch")
        mismatch.write_text("---\nname: another\ndescription: 描述\n---\n", encoding="utf-8")
        with self.assertLogs("agent.skills", level="INFO") as logs:
            catalog = discover_skills(self.workspace)
        self.assertEqual([item["path"] for item in catalog], [valid.relative_to(self.workspace).as_posix()])
        self.assertIn('"status": "invalid"', " ".join(logs.output))
        self.assertNotIn("PRIVATE_MARKER", " ".join(logs.output))

    def test_discovery_rejects_symlink_directories_and_entry_files(self) -> None:
        self.skill()
        root = self.workspace / "skills"
        (root / "alias").symlink_to(root / "code-review", target_is_directory=True)
        (root / "linked").mkdir()
        (root / "linked/SKILL.md").symlink_to(root / "code-review/SKILL.md")
        with self.assertLogs("agent.skills", level="WARNING"):
            self.assertEqual(len(discover_skills(self.workspace)), 1)

    def test_oversized_or_unterminated_header_is_skipped(self) -> None:
        for content in ("---\nname: code-review\n", "---\n#" + "x" * 8192 + "\n---\n"):
            with self.subTest(content_length=len(content)):
                self.skill().write_text(content, encoding="utf-8")
                with self.assertLogs("agent.skills", level="WARNING"):
                    self.assertEqual(discover_skills(self.workspace), [])

    def test_catalog_limits_candidate_count(self) -> None:
        root = self.workspace / "skills"
        root.mkdir()
        for i in range(33):
            (root / f"item-{i}").mkdir()
        with self.assertRaisesRegex(ValueError, "32"):
            discover_skills(self.workspace)

    def test_cli_preview_and_disable_flags_do_not_call_model(self) -> None:
        self.skill()
        for flags, expected in ((["single"], True), (["single", "--disable-skills"], False),
                                (["chat", "--disable-tools"], False)):
            output = io.StringIO()
            with self.subTest(flags=flags), patch.object(cli, "WORKSPACE_ROOT", self.workspace), \
                    patch("builtins.input", side_effect=AssertionError("不应读取输入")), \
                    patch.object(agent_module, "create_chat_completion") as model, \
                    contextlib.redirect_stdout(output):
                cli.main([*flags, "--print-system-prompt"])
            model.assert_not_called()
            self.assertEqual("skills/code-review/SKILL.md" in output.getvalue(), expected)
            self.assertNotIn("固定审查步骤", output.getvalue())

    def test_read_file_refuses_missing_and_outside_workspace_paths(self) -> None:
        with patch.object(file_tools, "WORKSPACE_DIR", self.workspace):
            for path in ("skills/missing/SKILL.md", "../outside.md", "/etc/passwd"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    file_tools.read_file(path)
            self.skill()
            (self.workspace / "skills/code-review/references").symlink_to("/etc", target_is_directory=True)
            with self.assertRaises(ValueError):
                file_tools.read_file("skills/code-review/references/passwd")

    def test_real_file_tool_feeds_skill_then_reference_into_next_model_request(self) -> None:
        self.skill(body="固定审查步骤：继续读取 references/checklist.md")
        reference = self.workspace / "skills/code-review/references/checklist.md"
        reference.parent.mkdir()
        reference.write_text("核对未知状态", encoding="utf-8")
        steps = ["skills/code-review/SKILL.md", "skills/code-review/references/checklist.md"]
        snapshots = []

        def model(messages, **options):
            snapshots.append(copy.deepcopy(messages))
            index = len(snapshots) - 1
            if index < len(steps):
                call = {"id": f"call_{index}", "type": "function", "function": {
                    "name": "read_file", "arguments": json.dumps({"path": steps[index]})}}
                message = SimpleNamespace(content=None, tool_calls=[SimpleNamespace(
                    id=call["id"], function=SimpleNamespace(**call["function"]))],
                    model_dump=lambda **kwargs: {"role": "assistant", "tool_calls": [call]})
            else:
                message = SimpleNamespace(content="已根据清单检查", tool_calls=[])
            return SimpleNamespace(id=f"response_{index}", usage=None, choices=[SimpleNamespace(
                message=message, finish_reason="tool_calls" if message.tool_calls else "stop")])

        with patch.object(file_tools, "WORKSPACE_DIR", self.workspace), \
                patch.object(agent_module, "create_chat_completion", side_effect=model):
            reply = agent_module.chat_once(
                [agent_module.Message("user", "审查改动")],
                instructions=render_skill_catalog(self.workspace), trace_tools=True,
                context=ContextManager(ContextPolicy(mode="summary", keep_turns=0, window=64_000)),
            )
        self.assertEqual(reply.tool_calls, ("read_file", "read_file"))
        self.assertEqual(reply.text, "已根据清单检查")
        self.assertNotIn("固定审查步骤", json.dumps(snapshots[0], ensure_ascii=False))
        self.assertIn("固定审查步骤", snapshots[1][-1]["content"])
        self.assertIn("核对未知状态", snapshots[2][-1]["content"])
        tool_results = [m for m in snapshots[2] if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in tool_results], ["call_0", "call_1"])
        self.assertNotIn("load_skill", [item["function"]["name"] for item in TOOL_DEFINITIONS])


if __name__ == "__main__":
    unittest.main()
