"""集中登记工具定义和实现；新增工具时在这里注册对应模块。"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from agent.tools.files import TOOL_DEFINITIONS as FILE_TOOL_DEFINITIONS
from agent.tools.files import TOOL_HANDLERS as FILE_TOOL_HANDLERS
from agent.tools.exec import TOOL_DEFINITIONS as EXEC_TOOL_DEFINITIONS
from agent.tools.exec import TOOL_HANDLERS as EXEC_TOOL_HANDLERS
from agent.tools.memory import TOOL_DEFINITIONS as MEMORY_TOOL_DEFINITIONS
from agent.tools.memory import TOOL_HANDLERS as MEMORY_TOOL_HANDLERS
from agent.tools.web import TOOL_DEFINITIONS as WEB_TOOL_DEFINITIONS
from agent.tools.web import TOOL_HANDLERS as WEB_TOOL_HANDLERS
from agent.tools.browser import TOOL_DEFINITIONS as BROWSER_TOOL_DEFINITIONS
from agent.tools.browser import TOOL_HANDLERS as BROWSER_TOOL_HANDLERS
from agent.subagents import TOOL_DEFINITIONS as SUBAGENT_TOOL_DEFINITIONS
from agent.subagents import TOOL_HANDLERS as SUBAGENT_TOOL_HANDLERS
from agent.tools.policy import tool_allowed

logger = logging.getLogger(__name__)

# 新增一类工具时，合并它的定义列表和处理函数映射。
TOOL_DEFINITIONS = [*FILE_TOOL_DEFINITIONS, *EXEC_TOOL_DEFINITIONS, *MEMORY_TOOL_DEFINITIONS,
                    *WEB_TOOL_DEFINITIONS, *BROWSER_TOOL_DEFINITIONS, *SUBAGENT_TOOL_DEFINITIONS]
TOOL_HANDLERS: dict[str, Callable[[dict[str, Any]], str]] = {
    **FILE_TOOL_HANDLERS,
    **EXEC_TOOL_HANDLERS,
    **MEMORY_TOOL_HANDLERS,
    **WEB_TOOL_HANDLERS,
    **BROWSER_TOOL_HANDLERS,
    **SUBAGENT_TOOL_HANDLERS,
}


def available_definitions() -> list[dict]:
    return [definition for definition in TOOL_DEFINITIONS if tool_allowed(definition["function"]["name"])]


def execute_tool(name: str, arguments: dict[str, Any]) -> str:
    """按模型返回的工具名分发执行，并将错误转成工具结果。"""
    handler = TOOL_HANDLERS.get(name) if tool_allowed(name) else None
    if handler is None:
        result = {"error": f"未提供此工具：{name}"}
    else:
        try:
            return handler(arguments)
        except (OSError, ValueError) as exc:
            logger.info("tool_error name=%s error=%s", name, exc)
            result = {"error": str(exc)}
    return json.dumps(result, ensure_ascii=False)
