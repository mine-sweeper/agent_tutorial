"""浏览器权限、真实页面状态、异常清理和 Session 隔离。"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from contextlib import redirect_stderr

from agent.runtime import RuntimeOptions, bind_runtime, runtime_turn, runtime_prompt
from agent.cli import main
from agent.tools.browser import BrowserConfig, BrowserSession, DEMO_ORIGIN, bind_browser, browser_use
from agent.tools.registry import available_definitions
from agent.workspace import ToolScope, bind_scope


class BrowserPolicyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scope = ToolScope(self.root, self.root / "skills")

    def test_off_is_lazy_and_not_advertised(self):
        with bind_scope(self.scope), bind_runtime(RuntimeOptions(disable_subagents=True)), runtime_turn(None):
            self.assertNotIn("browser_use", [x["function"]["name"] for x in available_definitions()])
            self.assertNotIn("浏览器模式", runtime_prompt())
            self.assertFalse(json.loads(browser_use({"action": "open", "url": DEMO_ORIGIN}))["ok"])
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo")) as browser:
            self.assertIsNone(browser.driver)
        with bind_scope(self.scope), bind_runtime(RuntimeOptions(browser_mode="demo", disable_subagents=True)), runtime_turn(None):
            self.assertIn("browser_use", [x["function"]["name"] for x in available_definitions()])
        self.assertFalse((self.root / "artifacts").exists())

    def test_cli_rejects_incompatible_modes_before_creating_session(self):
        for args in (["single", "--browser-mode", "demo", "--route"],
                     ["goal", "--browser-mode", "demo"],
                     ["chat", "--browser-mode", "demo", "--disable-tools"],
                     ["single", "--browser-timeout-ms", "0"]):
            with patch("agent.cli.Session.create") as create, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    main(args)
                create.assert_not_called()

    def test_invalid_config_and_model_approval_do_not_start_browser(self):
        for kwargs in ({"mode": "bad"}, {"timeout_ms": 0}, {"hosts": ("*.example.com",)}):
            with self.assertRaises(ValueError):
                BrowserConfig(**kwargs)
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo")) as browser:
            for arguments in ({"action": "click", "ref": "x", "approved": True},
                              {"action": "evaluate", "script": "1"},
                              {"action": "observe", "start": True},
                              {"action": "open", "url": "file:///etc/passwd"},
                              {"action": "open", "url": "https://docs.agent.test.evil/"}):
                self.assertFalse(browser.call(arguments)["ok"])
                self.assertIsNone(browser.driver)

    def test_request_boundary_covers_subresources_and_write_methods(self):
        with bind_scope(self.scope):
            browser = BrowserSession(BrowserConfig("online", ("docs.python.org",)))
        with patch("agent.tools.browser._checked_url", side_effect=lambda url, hosts:
                   url if url.startswith("https://docs.python.org/") else (_ for _ in ()).throw(ValueError("站点不允许"))):
            for method, url, allowed in (("GET", "https://docs.python.org/a.js", True),
                                         ("POST", "https://docs.python.org/submit", False),
                                         ("GET", "https://other.example/a.js", False)):
                route = Mock(request=SimpleNamespace(method=method, url=url))
                route.fetch.return_value.status = 200
                browser._route(route)
                self.assertEqual(route.fulfill.called, allowed)
                self.assertEqual(route.abort.called, not allowed)
                if allowed:
                    route.fetch.assert_called_once_with(max_redirects=0, timeout=8000)
                    route.fetch.return_value.dispose.assert_called_once()

            redirect = Mock(request=SimpleNamespace(method="GET", url="https://docs.python.org/redirect"))
            redirect.fetch.return_value.status = 302
            browser._route(redirect)
            redirect.abort.assert_called_once()
            redirect.fulfill.assert_not_called()
            redirect.fetch.return_value.dispose.assert_called_once()

    def test_online_controls_require_human_handoff(self):
        with bind_scope(self.scope):
            browser = BrowserSession(BrowserConfig("online"))
        self.assertFalse(browser._permission("click", {"tag": "button", "id": "send", "label": "Search"}))
        self.assertFalse(browser._permission("fill", {"tag": "input", "type": "password"}))
        self.assertTrue(browser._permission("fill", {"tag": "input", "type": "search"}))

    def test_browser_hosts_remain_restricted_with_shared_web_validator(self):
        self.assertIsNone(RuntimeOptions().web_hosts)
        with bind_scope(self.scope):
            browser = BrowserSession(BrowserConfig("online"))
        public_address = [(None, None, None, None, ("1.1.1.1", 443))]
        with patch("agent.tools.web.socket.getaddrinfo", return_value=public_address):
            self.assertEqual(browser._url("https://docs.python.org/"), "https://docs.python.org/")
            with self.assertRaises(ValueError):
                browser._url("https://example.org/")

    def test_cleanup_continues_after_context_close_failure(self):
        with bind_scope(self.scope):
            browser = BrowserSession(BrowserConfig("demo"))
        browser.context = Mock()
        browser.context.close.side_effect = RuntimeError("closed")
        browser.browser, browser.driver = Mock(), Mock()
        browser.close()
        browser.browser.close.assert_called_once()
        browser.driver.stop.assert_called_once()
        browser.close()
        browser.driver.stop.assert_called_once()


@unittest.skipUnless(os.getenv("RUN_BROWSER_TESTS") == "1", "设置 RUN_BROWSER_TESTS=1 运行真实 Chromium 检查")
class BrowserIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scope = ToolScope(self.root, self.root / "skills")

    def ref(self, observation, label):
        return next(x["ref"] for x in observation["elements"] if x["label"] == label)

    def ok(self, browser, **arguments):
        result = browser.call(arguments)
        self.assertTrue(result["ok"], result)
        return result

    def test_two_versions_dynamic_search_details_and_evidence(self):
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo")) as browser:
            page = self.ok(browser, action="open", url=DEMO_ORIGIN + "/")
            self.assertNotIn("单条记录不得超过", page["text"])
            for version, expected in (("1.0", "每次最多 1000 条"), ("2.0", "单条记录不得超过 5 MiB")):
                page = self.ok(browser, action="select", ref=self.ref(page, "文档版本"), value=version)
                page = self.ok(browser, action="fill", ref=self.ref(page, "搜索文档"), text="流式导出")
                page = self.ok(browser, action="click", ref=self.ref(page, "搜索"))
                page = self.ok(browser, action="wait", text="搜索完成")
                page = self.ok(browser, action="click", ref=self.ref(page, "流式导出说明"))
                self.assertNotIn(expected, page["text"])
                page = self.ok(browser, action="click", ref=self.ref(page, "展开使用限制"))
                self.assertIn(expected, page["text"])
                self.assertIn("version=" + version, page["url"])
                self.assertTrue(self.scope.resolve(page["screenshot"]).is_file())
                saved = json.loads(self.scope.resolve(page["observation_file"]).read_text())
                self.assertIn(expected, saved["text"])
            connection = browser.browser
        self.assertFalse(connection.is_connected())
        events = [json.loads(line) for line in self.scope.resolve(browser.directory + "/trajectory.jsonl").read_text().splitlines()]
        self.assertTrue(events[-1]["ok"])
        self.assertEqual(events[-1]["action"], "close")

    def test_old_reference_detached_element_and_timeout_are_not_success(self):
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo", timeout_ms=200)) as browser:
            page = self.ok(browser, action="open", url=DEMO_ORIGIN)
            old = self.ref(page, "搜索文档")
            page = self.ok(browser, action="observe")
            self.assertFalse(browser.call({"action": "fill", "ref": old, "text": "导出"})["ok"])
            page = self.ok(browser, action="observe")
            ref = self.ref(page, "搜索文档")
            browser.page.locator("#query").evaluate("el => el.replaceWith(el.cloneNode())")
            self.assertFalse(browser.call({"action": "fill", "ref": ref, "text": "导出"})["ok"])
            failed = browser.call({"action": "wait", "text": "永远不会出现的文本"})
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["error_type"], "TimeoutError")
            self.ok(browser, action="observe")

    def test_popup_dialog_confirmation_and_blocked_requests(self):
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo")) as browser:
            page = self.ok(browser, action="open", url=DEMO_ORIGIN)
            page = self.ok(browser, action="click", ref=self.ref(page, "边界练习"))
            page = self.ok(browser, action="click", ref=self.ref(page, "显示提示框"))
            self.assertIn("dialog_dismissed", [x["kind"] for x in page["notices"]])
            page = self.ok(browser, action="click", ref=self.ref(page, "打开新窗口"))
            self.assertEqual(len(browser.context.pages), 1)
            page = self.ok(browser, action="observe")
            blocked = browser.call({"action": "click", "ref": self.ref(page, "发送反馈")})
            self.assertTrue(blocked["requires_confirmation"])
            self.assertEqual(browser.page.locator("#sent").inner_text(), "反馈尚未发送。")
            self.assertFalse(browser.call({"action": "click", "ref": self.ref(page, "跳转其他站点")})["ok"])
            browser.page.evaluate("fetch('/', {method:'POST'}).catch(()=>{})")
            page = self.ok(browser, action="observe")
            self.assertIn("request_blocked", [x["kind"] for x in page["notices"]])

    def test_pagination_is_explicit_and_capped(self):
        with bind_scope(self.scope), bind_browser(BrowserConfig("demo")) as browser:
            self.ok(browser, action="open", url=DEMO_ORIGIN)
            browser.page.evaluate("document.body.textContent='a'.repeat(100010)")
            first = self.ok(browser, action="observe")
            second = self.ok(browser, action="observe", start=first["next_start"])
            self.assertEqual(len(first["text"]), 6000)
            self.assertEqual(second["start"], 6000)
            self.assertTrue(first["capture_truncated"])

    def test_session_cookies_do_not_survive_and_exception_releases_browser(self):
        with bind_scope(self.scope):
            with self.assertRaisesRegex(RuntimeError, "task failed"):
                with bind_browser(BrowserConfig("demo")) as browser:
                    self.ok(browser, action="open", url=DEMO_ORIGIN)
                    browser.page.evaluate("document.cookie='private=first'")
                    connection = browser.browser
                    raise RuntimeError("task failed")
            self.assertFalse(connection.is_connected())
            with bind_browser(BrowserConfig("demo")) as other:
                self.ok(other, action="open", url=DEMO_ORIGIN)
                self.assertEqual(other.context.cookies(), [])
                self.assertNotEqual(other.directory, browser.directory)
                self.ok(other, action="close")
                self.assertFalse(other.call({"action": "open", "url": DEMO_ORIGIN})["ok"])


if __name__ == "__main__":
    unittest.main()
