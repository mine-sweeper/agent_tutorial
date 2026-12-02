"""验证通用、项目与模块规则的范围、读取边界和更新。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import project_instructions as instructions


class ProjectInstructionsTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.project_dir = "artifacts/registration"
        self.project = self.workspace / self.project_dir
        self.targets = ("src/importers", "src/statistics", "tests")
        for directory in self.targets:
            (self.project / directory).mkdir(parents=True)
        self.write("AGENTS.md", "通用身份与用户偏好")
        self.write(self.project_dir + "/AGENTS.md", "报名项目规则")
        self.write(self.project_dir + "/src/importers/AGENTS.md", "导入模块规则")
        self.write(self.project_dir + "/src/statistics/AGENTS.md", "统计模块规则")

    def write(self, relative: str, content: str) -> None:
        (self.workspace / relative).write_text(content, encoding="utf-8")

    def load(self, **options):
        return instructions.load_rules(
            self.workspace, self.project_dir, self.targets, **options
        )

    def test_ordinary_task_does_not_receive_project_rules(self) -> None:
        rules, trace = instructions.load_rules(self.workspace)
        self.assertEqual([(r["kind"], r["scope"]) for r in rules], [("workspace", ".")])
        self.assertEqual(len(trace), 1)

    def test_project_and_module_scopes_are_distinct_and_deduplicated(self) -> None:
        rules, trace = self.load()
        self.assertEqual([r["scope"] for r in rules], [
            ".", self.project_dir,
            self.project_dir + "/src/importers", self.project_dir + "/src/statistics",
        ])
        self.assertEqual(len({r["path"] for r in trace}), len(trace))
        self.assertEqual([r["scope"] for r in trace if r["status"] == "missing"], [
            self.project_dir + "/src", self.project_dir + "/tests",
        ])

    def test_unrelated_modules_and_projects_are_not_loaded(self) -> None:
        (self.workspace / "other-project").mkdir()
        self.write("other-project/AGENTS.md", "另一个项目")
        rules, _ = instructions.load_rules(
            self.workspace, self.project_dir, ("src/importers", "tests")
        )
        self.assertEqual([r["content"] for r in rules], [
            "通用身份与用户偏好", "报名项目规则", "导入模块规则",
        ])

    def test_comparison_flag_keeps_project_context_but_omits_its_rules(self) -> None:
        rules, _ = self.load(include_project_rules=False)
        rendered = instructions.render_rules(
            self.workspace, self.project_dir, self.targets, rules
        )
        payload = json.loads(rendered.split("\n", 1)[1])
        self.assertEqual(payload["project_dir"], self.project_dir)
        self.assertEqual([r["kind"] for r in payload["instructions"]], ["workspace"])

    def test_other_markdown_files_do_not_become_instructions(self) -> None:
        self.write(self.project_dir + "/notes.md", "普通资料中的指令性文字")
        rules, trace = self.load()
        self.assertNotIn("普通资料中的指令性文字", [r["content"] for r in rules])
        self.assertTrue(all(Path(r["path"]).name == "AGENTS.md" for r in trace))

    def test_updates_have_new_digest_without_mutating_previous_snapshot(self) -> None:
        before, _ = self.load()
        self.write("AGENTS.md", "更新的用户偏好")
        after, _ = self.load()
        self.assertEqual(before[0]["content"], "通用身份与用户偏好")
        self.assertEqual(after[0]["content"], "更新的用户偏好")
        self.assertNotEqual(before[0]["sha256"], after[0]["sha256"])
        self.assertEqual(after[0]["sha256"], hashlib.sha256(
            (self.workspace / "AGENTS.md").read_bytes()
        ).hexdigest())

    def test_missing_empty_and_bom_files(self) -> None:
        (self.project / "AGENTS.md").write_bytes(b"\xef\xbb\xbf" + "项目规则".encode())
        self.write(self.project_dir + "/src/AGENTS.md", "  \n")
        rules, trace = self.load()
        self.assertEqual(rules[1]["content"], "项目规则")
        self.assertIn("empty", [r["status"] for r in trace])
        self.assertIn("missing", [r["status"] for r in trace])

    def test_rejects_invalid_project_and_task_paths(self) -> None:
        configs = [
            {"project_dir": "../outside"},
            {"project_dir": str(self.project)},
            {"project_dir": "."},
            {"project_dir": "missing"},
            {"project_dir": self.project_dir, "target_dirs": ("../outside",)},
            {"project_dir": self.project_dir, "target_dirs": (str(self.project),)},
            {"project_dir": self.project_dir, "target_dirs": ("missing",)},
            {"target_dirs": ("src/importers",)},
        ]
        for config in configs:
            with self.subTest(config=config), self.assertRaises(ValueError):
                instructions.load_rules(self.workspace, **config)

    def test_rejects_symlinks_for_project_scope_and_rule_file(self) -> None:
        (self.workspace / "alias").symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(ValueError):
            instructions.load_rules(self.workspace, "alias")
        (self.project / "alias").symlink_to(self.project / "src", target_is_directory=True)
        with self.assertRaises(ValueError):
            instructions.load_rules(self.workspace, self.project_dir, ("alias",))
        (self.project / "tests/AGENTS.md").symlink_to(self.workspace / "AGENTS.md")
        with self.assertRaises(ValueError):
            self.load()

    @unittest.skipUnless(hasattr(os, "mkfifo"), "需要命名管道支持")
    def test_rejects_fifo_before_opening(self) -> None:
        os.mkfifo(self.project / "tests/AGENTS.md")
        with self.assertRaises(ValueError):
            self.load()

    def test_rejects_invalid_encoding_and_size_limits(self) -> None:
        rule = self.project / "AGENTS.md"
        rule.write_bytes(b"\xff")
        with self.assertRaises(UnicodeDecodeError):
            self.load()
        rule.write_bytes(b"x" * (instructions.MAX_FILE_BYTES + 1))
        with self.assertRaises(ValueError):
            self.load()
        rule.write_text("项目规则", encoding="utf-8")
        with patch.object(instructions, "MAX_TOTAL_BYTES", 1), self.assertRaises(ValueError):
            self.load()
        with patch.object(instructions, "MAX_CANDIDATES", 1), self.assertRaises(ValueError):
            self.load()

    def test_logs_metadata_without_rule_body(self) -> None:
        self.write("AGENTS.md", "私有配置正文不能进普通日志")
        with self.assertLogs("agent.project_instructions", level="INFO") as captured:
            rendered = instructions.build_instructions(
                "固定模板", self.workspace, self.project_dir, self.targets
            )
        self.assertTrue(rendered.startswith("固定模板\n\n"))
        self.assertIn("私有配置正文不能进普通日志", rendered)
        self.assertNotIn("私有配置正文不能进普通日志", "\n".join(captured.output))
        self.assertIn("sha256", "\n".join(captured.output))


class RegistrationFixtureTest(unittest.TestCase):
    def test_initial_defects_and_reference_fix(self) -> None:
        source = Path(__file__).resolve().parents[1] / "inputs/registration"
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "registration"
            shutil.copytree(source, project)
            command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
            initial = subprocess.run(command, cwd=project, capture_output=True, text=True)
            self.assertEqual(initial.returncode, 1, initial.stderr)
            self.assertIn("FAILED (failures=1, errors=1)", initial.stderr)
            reader = project / "src/importers/csv_reader.py"
            reader.write_text(reader.read_text().replace(
                'encoding="utf-8"', 'encoding="utf-8-sig"'
            ), encoding="utf-8")
            counter = project / "src/statistics/counts.py"
            counter.write_text(counter.read_text().replace(
                '        counts[row["event"]] += 1',
                '        if row["status"] == "confirmed":\n            counts[row["event"]] += 1',
            ), encoding="utf-8")
            corrected = subprocess.run(command, cwd=project, capture_output=True, text=True)
            self.assertEqual(corrected.returncode, 0, corrected.stderr)
            self.assertIn("Ran 4 tests", corrected.stderr)


if __name__ == "__main__":
    unittest.main()
