"""在教程容器的工作区运行 Bash 命令。"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
WORKSPACE_DIR = Path("/workspace")
COMMAND_TIMEOUT_SECONDS = 30
MAX_COMMAND_CHARS = 20_000
MAX_OUTPUT_BYTES = 8_000
EXEC_SANDBOX = os.getenv("EXEC_SANDBOX", "false").lower() == "true"

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "exec",
            "description": (
                "在 /workspace 运行一条 Bash 命令，可用来查看文件、搜索、联网获取公开资料、"
                "编写和运行 Python 脚本。返回退出码、标准输出和标准错误；单次最多运行 30 秒。"
            ),
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    }
]


def _command_environment() -> dict[str, str]:
    """只传运行命令需要的常用变量，不主动传入模型服务密钥。"""
    names = (
        "PATH", "LANG", "LC_ALL", "HOME", "TMPDIR",
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    )
    environment = {name: os.environ[name] for name in names if name in os.environ}
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _read_output(stream) -> tuple[str, bool]:
    stream.seek(0)
    data = stream.read(MAX_OUTPUT_BYTES + 1)
    truncated = len(data) > MAX_OUTPUT_BYTES
    if truncated:
        data = data[:MAX_OUTPUT_BYTES]
    return data.decode("utf-8", errors="replace"), truncated


def run_command(command: str) -> str:
    """执行命令并把可观察的执行结果编码为工具消息。"""
    if not command.strip():
        raise ValueError("command 不能为空。")
    if len(command) > MAX_COMMAND_CHARS:
        raise ValueError(f"command 不能超过 {MAX_COMMAND_CHARS} 个字符。")

    if EXEC_SANDBOX:
        return _run_sandbox(command)

    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(
            ["bash", "-lc", command],
            cwd=WORKSPACE_DIR,
            env=_command_environment(),
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        timed_out = False
        try:
            process.wait(timeout=COMMAND_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass  # 命令可能在超时判定后立即自行退出。
            process.wait()

        stdout_text, stdout_truncated = _read_output(stdout)
        stderr_text, stderr_truncated = _read_output(stderr)
        result = {
            "cwd": str(WORKSPACE_DIR),
            "exit_code": None if timed_out else process.returncode,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "timed_out": timed_out,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
        }
        logger.info(
            "tool_call name=exec command_chars=%d exit_code=%s timed_out=%s",
            len(command), result["exit_code"], timed_out,
        )
        return json.dumps(result, ensure_ascii=False)


def _run_sandbox(command: str) -> str:
    """演示一次性容器的启动参数；实际部署应改由独立运行器创建容器。"""
    image = os.getenv("EXEC_SANDBOX_IMAGE", "agent-tutorial-sandbox:latest")
    invocation = [
        "docker", "run", "--rm", "--network=none", "--read-only",
        "--memory=256m", "--cpus=1", "--pids-limit=64",
        "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=32m",
        "-v", f"{WORKSPACE_DIR}/inputs:/workspace/inputs:ro",
        "-v", f"{WORKSPACE_DIR}/artifacts:/workspace/artifacts:rw",
        "-w", "/workspace", image, "bash", "-lc", command,
    ]
    try:
        completed = subprocess.run(
            invocation, cwd=WORKSPACE_DIR, env={"PATH": os.environ.get("PATH", "")},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=COMMAND_TIMEOUT_SECONDS, check=False,
        )
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        return json.dumps({
            "cwd": "/workspace", "exit_code": None, "stdout": "", "stderr": "沙盒命令超时。",
            "timed_out": True, "stdout_truncated": False, "stderr_truncated": False,
        }, ensure_ascii=False)
    stdout = completed.stdout[:MAX_OUTPUT_BYTES]
    stderr = completed.stderr[:MAX_OUTPUT_BYTES]
    return json.dumps({
        "cwd": "/workspace", "exit_code": completed.returncode,
        "stdout": stdout.decode("utf-8", errors="replace"),
        "stderr": stderr.decode("utf-8", errors="replace"), "timed_out": timed_out,
        "stdout_truncated": len(completed.stdout) > MAX_OUTPUT_BYTES,
        "stderr_truncated": len(completed.stderr) > MAX_OUTPUT_BYTES,
    }, ensure_ascii=False)


def _exec_tool(arguments: dict[str, Any]) -> str:
    if set(arguments) != {"command"} or not isinstance(arguments["command"], str):
        raise ValueError("exec 只接受字符串参数 command。")
    return run_command(arguments["command"])


TOOL_HANDLERS = {"exec": _exec_tool}
