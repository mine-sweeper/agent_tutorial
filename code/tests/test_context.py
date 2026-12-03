"""验证预算边界、完整轮次、摘要失败及来源可还原性；不调用真实模型。"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.context import ContextBudgetError, ContextManager, ContextPolicy, parse_notes, request_size


def response(text: str, reason: str = "stop"):
    return SimpleNamespace(
        id="test", choices=[SimpleNamespace(
            message=SimpleNamespace(content=text, tool_calls=[]), finish_reason=reason,
        )], usage=SimpleNamespace(prompt_tokens=11, completion_tokens=7),
    )


def notes(budget="150 元"):
    return {"goal": "安排家庭出游", "constraints": ["不自驾", "8 岁儿童", budget],
            "facts": ["活动费 60 元，来自 inputs/weekend-trip/activities.md 的亲子观鸟小节"],
            "decisions": [], "open_questions": ["家到总站的费用尚未提供"]}


def history():
    return [
        {"role": "system", "content": "固定模板与根目录 AGENTS.md"},
        {"role": "user", "content": "预算180元，不自驾，带8岁儿童"},
        {"role": "assistant", "content": "先核对材料。"},
        {"role": "user", "content": "预算改成150元，其余要求不变"},
        {"role": "assistant", "content": "已按150元继续。"},
        {"role": "user", "content": "请给出最终建议。"},
    ]


class ContextTest(unittest.TestCase):
    def test_metadata_omits_body_unless_trace_is_explicit(self):
        original = [history()[0], {"role": "user", "content": "只在显式轨迹出现的独特正文"}]
        for trace in (False, True):
            manager = ContextManager(ContextPolicy(mode="full"), trace=trace)
            with self.subTest(trace=trace), self.assertLogs("agent.context", level="INFO") as logs:
                manager.prepare(original, [], Mock())
            output = "\n".join(logs.output)
            self.assertEqual(original[-1]["content"] in output, trace)
            self.assertIn('"origin":"current_task"', output)

    def test_recent_drops_whole_turns_and_keeps_current_tool_pairs(self):
        original = history()
        original += [
            {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function",
              "function": {"name": "read_file", "arguments": '{"path":"inputs/a.md"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "结果"},
        ]
        manager = ContextManager(ContextPolicy(mode="recent", keep_turns=1))
        model = Mock()
        selected = manager.prepare(original, [], model)
        self.assertEqual(selected, [original[0], *original[3:]])
        self.assertEqual(selected[-1]["tool_call_id"], "c1")
        self.assertEqual(len(original), 8)
        model.assert_not_called()

    def test_summary_updates_notes_and_retains_root_rules_and_current_task(self):
        original = history()
        model = Mock(return_value=response(json.dumps(notes(), ensure_ascii=False)))
        manager = ContextManager(ContextPolicy(keep_turns=0))
        selected = manager.prepare(original, [], model)
        self.assertEqual(selected[0], original[0])
        self.assertEqual(selected[-1], original[-1])
        self.assertEqual(manager.notes["constraints"], ["不自驾", "8 岁儿童", "150 元"])
        self.assertNotIn("180", selected[1]["content"])
        self.assertEqual(selected[1]["role"], "user")
        summary_payload = json.loads(model.call_args.args[0][1]["content"])
        self.assertIn("预算改成150元", summary_payload["records"][2]["content"])
        self.assertEqual(manager.summary_prompt_tokens, 11)
        # 原始前缀不会在下一次工具调用前再次摘要。
        again = manager.prepare(original, [], model)
        self.assertEqual(again, selected)
        self.assertEqual(model.call_count, 1)
        extended = [*original, {"role": "assistant", "content": "待核对出发地"},
                    {"role": "user", "content": "我从总站出发"}]
        manager.prepare(extended, [], model)
        payload = json.loads(model.call_args.args[0][1]["content"])
        self.assertEqual(payload["previous_notes"], notes())
        self.assertEqual(payload["records"][0], original[-1])

    def test_bad_or_truncated_summary_does_not_remove_history(self):
        for answer, reason in (("不是JSON", "stop"), ('{"goal":"半截', "length"), ('{"goal":"缺字段"}', "stop")):
            manager = ContextManager(ContextPolicy(keep_turns=0))
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                manager.prepare(history(), [], Mock(return_value=response(answer, reason)))
            self.assertEqual(manager.removed, 0)
            self.assertIsNone(manager.notes)

    def test_full_mode_includes_tool_schema_and_rejects_before_call(self):
        original = [history()[0], history()[-1]]
        tools = [{"description": "很长的工具说明" * 200}]
        policy = ContextPolicy(mode="full", window=request_size(original) + 200,
                               output_reserve=50, summary_tokens=50, safety_margin=10)
        manager = ContextManager(policy)
        model = Mock()
        self.assertEqual(manager.prepare(original, [], model), original)
        with self.assertRaises(ContextBudgetError):
            manager.prepare(original, tools, model)
        model.assert_not_called()

    def test_pressure_can_remove_more_than_keep_turns(self):
        original = history()
        original[2] = {"role": "assistant", "content": "旧答复" * 300}
        original[4] = {"role": "assistant", "content": "另一段旧答复" * 300}
        manager = ContextManager(ContextPolicy(mode="recent", keep_turns=10, window=1000,
                                              output_reserve=100, safety_margin=100, summary_tokens=100))
        self.assertEqual(manager.prepare(original, [], Mock()), [original[0], original[-1]])

    def test_current_material_is_never_silently_cut(self):
        original = [history()[0], {"role": "user", "content": "长材料" * 300}]
        manager = ContextManager(ContextPolicy(mode="recent", window=1000, output_reserve=100,
                                              safety_margin=100, summary_tokens=100))
        with self.assertRaises(ContextBudgetError):
            manager.prepare(original, [], Mock())
        self.assertEqual(manager.removed, 0)

    def test_summary_batches_stay_within_input_limit(self):
        original = [history()[0]]
        for _ in range(5):
            original += [{"role": "user", "content": "记录" * 150}, {"role": "assistant", "content": "答复" * 150}]
        original.append({"role": "user", "content": "现在总结"})
        policy = ContextPolicy(keep_turns=0, window=6500, output_reserve=800, safety_margin=300)
        manager = ContextManager(policy)
        model = Mock(return_value=response(json.dumps(notes(), ensure_ascii=False)))
        manager.prepare(original, [], model)
        self.assertGreater(model.call_count, 1)
        for call in model.call_args_list:
            self.assertLessEqual(request_size(call.args[0]), policy.input_limit)
            self.assertEqual(call.kwargs["max_tokens"], policy.summary_tokens)

    def test_manager_rejects_different_history(self):
        manager = ContextManager(ContextPolicy(mode="recent", keep_turns=0))
        manager.prepare(history(), [], Mock())
        changed = history()
        changed[1] = {"role": "user", "content": "另一位用户的任务"}
        with self.assertRaises(ValueError):
            manager.prepare(changed, [], Mock())

    def test_invalid_policy_and_note_types(self):
        for kwargs in ({"window": 100}, {"keep_turns": -1}, {"mode": "oops"}, {"output_reserve": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ContextPolicy(**kwargs)
        bad = notes()
        bad["constraints"] = "不应是字符串"
        with self.assertRaises(ValueError):
            parse_notes(json.dumps(bad))


class ContextLoopTest(unittest.TestCase):
    def test_summarization_usage_is_included_in_turn_total(self):
        from agent import agent as agent_module

        manager = ContextManager(ContextPolicy(keep_turns=0))
        messages = [agent_module.Message(m["role"], m["content"]) for m in history()[1:]]
        replies = [response(json.dumps(notes(), ensure_ascii=False)), response("建议核对出发地")]
        with patch.object(agent_module, "create_chat_completion", side_effect=replies) as model:
            result = agent_module.chat_once(messages, instructions="根规则", context=manager)
        self.assertEqual(result.prompt_tokens, 22)
        self.assertEqual(result.completion_tokens, 14)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(model.call_args.kwargs["max_tokens"], manager.policy.output_reserve)

    def test_oversized_tool_result_stops_before_second_model_call(self):
        from agent import agent as agent_module

        initial = request_size([
            {"role": "system", "content": "根规则"},
            {"role": "user", "content": "读材料"},
        ], agent_module.TOOL_DEFINITIONS)
        # 给首个请求留出空间，再用大工具结果触发边界；不依赖工具目录的固定大小。
        manager = ContextManager(ContextPolicy(mode="recent", window=initial + 4096))
        function = SimpleNamespace(name="read_file", arguments='{"path":"inputs/a.md"}')
        call = SimpleNamespace(id="c1", function=function)
        message = SimpleNamespace(tool_calls=[call], model_dump=lambda **kwargs: {
            "role": "assistant", "tool_calls": [{"id": "c1", "type": "function",
                "function": {"name": function.name, "arguments": function.arguments}}],
        })
        result = response("")
        result.choices[0].message = message
        with patch.object(agent_module, "create_chat_completion", return_value=result) as model, patch.object(
            agent_module, "execute_tool", return_value="大段材料" * 1000,
        ):
            with self.assertRaises(ContextBudgetError):
                agent_module.chat_once([agent_module.Message("user", "读材料")], instructions="根规则", context=manager)
        self.assertEqual(model.call_count, 1)


if __name__ == "__main__":
    unittest.main()
