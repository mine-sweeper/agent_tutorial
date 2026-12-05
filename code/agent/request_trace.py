"""逐次 API 请求记录；普通记录只含用量、结构和摘要，不保存消息全文。"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

_sink = ContextVar("request_trace_sink", default=None)
_observer = ContextVar("request_trace_observer", default=None)
_purpose = ContextVar("request_trace_purpose", default="main")
_contents = ContextVar("request_trace_contents", default=False)


@contextmanager
def request_trace(path: Path, session_id: str):
    token = _sink.set((path, session_id))
    try:
        yield
    finally:
        _sink.reset(token)


@contextmanager
def observe_requests(callback):
    previous = _observer.get()
    def dispatch(value):
        if previous:
            previous(value)
        callback(value)
    token = _observer.set(dispatch)
    try:
        yield
    finally:
        _observer.reset(token)


@contextmanager
def request_purpose(value: str):
    token = _purpose.set(value)
    try:
        yield
    finally:
        _purpose.reset(token)


@contextmanager
def trace_contents(enabled: bool):
    token = _contents.set(enabled)
    try:
        yield
    finally:
        _contents.reset(token)


def fingerprint(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def request_metadata(messages, options):
    result = {"purpose": _purpose.get(), "messages": [
        {"role": m.get("role"), "tool_call_id": m.get("tool_call_id"), **fingerprint(m)}
        for m in messages], "tools": fingerprint(options.get("tools", []))}
    extra = options.get("extra_body")
    if isinstance(extra, dict) and type(extra.get("enable_thinking")) is bool:
        result["enable_thinking"] = extra["enable_thinking"]
    if _contents.get():
        result["request_content"] = {"messages": list(messages), "tools": options.get("tools", [])}
    return result


def emit(value):
    value = {"timestamp": datetime.now(timezone.utc).isoformat(), **value}
    sink = _sink.get()
    if sink:
        path, session_id = sink
        value["session_id"] = session_id
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(value, ensure_ascii=False) + "\n")
    if _observer.get():
        _observer.get()(value)


def usage_fields(usage):
    """缺失保持 None；SDK 对可选字段填的默认零不冒充服务实际返回值。"""
    if usage is None:
        raw = {}
    elif hasattr(usage, "model_dump"):
        raw = usage.model_dump(exclude_unset=True)
    elif isinstance(usage, dict):
        raw = usage
    else:
        raw = vars(usage)
    def count(value):
        return value if type(value) is int and value >= 0 else None
    details = raw.get("prompt_tokens_details") or {}
    if not isinstance(details, dict):
        details = vars(details)
    output = raw.get("completion_tokens_details") or {}
    if not isinstance(output, dict):
        output = vars(output)
    result = {key: count(raw.get(key)) for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    result.update({key: count(details.get(key)) for key in ("cached_tokens", "cache_write_tokens")})
    result["reasoning_tokens"] = count(output.get("reasoning_tokens"))
    # 兼容服务的额外字段以原名保留，不能猜测其加总/计费语义。
    result["raw_usage"] = json.loads(json.dumps(raw, default=lambda v: vars(v)))
    return result


def summarize_requests(events):
    starts = {e["request_id"]: e for e in events if e["event"] == "llm_request"}
    ends = {e["request_id"]: e for e in events if e["event"] == "llm_result"}
    keys = ("prompt_tokens", "completion_tokens", "cached_tokens", "cache_write_tokens")
    result = {"model_requests": len(starts), "usage_complete": bool(starts),
              "cache_usage_complete": bool(starts), "pending_requests": len(starts.keys() - ends.keys())}
    for key in keys:
        values = [ends.get(i, {}).get(key) for i in starts]
        result[key] = sum(v for v in values if v is not None)
        complete = all(v is not None for v in values)
        flag = "usage_complete" if key in keys[:2] else "cache_usage_complete"
        # 写入字段并非所有服务都有，不影响命中量的完整标记。
        if key != "cache_write_tokens":
            result[flag] &= complete
        result[f"{key}_complete"] = bool(starts) and complete
    result["usage_complete"] &= all(ends.get(i, {}).get("status") == "completed" for i in starts)
    return result
