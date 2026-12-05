"""测量不可漏记、失败回退、会话边界和评分器的关键行为。"""

import importlib
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
from openai import OpenAI

from openai.types.completion_usage import CompletionUsage
from agent import agent as loop
from agent.request_trace import request_trace, trace_contents, usage_fields, summarize_requests, observe_requests
from agent.profile import load_events, report, estimate_cost
from agent.routing import routed_chat_once, load_simple_prompt

llm = importlib.import_module("agent.llm")


def completion(text, usage=None, finish="stop"):
    return SimpleNamespace(id="response", model="test-model", usage=usage,
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=text, tool_calls=[]))])


class PerformanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "requests.jsonl"
        self.usage = CompletionUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110,
            prompt_tokens_details={"cached_tokens": 80, "cache_write_tokens": 5})

    @contextmanager
    def transport(self, responses):
        call = Mock(side_effect=responses)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call)))
        with patch.object(llm, "_client", return_value=client), \
                patch.object(loop, "create_chat_completion", llm.create_chat_completion), \
                patch.dict("os.environ", {"OPENAI_MODEL": "main"}), request_trace(self.path, "session"):
            yield call

    def test_optional_defaults_missing_usage_and_pending_are_unknown(self):
        missing = CompletionUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110,
                                  prompt_tokens_details={})
        self.assertIsNone(usage_fields(missing)["cached_tokens"])
        with self.transport([completion("ok", missing), TimeoutError("secret-error")]):
            llm.create_chat_completion([{"role": "user", "content": "private material"}])
            with self.assertRaises(TimeoutError):
                llm.create_chat_completion([{"role": "user", "content": "private material"}])
        text = self.path.read_text()
        self.assertNotIn("private material", text)
        self.assertNotIn("secret-error", text)
        events = load_events([self.path, self.path])
        totals = summarize_requests(events)
        self.assertEqual(totals["model_requests"], 2)
        self.assertEqual(totals["prompt_tokens"], 100)
        self.assertFalse(totals["usage_complete"])
        self.assertFalse(totals["cache_usage_complete"])
        events.append({"event": "llm_request", "request_id": "pending", "model": "main", "purpose": "main"})
        self.assertEqual(summarize_requests(events)["pending_requests"], 1)
        self.assertIn("pending", report(events))

    def test_content_opt_in_and_usage_not_double_counted(self):
        with self.transport([completion("ok", self.usage)]), trace_contents(True):
            llm.create_chat_completion([{"role": "user", "content": "inspect-this"}])
        events = load_events([self.path])
        self.assertIn("inspect-this", self.path.read_text())
        self.assertEqual(summarize_requests(events)["prompt_tokens"], 100)
        result = events[-1]
        self.assertAlmostEqual(estimate_cost(result, {"input": 1, "cached_input": .1, "cache_write": 2, "output": 3}),
                               (15 + 8 + 10 + 30) / 1_000_000)
        self.assertIsNone(estimate_cost(result, {"input": 1, "cached_input": .1, "output": 3}))

    def test_actual_sdk_payload_and_response_usage_are_recorded(self):
        payloads = []
        def handler(request):
            payloads.append(json.loads(request.content))
            return httpx.Response(200, headers={"x-request-id": "provider-id"}, json={
                "id": "sdk-response", "object": "chat.completion", "created": 0, "model": "sdk-model",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "答复"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
                          "prompt_tokens_details": {"cached_tokens": 64}}})
        client = OpenAI(api_key="fixture", base_url="https://fixture.invalid/v1", max_retries=0,
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        self.addCleanup(client.close)
        with patch.object(llm, "_client", return_value=client), request_trace(self.path, "sdk-session"), \
                patch.dict("os.environ", {"OPENAI_MODEL": "configured-model"}):
            llm.create_chat_completion([{"role": "user", "content": "实际 SDK 请求"}], max_tokens=100,
                                       extra_body={"enable_thinking": False})
        self.assertEqual(payloads[0]["model"], "configured-model")
        self.assertEqual(payloads[0]["messages"][0]["content"], "实际 SDK 请求")
        self.assertIs(payloads[0]["enable_thinking"], False)
        self.assertNotIn("extra_body", payloads[0])
        self.assertIs(load_events([self.path])[0]["enable_thinking"], False)
        result = load_events([self.path])[-1]
        self.assertEqual(result["provider_request_id"], "provider-id")
        self.assertEqual(result["cached_tokens"], 64)
        self.assertEqual(result["model"], "sdk-model")
        self.assertIsNone(result["cache_write_tokens"])

    def test_routing_direct_uses_two_low_cost_requests_without_tools(self):
        full_harness = "完整 Harness 私有规则、Skill 目录与工作区配置"
        with self.transport([completion('{"route":"direct"}', self.usage), completion("水结冰", self.usage)]) as call:
            reply = routed_chat_once([loop.Message("user", "水为什么结冰？")], router_model="cheap", instructions=full_harness)
        self.assertEqual(reply.model_requests, 2)
        self.assertEqual(reply.prompt_tokens, 200)
        self.assertEqual([c.kwargs["model"] for c in call.call_args_list], ["cheap", "cheap"])
        self.assertTrue(all("tools" not in c.kwargs for c in call.call_args_list))
        direct_messages = call.call_args_list[1].kwargs["messages"]
        self.assertEqual(direct_messages, [{"role": "system", "content": load_simple_prompt()},
                                          {"role": "user", "content": "水为什么结冰？"}])
        self.assertNotIn(full_harness, json.dumps([c.kwargs for c in call.call_args_list], ensure_ascii=False))
        self.assertEqual([e["purpose"] for e in load_events([self.path]) if e["event"] == "llm_request"], ["route", "direct"])

    def test_routing_failure_falls_back_and_accounts_unknown_cost(self):
        events = []
        with self.transport([TimeoutError(), completion("常规回答", self.usage)]):
            reply = routed_chat_once([loop.Message("user", "问题")], router_model="cheap", instructions="rules", on_event=events.append)
        self.assertEqual(reply.text, "常规回答")
        self.assertEqual(reply.model_requests, 2)
        self.assertIsNone(reply.prompt_tokens)
        self.assertEqual(events[-1]["reason"], "classification_failed")

    def test_router_prompt_is_loaded_from_file_and_empty_file_falls_back(self):
        prompt_file = self.root / "route.md"
        prompt_file.write_text("这是一份独立的分类提示词。", encoding="utf-8")
        with patch("agent.routing.ROUTER_PROMPT_PATH", prompt_file), \
                self.transport([completion('{"route":"direct"}', self.usage), completion("你好！", self.usage)]) as calls:
            routed_chat_once([loop.Message("user", "你好")], router_model="cheap", instructions="original rules")
        self.assertEqual(calls.call_args_list[0].kwargs["messages"][0]["content"], prompt_file.read_text())
        prompt_file.write_text("  \n", encoding="utf-8")
        events = []
        with patch("agent.routing.ROUTER_PROMPT_PATH", prompt_file), self.transport([completion("你好！", self.usage)]) as calls:
            routed_chat_once([loop.Message("user", "你好")], router_model="cheap", instructions="original rules", on_event=events.append)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(calls.call_args.kwargs["model"], "main")
        self.assertEqual(events[-1]["reason"], "classification_failed")

    def test_simple_answer_always_disables_thinking_and_fallback_keeps_main_settings(self):
        for mode in ("default", "off"):
            with self.transport([completion('{"route":"direct"}', self.usage), completion("你好！", self.usage)]) as calls:
                routed_chat_once([loop.Message("user", "你好")], router_model="cheap", router_thinking=mode, instructions="rules")
            self.assertEqual(calls.call_args_list[1].kwargs["extra_body"], {"enable_thinking": False})
            if mode == "off":
                self.assertEqual(calls.call_args_list[0].kwargs["extra_body"], {"enable_thinking": False})
            else:
                self.assertNotIn("extra_body", calls.call_args_list[0].kwargs)
        events = []
        with self.transport([ValueError("unsupported extension"), completion("你好！", self.usage)]) as calls:
            reply = routed_chat_once([loop.Message("user", "你好")], router_model="cheap", router_thinking="off",
                                     instructions="rules", on_event=events.append)
        self.assertEqual(reply.model_requests, 2)
        self.assertEqual(events[-1]["reason"], "classification_failed")
        self.assertNotIn("extra_body", calls.call_args_list[1].kwargs)
        self.assertEqual(calls.call_args_list[1].kwargs["model"], "main")

    def test_simple_answer_rejection_falls_back_without_disabling_main_thinking(self):
        events = []
        with self.transport([completion('{"route":"direct"}', self.usage),
                             ValueError("unsupported thinking parameter"), completion("你好！", self.usage)]) as calls:
            reply = routed_chat_once([loop.Message("user", "你好")], router_model="cheap", router_thinking="off",
                                     instructions="original rules", on_event=events.append)
        self.assertEqual(reply.model_requests, 3)
        self.assertEqual(events[-1]["reason"], "direct_failed")
        self.assertEqual(calls.call_args_list[1].kwargs["extra_body"], {"enable_thinking": False})
        self.assertNotIn("extra_body", calls.call_args_list[2].kwargs)
        self.assertEqual(calls.call_args_list[2].kwargs["model"], "main")
        self.assertEqual(calls.call_args_list[2].kwargs["messages"][0]["content"], "original rules")

    def test_direct_truncation_and_invalid_classification_fall_back(self):
        for classifier, replies, expected_count in (
            ('{"route":"direct"}', [completion("half", self.usage, "length"), completion("final", self.usage)], 3),
            ('{"route":"direct","extra":true}', [completion("final", self.usage)], 2),
        ):
            with self.transport([completion(classifier, self.usage), *replies]) as call:
                result = routed_chat_once([loop.Message("user", "问题")], router_model="cheap", instructions="rules")
            self.assertEqual(result.text, "final")
            self.assertEqual(call.call_count, expected_count)
            self.assertEqual(call.call_args.kwargs["messages"][0]["content"], "rules")

    def test_attachments_history_and_project_do_not_take_direct_path(self):
        for history, kwargs in (([loop.Message("user", "读文件")], {"attachments": ["inputs/a.md"]}),
                                ([loop.Message("user", "之前"), loop.Message("assistant", "背景"), loop.Message("user", "继续")], {}),
                                ([loop.Message("user", "项目")], {"allow_direct": False})):
            with self.transport([completion("done", self.usage)]) as call:
                routed_chat_once(history, router_model="cheap", instructions="rules", **kwargs)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.kwargs["model"], "main")



if __name__ == "__main__":
    unittest.main()
