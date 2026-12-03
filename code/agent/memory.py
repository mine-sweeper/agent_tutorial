"""小规模文件记忆：按归属检索，使用锁、版本号和原子替换保护修改。"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)
MAX_CONTENT_CHARS = 1000
MAX_SOURCE_CHARS = 8000
MAX_RECORD_BYTES = 64_000
MAX_SEARCH_CHARS = 12_000
SCOPES = ("user", "project", "session")


class MemoryFailure(ValueError):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.result = {"error": code, "message": message, **details}


def checked_identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value):
        raise ValueError("记忆用户和项目标识须为 1–64 位字母、数字、下划线或连字符，以字母或数字开头。")
    return value


def _uuid(value: str) -> str:
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError) as exc:
        raise ValueError("记忆和会话 ID 必须是标准 UUID。") from exc
    return value


def _text(value: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"内容须为非空字符串，最多 {limit} 个字符。")
    return value.strip()


def _revision(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("版本号须为正整数。")
    return value


def _key(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value):
        raise ValueError("key 须为小写字母开头的主题标识，例如 test_command。")
    return value


def _time(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("时间须为带时区的 ISO 格式。")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("时间必须包含时区。")
    return result


@dataclass(frozen=True)
class MemoryContext:
    user_id: str
    project_id: str | None
    session_id: str

    def __post_init__(self):
        checked_identifier(self.user_id)
        if self.project_id is not None:
            checked_identifier(self.project_id)
        _uuid(self.session_id)

    def owner(self, scope: str) -> dict:
        if scope not in SCOPES:
            raise ValueError("scope 只能为 user、project 或 session。")
        if scope == "project" and self.project_id is None:
            raise ValueError("当前会话未关联记忆项目，不能操作项目记忆。")
        return {"scope": scope, "user_id": self.user_id,
                "project_id": self.project_id if scope == "project" else None,
                "session_id": self.session_id if scope == "session" else None}

    def prompt(self) -> str:
        return ("# 当前记忆范围\n"
                f"当前本地记忆用户：{self.user_id}\n"
                f"当前记忆项目：{self.project_id or '未关联，不能使用 project 范围'}\n"
                f"当前会话：{self.session_id}\n"
                "记忆用户和项目由入口选择，工具不能指定其他归属或文件路径。"
                "user 范围跨本用户会话，project 范围跨本用户同项目会话，session 仅限本会话。")


class MemoryStore:
    def __init__(self, root: Path):
        # 上层是调用方确定的配置目录，不接管一个指向别处的 memory/。
        self.root = root.parent.resolve(strict=True) / root.name
        if self.root.is_symlink():
            raise ValueError("memory/ 不能是符号链接。")

    def _directory(self, *parts: str) -> Path:
        path = self.root
        for part in (None, *parts):
            if part is not None:
                path = path / part
            if path.is_symlink():
                raise ValueError("记忆目录不能包含符号链接。")
            path.mkdir(exist_ok=True)
            if not path.is_dir() or not path.resolve().is_relative_to(self.root):
                raise ValueError("记忆目录越界或不是目录。")
        return path

    @contextmanager
    def _locked(self, context: MemoryContext):
        directory = self._directory("users", context.user_id)
        fd = os.open(directory / "memory.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "a+") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("记忆锁必须是普通文件。")
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _scope_dir(self, context: MemoryContext, scope: str) -> Path:
        context.owner(scope)
        parts = {"user": ("user",), "project": ("projects", context.project_id),
                 "session": ("sessions", context.session_id)}[scope]
        return self._directory("users", context.user_id, *parts)

    def _read(self, path: Path, context: MemoryContext, scope: str) -> dict:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("记忆必须是普通文件。")
                data = stream.read(MAX_RECORD_BYTES + 1)
            if len(data) > MAX_RECORD_BYTES:
                raise ValueError("记忆文件过大。")
            record = json.loads(data)
            if not isinstance(record, dict) or _uuid(record["id"]) != path.stem:
                raise ValueError("ID 不匹配。")
            if any(record.get(key) != value for key, value in context.owner(scope).items()):
                raise ValueError("归属不匹配。")
            _key(record["key"])
            _text(record["content"], MAX_CONTENT_CHARS)
            _revision(record["revision"])
            _time(record["created_at"])
            _time(record["updated_at"])
            self._validate_source(record["source"])
            return record
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # 不在普通错误或日志中回显损坏文件正文。
            raise MemoryFailure("invalid_record", "记忆文件损坏、归属不匹配或不是允许的普通文件。") from exc

    @staticmethod
    def _validate_source(source: dict) -> dict:
        if (not isinstance(source, dict) or source.get("kind") != "user_message"
                or type(source.get("message_index")) is not int or source["message_index"] < 0):
            raise ValueError("记忆来源必须指向当前用户消息。")
        _uuid(source["session_id"])
        _text(source["user_text"], MAX_SOURCE_CHARS)
        return dict(source)

    def _records(self, directory: Path, context: MemoryContext, scope: str) -> list[dict]:
        return [self._read(path, context, scope) for path in directory.glob("*.json")]

    @staticmethod
    def _public(record: dict) -> dict:
        # 原话留在磁盘用于核对，不把其中的临时要求送回模型。
        return {**record, "source": {key: value for key, value in record["source"].items() if key != "user_text"}}

    @staticmethod
    def _write(path: Path, record: dict) -> None:
        fd, name = tempfile.mkstemp(prefix="memory-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)

    def search(self, context: MemoryContext, scope: str, query: str = "", limit: int = 5, offset: int = 0) -> dict:
        context.owner(scope)
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError("query 须为最多 200 字符的字符串；空字符串用于列出记录。")
        if type(limit) is not int or not 1 <= limit <= 10 or type(offset) is not int or offset < 0:
            raise ValueError("limit 须为 1–10 的整数，offset 须为非负整数。")
        with self._locked(context):
            records = self._records(self._scope_dir(context, scope), context, scope)
            query = query.strip().casefold()
            matches = [r for r in records if query in (r["key"] + "\n" + r["content"]).casefold()]
            matches.sort(key=lambda r: (_time(r["updated_at"]), r["id"]), reverse=True)
            result, size = [], 0
            for record in matches[offset:offset + limit]:
                public = self._public(record)
                length = len(json.dumps(public, ensure_ascii=False))
                if size + length > MAX_SEARCH_CHARS:
                    break
                result.append(public)
                size += length
            next_offset = offset + len(result)
            has_more = next_offset < len(matches)
        logger.info("memory_operation action=search scope=%s count=%d", scope, len(result))
        return {"memories": result, "has_more": has_more, "next_offset": next_offset if has_more else None}

    def add(self, context: MemoryContext, scope: str, key: str, content: str, source: dict) -> dict:
        owner, key, content = context.owner(scope), _key(key), _text(content, MAX_CONTENT_CHARS)
        source = self._source(context, source)
        with self._locked(context):
            directory = self._scope_dir(context, scope)
            existing = [r for r in self._records(directory, context, scope) if r["key"] == key]
            if len(existing) > 1:
                raise MemoryFailure("duplicate_key", "同一范围存在重复主题，请先核对记录。")
            if existing:
                if existing[0]["content"] == content:
                    return {"created": False, "memory": self._public(existing[0])}
                raise MemoryFailure("key_conflict", "主题已有不同内容；请查询并显式更新。",
                                    id=existing[0]["id"], current_revision=existing[0]["revision"])
            now = datetime.now(timezone.utc).isoformat()
            record = {"id": str(uuid4()), **owner, "key": key, "content": content, "source": source,
                      "created_at": now, "updated_at": now, "revision": 1}
            self._write(directory / f"{record['id']}.json", record)
        logger.info("memory_operation action=add id=%s", record["id"])
        return {"created": True, "memory": self._public(record)}

    def _source(self, context: MemoryContext, source: dict) -> dict:
        source = self._validate_source(source)
        if source["session_id"] != context.session_id:
            raise ValueError("记忆来源必须是当前会话。")
        return source

    def _current(self, directory: Path, context: MemoryContext, scope: str, id: str, expected_revision: int) -> tuple[Path, dict]:
        path = directory / f"{_uuid(id)}.json"
        _revision(expected_revision)
        if not path.is_symlink() and not path.exists():
            raise MemoryFailure("not_found", "当前范围找不到此记忆。")
        record = self._read(path, context, scope)
        if record["revision"] != expected_revision:
            raise MemoryFailure("revision_conflict", "记忆已修改，请重新查询后核对。", current_revision=record["revision"])
        return path, record

    def update(self, context: MemoryContext, scope: str, id: str, content: str, expected_revision: int, source: dict) -> dict:
        context.owner(scope)
        content, source = _text(content, MAX_CONTENT_CHARS), self._source(context, source)
        with self._locked(context):
            path, record = self._current(self._scope_dir(context, scope), context, scope, id, expected_revision)
            record.update(content=content, source=source, updated_at=datetime.now(timezone.utc).isoformat(),
                          revision=record["revision"] + 1)
            self._write(path, record)
        logger.info("memory_operation action=update id=%s", id)
        return {"updated": True, "memory": self._public(record)}

    def delete(self, context: MemoryContext, scope: str, id: str, expected_revision: int) -> dict:
        context.owner(scope)
        with self._locked(context):
            path, _ = self._current(self._scope_dir(context, scope), context, scope, id, expected_revision)
            path.unlink()
        logger.info("memory_operation action=delete id=%s", id)
        return {"deleted": True, "id": id}


@dataclass(frozen=True)
class MemoryAccess:
    store: MemoryStore
    context: MemoryContext
    source: dict


_access: ContextVar[MemoryAccess | None] = ContextVar("memory_access", default=None)


@contextmanager
def bind_memory(store: MemoryStore, context: MemoryContext, user_text: str, message_index: int):
    source = {"kind": "user_message", "session_id": context.session_id,
              "message_index": message_index, "user_text": user_text}
    token = _access.set(MemoryAccess(store, context, source))
    try:
        yield
    finally:
        _access.reset(token)


def current_memory() -> MemoryAccess:
    access = _access.get()
    if access is None:
        raise ValueError("当前没有绑定记忆范围，拒绝访问。")
    return access
