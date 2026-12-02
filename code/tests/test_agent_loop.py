"""验证模型提出 exec 调用后，程序执行并把结果送回模型。"""

from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# 此测试用假模型响应检查调用循环，不需要连接模型服务。
fake_llm = types.ModuleType("agent.llm")
fake_llm.create_chat_completion = lambda *args, **kwargs: None
previous_llm = sys.modules.get("agent.llm")
sys.modules["agent.llm"] = fake_llm
try:
    from agent import agent as agent_module
finally:
    if previous_llm is None:
        del sys.modules["agent.llm"]
    else:
        sys.modules["agent.llm"] = previous_llm

from agent.tools import exec as exec_module


def completion(message, finish_reason: str, completion_id: str):
    return SimpleNamespace(
        id=completion_id,
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        usage=SimpleNamespace(prompt_tokens=2, completion_tokens=3),
    )


class AgentLoopTest(unittest.TestCase):
    def test_exec_result_goes_back_with_matching_call_id(self) -> None:
        call = SimpleNamespace(
            id="call_1",
            function=SimpleNamespace(
                name="exec", arguments=json.dumps({"command": "printf hello"})
            ),
        )
        tool_request = SimpleNamespace(
            content=None,
            tool_calls=[call],
            model_dump=lambda exclude_none: {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "exec",
                            "arguments": call.function.arguments,
                        },
                    }
                ],
            },
        )
        final = SimpleNamespace(content="完成", tool_calls=[])
        responses = [
            completion(tool_request, "tool_calls", "first"),
            completion(final, "stop", "second"),
        ]

        with tempfile.TemporaryDirectory() as workspace:
            with patch.object(exec_module, "WORKSPACE_DIR", Path(workspace)), patch.object(exec_module, "EXEC_SANDBOX", False):
                with patch.object(
                    agent_module, "create_chat_completion", side_effect=responses
                ) as model:
                    reply = agent_module.chat_once(
                        [agent_module.Message(role="user", content="打印 hello")],
                        trace_tools=True,
                    )

        self.assertEqual(model.call_count, 2)
        self.assertEqual(reply.text, "完成")
        self.assertEqual(reply.tool_calls, ("exec",))
        self.assertEqual(reply.tool_trace[0]["call_id"], "call_1")
        tool_result = json.loads(reply.tool_trace[0]["result"])
        self.assertIn("stdout", tool_result, tool_result)
        self.assertEqual(tool_result["stdout"], "hello")
        second_request = model.call_args_list[1].args[0]
        self.assertEqual(second_request[-1]["role"], "tool")
        self.assertEqual(second_request[-1]["tool_call_id"], "call_1")


if __name__ == "__main__":
    unittest.main()
