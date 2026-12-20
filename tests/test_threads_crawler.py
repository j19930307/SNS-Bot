"""
Threads 爬蟲解析單元測試
執行方式: python -m unittest discover -s tests -v
"""
import json
import unittest

import threads_crawler


class TestThreadsCrawler(unittest.TestCase):
    def test_extract_snippet_attachment(self):
        snippet = {
            "__typename": "XDTTextAppSnippetAttachmentInfo",
            "title": "標題",
            "text_fragments": {
                "fragments": [
                    {"plaintext": "第一段\n\n"},
                    {"plaintext": "第二段"},
                ]
            },
            "link_preview_attachment": {
                "url": "https://l.threads.com/?u=https%3A%2F%2Fexample.com%2Farticle"
            },
        }
        att, link = threads_crawler._extract_snippet_attachment(snippet)
        self.assertEqual(att, {"title": "標題", "text": "第一段\n\n第二段"})
        self.assertEqual(link, "https://example.com/article")

    def test_extract_snippet_attachment_empty(self):
        att, link = threads_crawler._extract_snippet_attachment(None)
        self.assertIsNone(att)
        self.assertIsNone(link)

    def test_parse_thread_with_text_attachment(self):
        raw = {
            "pk": "1001",
            "id": "1001_2",
            "code": "ABC123",
            "taken_at": 1797000000,
            "media_type": 19,
            "caption": {"text": "反省"},
            "user": {"username": "tester", "profile_pic_url": "https://example.com/p.jpg", "pk": "2", "id": "2"},
            "text_post_app_info": {
                "snippet_attachment_info": {
                    "title": None,
                    "text_fragments": {"fragments": [{"plaintext": "很長的附加文字"}]},
                    "link_preview_attachment": None,
                },
                "share_info": {},
            },
        }
        parsed = threads_crawler.parse_thread(raw)
        self.assertEqual(parsed["text"], "反省")
        self.assertEqual(parsed["text_attachment"], {"title": None, "text": "很長的附加文字"})
        self.assertEqual(parsed["url"], "https://www.threads.com/@tester/post/ABC123")

        social_post = threads_crawler.convert_to_social_post(parsed)
        self.assertEqual(social_post.text_attachment, {"title": None, "text": "很長的附加文字"})

    def test_extract_parent_posts_from_html(self):
        payload = {
            "ScheduledServerJS": True,
            "media": {
                "pk": "2002",
                "text_post_app_info": {
                    "containing_thread": {
                        "posts": {
                            "edges": [
                                {
                                    "node": {
                                        "pk": "1001",
                                        "code": "PARENT1",
                                        "taken_at": 1797000000,
                                        "media_type": 19,
                                        "caption": {"text": "原貼文"},
                                        "user": {"username": "orig", "profile_pic_url": "https://example.com/a.jpg"},
                                        "text_post_app_info": {},
                                    }
                                },
                                {
                                    "node": {
                                        "pk": "2002",
                                        "code": "CHILD2",
                                        "taken_at": 1797000060,
                                        "media_type": 19,
                                        "caption": {"text": "自己不應被重複加入"},
                                        "user": {"username": "replyer", "profile_pic_url": "https://example.com/b.jpg"},
                                        "text_post_app_info": {},
                                    }
                                },
                            ]
                        }
                    }
                },
            },
        }
        html = f'<html><body><script type="application/json">{json.dumps(payload)}</script></body></html>'
        parents = threads_crawler._extract_parent_posts_from_html(html, target_pk="2002", target_code="CHILD2")
        self.assertEqual(len(parents), 1)
        self.assertEqual(parents[0]["username"], "orig")
        self.assertEqual(parents[0]["code"], "PARENT1")
        self.assertEqual(parents[0]["text"], "原貼文")

    def test_to_fzthreads_url(self):
        url = "https://www.threads.com/@user.name/post/AbC_123?xmt=foo"
        self.assertEqual(
            threads_crawler.to_fzthreads_url(url),
            "https://www.fzthreads.com/@user.name/post/AbC_123",
        )

    def test_carousel_preserves_original_mixed_media_order(self):
        raw = {
            "pk": "3003",
            "id": "3003_1",
            "code": "MIXCAROUSEL",
            "taken_at": 1797000000,
            "media_type": 8,
            "caption": {"text": "mixed carousel"},
            "user": {"username": "tester", "profile_pic_url": "https://example.com/p.jpg", "pk": "1", "id": "1"},
            "carousel_media": [
                {"video_versions": [{"url": "https://example.com/1.mp4"}]},
                {"image_versions2": {"candidates": [{"url": "https://example.com/2.jpg"}]}},
                {"video_versions": [{"url": "https://example.com/3.mp4"}]},
            ],
            "text_post_app_info": {},
        }
        parsed = threads_crawler.parse_thread(raw)
        social_post = threads_crawler.convert_to_social_post(parsed)
        self.assertEqual(
            social_post.media_items,
            [
                ("https://example.com/1.mp4", True),
                ("https://example.com/2.jpg", False),
                ("https://example.com/3.mp4", True),
            ],
        )

    def test_parse_thread_extracts_spoiler_media_and_text_spoilers(self):
        raw = {
            "pk": "4004",
            "id": "4004_1",
            "code": "DhAP1W9kye_",
            "taken_at": 1797000000,
            "media_type": 8,
            "caption": {"text": "前文 暴雷內容 後文"},
            "user": {"username": "m11ktea_39", "profile_pic_url": "https://example.com/p.jpg", "pk": "1", "id": "1"},
            "carousel_media": [
                {"image_versions2": {"candidates": [{"url": "https://example.com/1.jpg"}]}},
            ],
            "text_post_app_info": {
                "is_spoiler_media": True,
                "text_fragments": {
                    "fragments": [
                        {"fragment_type": "plaintext", "plaintext": "前文 ", "styling_info": None},
                        {
                            "fragment_type": "plaintext",
                            "plaintext": "暴雷內容",
                            "styling_info": {"styling_types": ["SPOILER"]},
                        },
                        {"fragment_type": "plaintext", "plaintext": " 後文", "styling_info": None},
                    ]
                },
            },
        }
        parsed = threads_crawler.parse_thread(raw)
        social_post = threads_crawler.convert_to_social_post(parsed)
        self.assertTrue(social_post.is_spoiler_media)
        self.assertEqual(social_post.text, "前文 ||暴雷內容|| 後文")

    def test_quoted_post_without_taken_at_falls_back_to_snowflake_pk(self):
        raw = {
            "pk": "4056031516723084026",
            "id": "4056031516723084026_79644316614",
            "code": "DhJ6yy4EXr6",
            "media_type": 19,
            "caption": {"text": "quoted text"},
            "user": {"username": "xii_re1", "profile_pic_url": "https://example.com/p.jpg", "pk": "1", "id": "1"},
            "text_post_app_info": {},
        }
        parsed = threads_crawler.parse_thread(raw)
        social_post = threads_crawler.convert_to_social_post(parsed)
        self.assertIsNotNone(social_post.created_at)
        self.assertEqual(int(social_post.created_at.timestamp()), 1797736657)

    def test_author_includes_full_name_when_present(self):
        raw = {
            "pk": "4056031516723084026",
            "id": "4056031516723084026_72819777711",
            "code": "DhKI9NXmI4G",
            "taken_at": 1797744082,
            "media_type": 19,
            "caption": {"text": "hello"},
            "user": {
                "username": "l27.sch",
                "full_name": "重感情的廢物",
                "profile_pic_url": "https://example.com/p.jpg",
                "pk": "1",
                "id": "1",
            },
            "text_post_app_info": {},
        }
        parsed = threads_crawler.parse_thread(raw)
        social_post = threads_crawler.convert_to_social_post(parsed)
        self.assertEqual(social_post.author.name, "重感情的廢物 (@l27.sch)")


if __name__ == "__main__":
    unittest.main()
