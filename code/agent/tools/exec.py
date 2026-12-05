"""在教程容器的工作区运行 Bash 命令。"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.workspace import current_scope

logger = logging.getLogger(__name__)
WORKSPACE_DIR = Path("/workspace")
COMMAND_TIMEOUT_SECONDS = 30
MAX_COMMAND_CHARS = 20_000
MAX_OUTPUT_BYTES = 8_000
EXEC_SANDBOX = os.getenv("EXEC_SANDBOX", "true").lower() == "true"


@dataclass(frozen=True)
class CommandPolicy:
    """Goal 阶段由程序设置；模型不能通过 command 参数更改。"""
    read_only: bool = False
    protect_inputs: bool = False


_policy: ContextVar[CommandPolicy] = ContextVar("command_policy", default=CommandPolicy())


@contextmanager
def bind_command_policy(policy: CommandPolicy):
    token = _policy.set(policy)
    try:
        yield
    finally:
        _policy.reset(token)

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "exec",
            "description": (
                "在当前会话工作目录运行一条 Bash 命令，可用来查看文件、搜索本地文本、在允许联网时获取资料、"
                "编写和运行 Python 脚本。返回退出码、标准输出和标准错误；网络、环境和超时由应用配置。"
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
    """仅传常用变量和部署者显式配置的变量，模型不能通过工具参数扩大范围。"""
    names = (
        "PATH", "LANG", "LC_ALL", "HOME", "TMPDIR",
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR",
    )
    environment = {name: os.environ[name] for name in (*names, *_allowed_environment()) if name in os.environ}
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    scope = current_scope()
    if scope is not None:
        environment["HOME"] = str(scope.root / "tmp")
        environment["TMPDIR"] = str(scope.root / "tmp")
    return environment


def _allowed_environment() -> tuple[str, ...]:
    if _policy.get().read_only:
        return ()
    names = tuple(dict.fromkeys(name.strip() for name in os.getenv("EXEC_ENV_ALLOWLIST", "").split(",") if name.strip()))
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names):
        raise ValueError("EXEC_ENV_ALLOWLIST 必须是逗号分隔的环境变量名称。")
    return names


def _command_timeout() -> float:
    try:
        value = float(os.getenv("EXEC_TIMEOUT_SECONDS", str(COMMAND_TIMEOUT_SECONDS)))
    except ValueError as exc:
        raise ValueError("EXEC_TIMEOUT_SECONDS 必须是 0 到 300 之间的秒数。") from exc
    if not 0 < value <= 300:
        raise ValueError("EXEC_TIMEOUT_SECONDS 必须是 0 到 300 之间的秒数。")
    return value


def _network_enabled() -> bool:
    if _policy.get().read_only:
        return False
    value = os.getenv("EXEC_NETWORK", "false").strip().lower()
    if value not in {"true", "false"}:
        raise ValueError("EXEC_NETWORK 必须是 true 或 false。")
    return value == "true"


def command_capabilities() -> str:
    network = ("允许使用容器网络" if _network_enabled() else "无网络") if EXEC_SANDBOX else "沿用外层容器网络"
    return (f"exec 沙盒：{'开启' if EXEC_SANDBOX else '关闭'}；网络：{network}；"
            f"单次最多 {_command_timeout():g} 秒。额外传入的环境变量名：{', '.join(_allowed_environment()) or '无'}。"
            "这里只提供变量名称，不提供值；不要打印密钥或将其写入命令参数和文件。")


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
    timeout = _command_timeout()

    if EXEC_SANDBOX:
        return _run_sandbox(command)

    if _policy.get() != CommandPolicy():
        raise ValueError("Goal 命令需要 EXEC_SANDBOX=true，不能降级为无隔离执行。")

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
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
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
    timeout = _command_timeout()
    invocation = ["bwrap", "--die-with-parent", "--new-session"]
    for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"):
        if Path(path).exists():
            invocation.extend(["--ro-bind", path, path])
    scope = current_scope()
    if scope is not None:
        # 不绑定外层 /proc：其中其他进程的 root/cwd/fd 可能绕回外层文件系统。
        directory = scope.root
        invocation.extend(["--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/workspace",
                           "--ro-bind" if _policy.get().read_only else "--bind", str(directory), str(directory)])
        if _policy.get().protect_inputs:
            invocation.extend(["--ro-bind", str(directory / "inputs"), str(directory / "inputs")])
        if scope.skills.is_dir():
            invocation.extend(["--ro-bind", str(scope.skills), str(scope.skills)])
        # Session tmp/ 可能保存 Exec 的基线和日志，必须保留只读可见。
        # Verify 的新缓存与临时输出放独立 /tmp，不遮住任何已有任务文件。
        temporary_home = "/tmp" if _policy.get().read_only else str(directory / "tmp")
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
    if not _network_enabled():
        invocation.append("--unshare-net")
    invocation.extend([
        "--chdir", str(directory), "--unshare-user", "--uid", "0", "--gid", "0",
        "--unshare-ipc", "--unshare-uts",
        "--setenv", "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "--setenv", "HOME", temporary_home, "--setenv", "TMPDIR", temporary_home,
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--", "bash", "-lc", command,
    ])
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(
            invocation, cwd=WORKSPACE_DIR, env=_command_environment(),
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True,
        )
        timed_out = False
        try:
            process.wait(timeout=timeout)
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
