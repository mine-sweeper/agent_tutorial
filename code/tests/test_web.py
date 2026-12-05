"""网页模式、跨站访问、分页和固定材料的证据缺口。"""

import json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from agent.tools.web import CheckedRedirect, TextParser, WebConfig, _checked_url, bind_web, web_read, web_search

SOURCES = Path(__file__).resolve().parents[1] / "inputs/iphone-research/sources.json"


class WebTest(unittest.TestCase):
    def test_snapshot_search_and_read_never_open_network(self):
        with bind_web(WebConfig("snapshot", SOURCES)), patch("agent.tools.web._download", side_effect=AssertionError):
            result = json.loads(web_search({"query": "2023 iPhone 15 Pro"}))
            self.assertEqual(result["mode"], "snapshot")
            self.assertIn("2023", result["results"][0]["title"])
            page = json.loads(web_read({"url": result["results"][0]["url"], "start": 0}))
            self.assertIn("未", page["text"])
            self.assertEqual(page["mode"], "snapshot")
            self.assertFalse(result["exhaustive"])

    def test_read_pagination_preserves_offsets(self):
        page = json.loads(SOURCES.read_text())["pages"][0]
        with bind_web(WebConfig("snapshot", SOURCES)), patch("agent.tools.web.MAX_TEXT", 20):
            first = json.loads(web_read({"url": page["url"], "start": 0}))
            second = json.loads(web_read({"url": page["url"], "start": first["next_start"]}))
        self.assertEqual(first["text"] + second["text"], page["text"][:40])

    def test_rejects_private_urls_credentials_ports_and_invalid_offsets(self):
        for url in ("http://example.org/", "https://127.0.0.1/", "https://[::1]/",
                    "https://user:pass@example.org/", "https://example.org:8000/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _checked_url(url, resolve=False)
        with patch("agent.tools.web.socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 443))]):
            with self.assertRaises(ValueError):
                _checked_url("https://example.org/")
        with bind_web(WebConfig("snapshot", SOURCES)), self.assertRaises(ValueError):
            web_read({"url": "https://example.org/", "start": True})

    def test_public_domains_are_not_limited_to_the_tutorial_example(self):
        with patch("agent.tools.web.socket.getaddrinfo", return_value=[(None, None, None, None, ("93.184.216.34", 443))]):
            for url in ("https://example.org/", "https://docs.python.org/3/", "https://www.wikipedia.org/"):
                self.assertEqual(_checked_url(url), url)

    def test_online_search_keeps_results_from_different_domains(self):
        candidates = [{"title": "Python", "url": "https://docs.python.org/3/"},
                      {"title": "Wikipedia", "url": "https://www.wikipedia.org/"}]
        payload = json.dumps({"web": {"results": candidates}}).encode()
        with bind_web(WebConfig("online")), patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "test-key"}), patch(
            "agent.tools.web._download", return_value=(payload, "https://api.search.brave.com/")) as download:
            result = json.loads(web_search({"query": "Python"}))
        self.assertEqual(result["results"], candidates)
        self.assertEqual(result["scope"], "public_web")
        self.assertFalse(download.call_args.kwargs["allow_redirects"])

    def test_online_read_keeps_cross_site_links(self):
        html = b'<p>Public page</p><a href="https://docs.python.org/3/">Python</a><a href="/next">Next</a>'
        with bind_web(WebConfig("online")), patch("agent.tools.web._download", return_value=(html, "https://example.org/")):
            result = json.loads(web_read({"url": "https://example.org/", "start": 0}))
        self.assertIn("Public page", result["text"])
        self.assertEqual(result["links"], ["https://docs.python.org/3/", "https://example.org/next"])

    def test_explicit_hosts_restrict_search_read_links_and_redirects(self):
        hosts = ("docs.python.org",)
        candidates = [{"title": "Python", "url": "https://docs.python.org/3/"},
                      {"title": "Other", "url": "https://example.org/"}]
        payload = json.dumps({"web": {"results": candidates}}).encode()
        with bind_web(WebConfig("online", hosts=hosts)), patch.dict(
                "os.environ", {"BRAVE_SEARCH_API_KEY": "test-key"}), patch(
                "agent.tools.web._download", return_value=(payload, "https://api.search.brave.com/")):
            result = json.loads(web_search({"query": "Python"}))
            self.assertEqual(result["results"], candidates[:1])
            self.assertEqual(result["scope"], list(hosts))
            with self.assertRaisesRegex(ValueError, "站点范围"):
                web_read({"url": "https://example.org/", "start": 0})
        html = b'<p>Python</p><a href="https://example.org/">Other</a><a href="/next">Next</a>'
        with bind_web(WebConfig("online", hosts=hosts)), patch(
                "agent.tools.web._download", return_value=(html, "https://docs.python.org/3/")) as download:
            result = json.loads(web_read({"url": "https://docs.python.org/3/", "start": 0}))
        self.assertEqual(result["links"], ["https://docs.python.org/next"])
        self.assertEqual(download.call_args.kwargs["hosts"], hosts)
        with self.assertRaisesRegex(ValueError, "站点范围"):
            CheckedRedirect(hosts=hosts).redirect_request(
                Request("https://docs.python.org/"), None, 302, "Found", {}, "https://example.org/")

    def test_cross_site_redirects_work_but_search_key_is_not_forwarded(self):
        request = Request("https://example.org/")
        with patch("agent.tools.web.socket.getaddrinfo", return_value=[(None, None, None, None, ("93.184.216.34", 443))]):
            redirected = CheckedRedirect().redirect_request(request, None, 302, "Found", {}, "https://www.python.org/")
        self.assertEqual(redirected.full_url, "https://www.python.org/")
        with self.assertRaises(ValueError):
            CheckedRedirect().redirect_request(request, None, 302, "Found", {}, "https://127.0.0.1/")
        with self.assertRaisesRegex(ValueError, "不接受重定向"):
            CheckedRedirect(allow_redirects=False).redirect_request(
                Request("https://api.search.brave.com/", headers={"X-Subscription-Token": "test-key"}),
                None, 302, "Found", {}, "https://example.org/")

    def test_online_search_without_key_is_an_error_not_snapshot_fallback(self):
        with bind_web(WebConfig("online")), patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "BRAVE_SEARCH_API_KEY"):
                web_search({"query": "iPhone"})

    def test_parser_excludes_script_and_keeps_links(self):
        parser = TextParser()
        parser.feed('<h1>Title</h1><script>secret</script><p>price</p><a href="/next">next</a>')
        self.assertNotIn("secret", "".join(parser.parts))
        self.assertEqual(parser.links, ["/next"])


if __name__ == "__main__":
    unittest.main()
