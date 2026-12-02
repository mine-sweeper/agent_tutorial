"""发现工作区、项目与模块规则，保留作用范围和读取版本。"""

from __future__ import annotations

import hashlib
import json
import logging
import stat
from pathlib import Path

MAX_FILE_BYTES = 16_384
MAX_TOTAL_BYTES = 65_536
MAX_CANDIDATES = 64
logger = logging.getLogger(__name__)


def _checked_path(root: Path, relative: Path) -> Path:
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("指令路径必须在指定根目录内")
    candidate = root / relative
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"指令路径不接受符号链接：{current}")
    candidate.resolve().relative_to(root)
    return candidate


def load_rules(
    workspace_root: Path,
    project_dir: str | None = None,
    target_dirs: tuple[str, ...] = (".",),
    include_project_rules: bool = True,
    workspace_config_root: Path | None = None,
) -> tuple[list[dict], list[dict]]:
    workspace = workspace_root.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("工作区根路径必须是目录")
    candidates: list[tuple[Path, str, str]] = []

    def add(path: Path, kind: str, scope: str) -> None:
        if not any(item[0] == path for item in candidates):
            if len(candidates) >= MAX_CANDIDATES:
                raise ValueError("候选指令文件过多，请缩小任务范围")
            candidates.append((path, kind, scope))

    config_root = workspace_config_root.resolve(strict=True) if workspace_config_root is not None else workspace
    add(_checked_path(config_root, Path("AGENTS.md")), "workspace", ".")
    if project_dir is None and target_dirs not in ((), (".",)):
        raise ValueError("没有项目时不能指定项目内的任务目录")
    if project_dir is not None:
        project = _checked_path(workspace, Path(project_dir))
        if not project.is_dir() or project == workspace:
            raise ValueError("项目必须是工作区内独立的子目录")
        for target in (".", *target_dirs):
            relative = Path(target)
            directory = _checked_path(project, relative)
            if not directory.is_dir():
                raise ValueError(f"任务目录不存在：{directory}")
            for depth in range(len(relative.parts) + 1):
                prefix = Path(*relative.parts[:depth])
                scope = (project / prefix).relative_to(workspace).as_posix()
                if include_project_rules:
                    add(_checked_path(project, prefix / "AGENTS.md"), "project", scope)

    rules, trace = [], []
    total_bytes = 0
    for path, kind, scope in candidates:
        entry = {"path": str(path), "kind": kind, "scope": scope}
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError(f"指令路径必须是普通文件：{path}")
            with path.open("rb") as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
        except FileNotFoundError:
            trace.append({**entry, "status": "missing"})
            continue
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"指令文件过大：{path}")
        total_bytes += len(data)
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("指令总大小超过上限，请精简规则")
        text = data.decode("utf-8-sig").strip()
        metadata = {
            **entry,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        trace.append({**metadata, "status": "loaded" if text else "empty"})
        if text:
            rules.append({**metadata, "content": text})
    return rules, trace


def render_rules(workspace: Path, project_dir, target_dirs, rules) -> str:
    context = {
        "workspace_root": str(workspace.resolve(strict=True)),
        "project_dir": project_dir,
        "target_dirs": list(target_dirs) if project_dir is not None else [],
        "instructions": rules,
    }
    return "# 本轮工作区与项目指令\n" + json.dumps(context, ensure_ascii=False, indent=2)


def build_instructions(
    base_prompt: str,
    workspace_root: Path,
    project_dir: str | None = None,
    target_dirs: tuple[str, ...] = (".",),
    include_project_rules: bool = True,
    workspace_config_root: Path | None = None,
) -> str:
    """每轮重新加载规则；普通日志仅记录元数据。"""
    rules, trace = load_rules(
        workspace_root,
        project_dir=project_dir,
        target_dirs=target_dirs,
        include_project_rules=include_project_rules,
        workspace_config_root=workspace_config_root,
    )
    for entry in trace:
        logger.info("instruction_load %s", json.dumps(entry, ensure_ascii=False))
    return base_prompt + "\n\n" + render_rules(
        workspace_root, project_dir, target_dirs, rules
    )
