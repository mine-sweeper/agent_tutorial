"""Agent 可用工具的统一入口。"""

def execute_tool(name, arguments):
    from agent.tools.registry import execute_tool as execute
    return execute(name, arguments)


def __getattr__(name):
    if name == "TOOL_DEFINITIONS":
        from agent.tools.registry import TOOL_DEFINITIONS
        return TOOL_DEFINITIONS
    raise AttributeError(name)

__all__ = ["TOOL_DEFINITIONS", "execute_tool"]
