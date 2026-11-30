"""Agent 文件工具：在工作区读取文件，并在 artifacts/ 中写入产物。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
WORKSPACE_DIR = Path("/workspace").resolve()
ARTIFACT_DIR = WORKSPACE_DIR / "artifacts"
MAX_FILE_BYTES = 1_000_000


def _workspace_path(path: str) -> Path:
    relative_path = Path(path)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise ValueError("path 必须是工作区内的相对路径。")
    target = (WORKSPACE_DIR / relative_path).resolve()
    if not target.is_relative_to(WORKSPACE_DIR):
        raise ValueError("path 不能越出 /workspace。")
    return target


def read_file(path: str) -> str:
    """读取 /workspace 下不超过 1 MB 的 UTF-8 文本文件。"""
    target = _workspace_path(path)
    if not target.is_file():
        raise ValueError(f"找不到文件：{path}")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("文件超过 1 MB 上限。")
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("文件不是有效的 UTF-8 文本。") from exc
    logger.info("tool_call name=read_file path=%s bytes=%d", path, target.stat().st_size)
    return content


def write_file(path: str, content: str) -> str:
    """写入 /workspace/artifacts 下的文件，文件名由调用方提供。"""
    target = _workspace_path(path)
    if not target.is_relative_to(ARTIFACT_DIR) or target == ARTIFACT_DIR:
        raise ValueError("write_file 只能写入 /workspace/artifacts/ 下的文件。")
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError("输出文件超过 1 MB 上限。")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    logger.info("tool_call name=write_file path=%s bytes=%d", path, target.stat().st_size)
    return json.dumps({"path": path, "written": True}, ensure_ascii=False)


def execute_file_tool(name: str, arguments: dict[str, Any]) -> str:
    """执行模型请求的文件工具，并将结果编码为工具返回值。"""
    try:
        if name == "read_file":
            path = arguments.get("path")
            if not isinstance(path, str):
                raise ValueError("path 必须是字符串。")
            return json.dumps(
                {"path": path, "content": read_file(path)}, ensure_ascii=False
            )
        if name == "write_file":
            path = arguments.get("path")
            content = arguments.get("content")
            if not isinstance(path, str) or not isinstance(content, str):
                raise ValueError("path 和 content 都必须是字符串。")
            return write_file(path, content)
        raise ValueError(f"未提供此工具：{name}")
    except (OSError, ValueError) as exc:
        logger.info("tool_error name=%s error=%s", name, exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
