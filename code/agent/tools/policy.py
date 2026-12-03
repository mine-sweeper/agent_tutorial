"""一次工具循环可使用的能力，由 Harness 绑定，而非由模型选择权限。"""

from contextlib import contextmanager
from contextvars import ContextVar

MAX_TOOL_ROUNDS = 100

_allowed: ContextVar[frozenset[str] | None] = ContextVar("allowed_tools", default=None)
_round_limit: ContextVar[int] = ContextVar("round_limit", default=8)


def current_round_limit() -> int:
    return _round_limit.get()


@contextmanager
def bind_round_limit(limit: int):
    if type(limit) is not int or not 1 <= limit <= MAX_TOOL_ROUNDS:
        raise ValueError(f"主工具循环上限须为 1—{MAX_TOOL_ROUNDS}。")
    token = _round_limit.set(limit)
    try:
        yield
    finally:
        _round_limit.reset(token)


def tool_allowed(name: str) -> bool:
    allowed = _allowed.get()
    return allowed is None or name in allowed


@contextmanager
def bind_tools(names):
    token = _allowed.set(frozenset(names))
    try:
        yield
    finally:
        _allowed.reset(token)
