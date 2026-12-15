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
        self.assertEqual(
            [call.kwargs["impersonate"] for call in mock_get.call_args_list],
            ["chrome", "safari"],
        )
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

    def test_timestamp_from_media_id(self):
        ts = instagram_crawler._timestamp_from_media_id("4051780437249163879")
        self.assertIsNotNone(ts)
        self.assertEqual(int(ts), 1797229889)

        ts_compound = instagram_crawler._timestamp_from_media_id("4051780437249163879_29471359997")
        self.assertEqual(int(ts_compound), 1797229889)

        self.assertIsNone(instagram_crawler._timestamp_from_media_id(None))
        self.assertIsNone(instagram_crawler._timestamp_from_media_id("not-a-number"))

    def test_extract_full_name_from_og_title(self):
        html_caption = '<html><head><meta property="og:title" content="Yooa_&#x2661; on Instagram: &quot;a little red&quot;" /></head></html>'
        self.assertEqual(instagram_crawler._extract_full_name_from_og_title(html_caption), "Yooa_♡")

        html_no_caption = '<html><head><meta property="og:title" content="Yooa_♡ on Instagram" /></head></html>'
        self.assertEqual(instagram_crawler._extract_full_name_from_og_title(html_no_caption), "Yooa_♡")

        html_login = '<html><head><meta property="og:title" content="Instagram" /></head></html>'
        self.assertIsNone(instagram_crawler._extract_full_name_from_og_title(html_login))

    def test_fetch_data_from_graphql_falls_back_to_media_id_timestamp_and_x_style_author(self):
        embed_media = {
            "id": "4051780437249163879",
            "shortcode": "Dg60NcmHQJn",
            "is_video": False,
            "display_url": "https://example.com/1.jpg",
            "edge_media_to_caption": {"edges": [{"node": {"text": "a little red"}}]},
            "owner": {
                "username": "yoo__sha",
                "profile_pic_url": "https://example.com/avatar.jpg",
            },
        }

        with patch("instagram_crawler.scrape_post_by_graphql", return_value=None), \
             patch("instagram_crawler.scrape_post_by_embed", return_value=embed_media), \
             patch("instagram_crawler.scrape_full_name_from_page", return_value="Yooa_♡"):
            post = instagram_crawler.fetch_data_from_graphql("https://www.instagram.com/p/Dg60NcmHQJn/")

        self.assertIsNotNone(post)
        self.assertEqual(post.author.name, "Yooa_♡ (@yoo__sha)")
        self.assertIsNotNone(post.created_at)
        self.assertEqual(int(post.created_at.timestamp()), 1797229889)

    def test_sidecar_preserves_original_mixed_media_order(self):
        sidecar = {
            "id": "4051780437249163879",
            "shortcode": "MIX123",
            "is_video": False,
            "display_url": "https://example.com/cover.jpg",
            "edge_media_to_caption": {"edges": [{"node": {"text": "mixed"}}]},
            "owner": {
                "username": "yoo__sha",
                "full_name": "Yooa_♡",
                "profile_pic_url": "https://example.com/avatar.jpg",
            },
            "edge_sidecar_to_children": {
                "edges": [
                    {"node": {"is_video": False, "display_url": "https://example.com/1.jpg"}},
                    {"node": {"is_video": True, "video_url": "https://example.com/2.mp4", "display_url": "https://example.com/2_thumb.jpg"}},
                    {"node": {"is_video": False, "display_url": "https://example.com/3.jpg"}},
                ]
            },
        }

        with patch("instagram_crawler.scrape_post_by_graphql", return_value=sidecar):
            post = instagram_crawler.fetch_data_from_graphql("https://www.instagram.com/p/MIX123/")

        self.assertIsNotNone(post)
        self.assertEqual(
            post.media_items,
            [
                ("https://example.com/1.jpg", False),
                ("https://example.com/2.mp4", True),
                ("https://example.com/3.jpg", False),
            ],
        )


if __name__ == "__main__":
    unittest.main()
