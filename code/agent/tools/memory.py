"""记忆工具：只接受操作参数，归属和来源来自 Harness 绑定。"""

from __future__ import annotations

import json

from agent.memory import MemoryFailure, current_memory

_SCOPE = {"type": "string", "enum": ["user", "project", "session"]}
_STRING = {"type": "string"}
_VERSION = {"type": "integer", "minimum": 1}
_SPECS = {
    "memory_search": ("从当前允许的持久记忆中搜索与任务相关的记录，结果作为工具消息进入后续模型请求。"
                      "无需旧会话 ID 或文件名。空 query 列出记录；limit 为 1–10，offset 从 0 开始分页。", {
        "scope": _SCOPE, "query": _STRING, "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        "offset": {"type": "integer", "minimum": 0}}),
    "memory_add": ("用户明确要求记住时保存事实或偏好；key 用稳定的英文主题，例如 test_command。", {
        "scope": _SCOPE, "key": _STRING, "content": _STRING}),
    "memory_update": ("用户明确要求修正记忆时更新原记录；先查询当前 ID 和 revision，不盲目覆盖冲突。", {
        "scope": _SCOPE, "id": _STRING, "content": _STRING, "expected_revision": _VERSION}),
    "memory_delete": ("用户明确要求忘记时删除当前范围记录；先查询 ID 和 revision。", {
        "scope": _SCOPE, "id": _STRING, "expected_revision": _VERSION}),
}

TOOL_DEFINITIONS = [
    {"type": "function", "function": {
        "name": name, "description": description, "strict": True,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(properties), "additionalProperties": False},
    }} for name, (description, properties) in _SPECS.items()
]


def _handler(name):
    def execute(arguments):
        required = set(_SPECS[name][1])
        optional = {"limit", "offset"} if name == "memory_search" else set()
        if not required - optional <= arguments.keys() or arguments.keys() - required:
            raise ValueError("记忆工具参数缺失或包含未提供的字段。")
        access = current_memory()
        method = getattr(access.store, name.removeprefix("memory_"))
        kwargs = dict(arguments)
        if name in {"memory_add", "memory_update"}:
            kwargs["source"] = access.source
        try:
            result = method(access.context, **kwargs)
        except MemoryFailure as exc:
            result = exc.result
        return json.dumps(result, ensure_ascii=False)
    return execute


TOOL_HANDLERS = {name: _handler(name) for name in _SPECS}
