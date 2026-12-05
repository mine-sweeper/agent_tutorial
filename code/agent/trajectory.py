"""显式记录可观察的任务经历，供后续总结；不保存 system prompt 或隐藏推理。"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
from uuid import uuid4

MAX_EVENT_CHARS = 16_000
SECRET_FIELD = re.compile(r"(?i)^(?:api[_-]?key|password|secret|authorization|access[_-]?token|token)$")
SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|password|secret|access[_-]?token|token)\b([\"']?\s*[:=]\s*[\"']?)[^\s\"'&,;}]+")


def redact(value):
    """遮去常见密钥字段、凭证与邮箱；不能代替人工检查任意私人材料。"""
    if isinstance(value, dict):
        return {k: "[REDACTED]" if SECRET_FIELD.fullmatch(k) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if not isinstance(value, str):
        return value
    if value.lstrip().startswith(("{", "[")):
        try:
            return redact(json.loads(value))
        except (ValueError, RecursionError):
            pass
    value = SECRET_ASSIGNMENT.sub(r"\1\2[REDACTED]", value)
    value = re.sub(r"(?i)\bBearer\s+[^\s\"'<>]+", "Bearer [REDACTED]", value)
    value = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[REDACTED]", value)
    return re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", value)


def bounded(value):
    value = redact(value)
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > MAX_EVENT_CHARS:
        return {"excerpt": text[:MAX_EVENT_CHARS], "truncated": True, "original_chars": len(text)}
    return value


class TurnRecorder:
    def __init__(self, stream, session_id):
        self.stream = stream
        self.session_id = session_id
        self.turn_id = str(uuid4())
        self.sequence = 0
        self.answered = False

    def write(self, event, **fields):
        self.sequence += 1
        item = {"version": 1, "session_id": self.session_id, "turn_id": self.turn_id,
                "id": f"{self.turn_id}:{self.sequence}", "event": event,
                "timestamp": datetime.now(timezone.utc).isoformat(), **fields}
        self.stream.write(json.dumps(item, ensure_ascii=False) + "\n")
        self.stream.flush()

    def __call__(self, item):
        if item.get("event") == "tool":
            self.write("tool", name=item["name"], call_id=item["call_id"],
                       arguments=bounded(item["arguments"]), result=bounded(item["result"]))

    def answer(self, text):
        self.write("assistant", content=bounded(text))
        self.answered = True


@contextmanager
def record_turn(session, user_text, enabled=False):
    if not enabled:
        yield None
        return
    if session is None:
        raise ValueError("记录 trajectory 需要 Session。")
    path = session.control / "trajectory.jsonl"
    if path.is_symlink():
        raise ValueError("trajectory 不能是符号链接。")
    with path.open("a", encoding="utf-8") as stream:
        recorder = TurnRecorder(stream, session.id)
        recorder.write("user", content=bounded(user_text))
        try:
            yield recorder
        except BaseException as exc:
            recorder.write("turn_end", status="failed", error_type=type(exc).__name__)
            raise
        else:
            # 完整收到答复不等于任务正确；内容仍须对照工具返回检查。
            recorder.write("turn_end", status="answered" if recorder.answered else "interrupted")
