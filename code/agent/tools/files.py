"""文件工具的说明书和本地实现。"""

from __future__ import annotations

import json
import hashlib
import logging
from pathlib import Path
from typing import Any

from agent.workspace import current_scope

logger = logging.getLogger(__name__)
WORKSPACE_DIR = Path("/workspace").resolve()
ARTIFACT_DIR = WORKSPACE_DIR / "artifacts"
MAX_FILE_BYTES = 1_000_000

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取当前会话的 UTF-8 文本文件；path 使用相对路径。skills/... 读取只读公共 Skill。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "将文本写到当前会话的 artifacts/ 下；path 必须以 artifacts/ 开头。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
]


def _workspace_path(path: str) -> Path:
    scope = current_scope()
    if scope is not None:
        return scope.resolve(path)
    relative_path = Path(path)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise ValueError("path 必须是工作区内的相对路径。")
    target = (WORKSPACE_DIR / relative_path).resolve()
    if not target.is_relative_to(WORKSPACE_DIR):
        raise ValueError("path 不能越出 /workspace。")
    return target


def read_file(path: str) -> str:
    """读取允许范围内不超过 1 MB 的 UTF-8 文本文件。"""
    target = _workspace_path(path)
    if not target.is_file():
        raise ValueError(f"找不到文件：{path}")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("文件超过 1 MB 上限。")
    with target.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("文件超过 1 MB 上限。")
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("文件不是有效的 UTF-8 文本。") from exc
    logger.info("tool_call name=read_file path=%s bytes=%d sha256=%s",
                path, len(data), hashlib.sha256(data).hexdigest())
    return content


def write_file(path: str, content: str) -> str:
    """有 Session 时只允许写当前 Session 的 artifacts/。"""
    scope = current_scope()
    target = scope.resolve(path, write=True) if scope is not None else _workspace_path(path)
    if scope is None and (not target.is_relative_to(ARTIFACT_DIR) or target == ARTIFACT_DIR):
        raise ValueError("write_file 只能写入 /workspace/artifacts/ 下的文件。")
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError("输出文件超过 1 MB 上限。")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    logger.info("tool_call name=write_file path=%s bytes=%d", path, target.stat().st_size)
    return json.dumps({"path": path, "written": True}, ensure_ascii=False)


def _read_file_tool(arguments: dict[str, Any]) -> str:
    path = arguments.get("path")
    if not isinstance(path, str):
        raise ValueError("path 必须是字符串。")
    return json.dumps({"path": path, "content": read_file(path)}, ensure_ascii=False)


def _write_file_tool(arguments: dict[str, Any]) -> str:
    path = arguments.get("path")
    content = arguments.get("content")
    if not isinstance(path, str) or not isinstance(content, str):
        raise ValueError("path 和 content 都必须是字符串。")
    return write_file(path, content)


TOOL_HANDLERS = {
    "read_file": _read_file_tool,
    "write_file": _write_file_tool,
}
