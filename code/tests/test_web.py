"""网页模式、分页、站点边界和固定材料的证据缺口。"""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.tools.web import TextParser, WebConfig, _checked_url, bind_web, web_read, web_search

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
        for url in ("http://www.apple.com/", "https://127.0.0.1/", "https://www.apple.com.evil.test/",
                    "https://user:pass@www.apple.com/", "https://www.apple.com:8000/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _checked_url(url, ("www.apple.com",), resolve=False)
        with patch("agent.tools.web.socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 443))]):
            with self.assertRaises(ValueError):
                _checked_url("https://www.apple.com/", ("www.apple.com",))
        with bind_web(WebConfig("snapshot", SOURCES)), self.assertRaises(ValueError):
            web_read({"url": "https://www.apple.com/", "start": True})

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
