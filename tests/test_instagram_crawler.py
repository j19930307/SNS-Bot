"""
Instagram 爬蟲解析與 embed 重試單元測試
執行方式: python -m unittest discover -s tests -v
"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import instagram_crawler


def _build_embed_html(require_entries: list) -> str:
    payload = json.dumps({"require": require_entries})
    return f"<html><body><script>s.handle({payload});</script></body></html>"


class TestInstagramCrawler(unittest.TestCase):
    def test_extract_embed_shortcode_media_success(self):
        media = {"shortcode": "Dg60NcmHQJn", "is_video": False, "display_url": "https://example.com/1.jpg"}
        context_json = json.dumps({"gql_data": {"shortcode_media": media}})
        html = _build_embed_html([
            ["OtherModule", "init", [], []],
            ["PolarisEmbed", "render", [], [{"contextJSON": context_json}]],
        ])

        parsed, reason = instagram_crawler._extract_embed_shortcode_media(html)
        self.assertEqual(reason, "ok")
        self.assertEqual(parsed, media)

    def test_extract_embed_shortcode_media_tolerates_require_index_shift(self):
        media = {"shortcode": "SHIFT123", "is_video": False}
        context_json = json.dumps({"gql_data": {"shortcode_media": media}})
        html = _build_embed_html([
            ["PolarisEmbed", "render", [], [{"contextJSON": context_json}]],
        ])

        parsed, reason = instagram_crawler._extract_embed_shortcode_media(html)
        self.assertEqual(reason, "ok")
        self.assertEqual(parsed, media)

    def test_extract_embed_shortcode_media_failure_reasons(self):
        parsed, reason = instagram_crawler._extract_embed_shortcode_media("<html><body>no script</body></html>")
        self.assertIsNone(parsed)
        self.assertEqual(reason, "missing_s_handle_script")

        html_no_context = _build_embed_html([["PolarisEmbed", "render", [], [{}]]])
        parsed, reason = instagram_crawler._extract_embed_shortcode_media(html_no_context)
        self.assertIsNone(parsed)
        self.assertEqual(reason, "missing_context_json")

        empty_gql_context = json.dumps({"gql_data": None})
        html_empty_gql = _build_embed_html([["PolarisEmbed", "render", [], [{"contextJSON": empty_gql_context}]]])
        parsed, reason = instagram_crawler._extract_embed_shortcode_media(html_empty_gql)
        self.assertIsNone(parsed)
        self.assertEqual(reason, "empty_gql_data")

    def test_scrape_post_by_embed_retries_and_succeeds(self):
        media = {"shortcode": "Dg60NcmHQJn", "is_video": False}
        empty_html = _build_embed_html([["PolarisEmbed", "render", [], [{"contextJSON": json.dumps({"gql_data": None})}]]])
        valid_html = _build_embed_html([["PolarisEmbed", "render", [], [{"contextJSON": json.dumps({"gql_data": {"shortcode_media": media}})}]]])

        responses = [
            SimpleNamespace(status_code=200, text=empty_html, url="https://www.instagram.com/p/Dg60NcmHQJn/embed/captioned"),
            SimpleNamespace(status_code=200, text=valid_html, url="https://www.instagram.com/p/Dg60NcmHQJn/embed/captioned"),
        ]

        with patch("instagram_crawler.curl_requests.get", side_effect=responses) as mock_get, \
             patch("instagram_crawler.time.sleep") as mock_sleep:
            result = instagram_crawler.scrape_post_by_embed("Dg60NcmHQJn", max_retries=2, retry_delay=0.5)

        self.assertEqual(result, media)
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_get.call_args.kwargs["impersonate"], "chrome")
        self.assertEqual(mock_get.call_args.kwargs["headers"], instagram_crawler.EMBED_HEADERS)
        mock_sleep.assert_called_once_with(0.5)

    def test_scrape_post_by_embed_returns_none_after_exhausted_retries(self):
        responses = [
            SimpleNamespace(status_code=429, text="rate limited", url="https://www.instagram.com/p/ABC/embed/captioned"),
            RuntimeError("connection reset"),
        ]

        with patch("instagram_crawler.curl_requests.get", side_effect=responses) as mock_get, \
             patch("instagram_crawler.time.sleep") as mock_sleep:
            result = instagram_crawler.scrape_post_by_embed("ABC", max_retries=2, retry_delay=0.5)

        self.assertIsNone(result)
        self.assertEqual(mock_get.call_count, 2)
        mock_sleep.assert_called_once_with(0.5)


if __name__ == "__main__":
    unittest.main()
