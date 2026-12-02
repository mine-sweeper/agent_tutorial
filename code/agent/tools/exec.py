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

from agent.workspace import current_scope

logger = logging.getLogger(__name__)
WORKSPACE_DIR = Path("/workspace")
COMMAND_TIMEOUT_SECONDS = 30
MAX_COMMAND_CHARS = 20_000
MAX_OUTPUT_BYTES = 8_000
EXEC_SANDBOX = os.getenv("EXEC_SANDBOX", "true").lower() == "true"

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "exec",
            "description": (
                "在当前会话工作目录运行一条 Bash 命令，可用来查看文件、搜索、联网获取公开资料、"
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
    scope = current_scope()
    if scope is not None:
        environment["HOME"] = str(scope.root / "tmp")
        environment["TMPDIR"] = str(scope.root / "tmp")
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

    scope = current_scope()
    directory = scope.root if scope is not None else WORKSPACE_DIR
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(
            ["bash", "-lc", command],
            cwd=directory,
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
            "cwd": str(directory),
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
    """用 bwrap 创建一次性命名空间，仅暴露系统运行时和任务目录。"""
    invocation = ["bwrap", "--die-with-parent", "--new-session"]
    for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"):
        if Path(path).exists():
            invocation.extend(["--ro-bind", path, path])
    scope = current_scope()
    if scope is not None:
        # 不绑定外层 /proc：其中其他进程的 root/cwd/fd 可能绕回外层文件系统。
        directory = scope.root
        invocation.extend(["--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/workspace",
                           "--bind", str(directory), str(directory)])
        if scope.skills.is_dir():
            invocation.extend(["--ro-bind", str(scope.skills), str(scope.skills)])
        temporary_home = str(directory / "tmp")
    else:
        directory = WORKSPACE_DIR
        skills_dir = WORKSPACE_DIR / "skills"
        invocation.extend([
            "--dev", "/dev", "--ro-bind", "/proc", "/proc", "--tmpfs", "/tmp",
            "--dir", "/workspace",
            *(["--ro-bind", str(skills_dir), "/workspace/skills"] if skills_dir.is_dir() else []),
            "--ro-bind", str(WORKSPACE_DIR / "inputs"), "/workspace/inputs",
            "--bind", str(WORKSPACE_DIR / "artifacts"), "/workspace/artifacts",
        ])
        temporary_home = "/tmp"
    invocation.extend([
        "--chdir", str(directory), "--unshare-user", "--uid", "0", "--gid", "0",
        "--unshare-ipc", "--unshare-uts", "--unshare-net",
        "--clearenv", "--setenv", "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "--setenv", "HOME", temporary_home, "--setenv", "TMPDIR", temporary_home,
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--", "bash", "-lc", command,
    ])
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(
            invocation, cwd=WORKSPACE_DIR, env={"PATH": os.environ.get("PATH", "")},
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True,
        )
        timed_out = False
        try:
            process.wait(timeout=COMMAND_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        stdout_text, stdout_truncated = _read_output(stdout)
        stderr_text, stderr_truncated = _read_output(stderr)
        return json.dumps({
            "cwd": str(directory), "exit_code": None if timed_out else process.returncode,
            "stdout": stdout_text, "stderr": stderr_text, "timed_out": timed_out,
            "stdout_truncated": stdout_truncated, "stderr_truncated": stderr_truncated,
        }, ensure_ascii=False)


def _exec_tool(arguments: dict[str, Any]) -> str:
    if set(arguments) != {"command"} or not isinstance(arguments["command"], str):
        raise ValueError("exec 只接受字符串参数 command。")
    return run_command(arguments["command"])


TOOL_HANDLERS = {"exec": _exec_tool}
