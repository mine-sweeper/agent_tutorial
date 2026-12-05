"""本地 Session 存储：附件副本、状态保存、互斥和归档。"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from agent.workspace import ToolScope, bind_scope
from agent.request_trace import request_trace

logger = logging.getLogger(__name__)
MAX_ATTACHMENT_BYTES = 10_000_000


def checked_child(root: Path, name: str) -> Path:
    """会话及控制目录不得经符号链接指向其他位置。"""
    path = root / name
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError("会话目录不能是符号链接或越界路径。")
    return path


class Session:
    def __init__(self, workspace: Path, session_id: str):
        try:
            if not isinstance(session_id, str) or str(UUID(session_id)) != session_id:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Session ID 必须是标准 UUID，例如 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848。") from exc
        self.id = session_id
        self.workspace = workspace.resolve(strict=True)
        for name in ("sessions", ".session-state", "skills"):
            checked_child(self.workspace, name)
        self.root = checked_child(self.workspace / "sessions", self.id)
        # 控制文件不挂进命令沙盒，避免工具改写历史、锁或归档标记。
        self.control = checked_child(self.workspace / ".session-state", self.id)
        self.scope = ToolScope(self.root, self.workspace / "skills")
        self.state: dict = {}
        self.resume_only = False

    @classmethod
    def create(cls, workspace: Path) -> Session:
        """Harness 生成 UUID；用户不为新会话指定 ID。"""
        return cls(workspace, str(uuid4()))

    @classmethod
    def resume(cls, workspace: Path, session_id: str) -> Session:
        session = cls(workspace, session_id)
        session.resume_only = True
        if not (session.control / "state.json").is_file():
            raise ValueError("找不到指定的 Session；--resume 只能继续已有会话。")
        return session

    def _attachment_sources(self, attachments: list[str]) -> list[tuple[Path, Path]]:
        source_root = self.workspace / "inputs"
        if source_root.is_symlink():
            raise ValueError("原始 inputs/ 不能是符号链接。")
        sources = []
        for name in dict.fromkeys(attachments):
            relative = Path(name)
            if (relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2
                    or relative.parts[0] != "inputs"):
                raise ValueError("新会话附件必须来自 /workspace/inputs/，使用 inputs/... 相对路径。")
            source = (self.workspace / relative).resolve(strict=True)
            if not source.is_relative_to(source_root) or not source.is_file():
                raise ValueError("附件必须是原始 inputs/ 内的普通文件，不能通过符号链接越界。")
            if source.stat().st_size > MAX_ATTACHMENT_BYTES:
                raise ValueError("单个附件不能超过 10 MB。")
            sources.append((source, relative))
        return sources

    def initialize(self, attachments: list[str]) -> None:
        state_path = self.control / "state.json"
        if state_path.exists():
            self.state = json.loads(state_path.read_text(encoding="utf-8"))
            if self.state.get("version") != 1 or self.state.get("session_id") != self.id:
                raise ValueError("Session 状态版本或归属不匹配。")
            if attachments and list(dict.fromkeys(attachments)) != self.state["attachments"]:
                raise ValueError("已有 Session 不重新导入附件；请使用原附件或新建 Session。")
            if not self.root.is_dir():
                raise ValueError("Session 工作区丢失，不能只恢复历史。")
            for name in ("inputs", "artifacts", "tmp"):
                directory = checked_child(self.root, name)
                if not directory.is_dir():
                    raise ValueError(f"Session 缺少目录：{name}")
            return
        if self.resume_only:
            raise ValueError("找不到指定的 Session；--resume 不会创建新会话。")
        sources = self._attachment_sources(attachments)
        self.root.parent.mkdir(parents=True, exist_ok=True)
        self.root.mkdir()  # 不接管已存在、却没有有效状态文件的目录。
        try:
            for name in ("inputs", "artifacts", "tmp"):
                (self.root / name).mkdir()
            for source, relative in sources:
                target = self.root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open("rb") as stream:
                    data = stream.read(MAX_ATTACHMENT_BYTES + 1)
                if len(data) > MAX_ATTACHMENT_BYTES:
                    raise ValueError("附件读取期间超过 10 MB 上限。")
                target.write_bytes(data)
            self.state = {"version": 1, "session_id": self.id, "archived": False,
                          "attachments": [p.as_posix() for _, p in sources], "history": [],
                          "context": None, "project": None}
            self.save()
        except BaseException:
            shutil.rmtree(self.root)
            raise

    def save(self) -> None:
        """同目录临时文件 + replace，读取方不会见到半份 JSON。"""
        descriptor, name = tempfile.mkstemp(prefix="state-", suffix=".tmp", dir=self.control)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(self.state, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.control / "state.json")
        finally:
            Path(name).unlink(missing_ok=True)

    @contextmanager
    def locked(self):
        self.control.mkdir(parents=True, exist_ok=True)
        with (self.control / "session.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("该 Session 已被另一个进程打开，请先退出原进程。") from exc
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    @contextmanager
    def activate(self, attachments: list[str]):
        with self.locked():
            self.initialize(attachments)
            if self.state["archived"]:
                raise ValueError("Session 已归档；请先执行 session unarchive。")
            handler = logging.FileHandler(self.control / "trace.log", encoding="utf-8")
            handler.setFormatter(logging.Formatter(
                f"%(asctime)s %(levelname)s session_id={self.id} %(message)s"))
            logging.getLogger().addHandler(handler)
            try:
                with bind_scope(self.scope), request_trace(self.control / "requests.jsonl", self.id):
                    logger.info("session_open workspace=%s history_messages=%d", self.root, len(self.state["history"]))
                    yield self
            finally:
                logging.getLogger().removeHandler(handler)
                handler.close()

    def archive(self, archived: bool) -> None:
        with self.locked():
            if not (self.control / "state.json").is_file():
                raise ValueError("找不到 Session。")
            self.initialize([])
            self.state["archived"] = archived
            self.save()
