"""
PreviewService 自動化測試
執行方式: python -m unittest discover -s tests -v
"""
import io
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from PIL import Image
from sns_core import PostAuthor, SocialPost

from services.preview_service import (
    COMPONENTS_V2_TEXT_LIMIT,
    PRIMARY_CARD_COLOR,
    SECONDARY_CARD_COLOR,
    PreviewService,
)


class _DummyFollowup:
    def __init__(self):
        self.calls: list[dict] = []

    async def send(self, *args, **kwargs):
        if args and "content" not in kwargs:
            kwargs["content"] = args[0]
        self.calls.append(kwargs)


class _DummyCtx:
    def __init__(self, tier: int | None = 2):
        self.followup = _DummyFollowup()
        if tier is None:
            self.guild = None
        else:
            limit = discord.Guild._PREMIUM_GUILD_LIMITS[tier].filesize
            self.guild = SimpleNamespace(filesize_limit=limit)

    async def defer(self):
        pass


class _DummyBot:
    def __init__(self, existing_emojis=None):
        self.application_id = 1234567890
        self._existing_emojis = list(existing_emojis or [])
        self.created_emojis: list[tuple[str, bytes]] = []
        self.fetch_count = 0

    async def fetch_emojis(self):
        self.fetch_count += 1
        return list(self._existing_emojis)

    async def create_emoji(self, *, name: str, image: bytes):
        self.created_emojis.append((name, image))
        emoji = SimpleNamespace(name=name, id=999000 + len(self.created_emojis))
        emoji.__class__ = type(
            "FakeEmoji",
            (),
            {"__str__": lambda self: f"<:{self.name}:{self.id}>"},
        )
        self._existing_emojis.append(emoji)
        return emoji


def _make_fake_emoji(name: str, emoji_id: int):
    cls = type(
        "FakeEmoji",
        (),
        {"__str__": lambda self: f"<:{self.name}:{self.id}>"},
    )
    obj = cls()
    obj.name = name
    obj.id = emoji_id
    return obj


class TestPreviewService(unittest.IsolatedAsyncioTestCase):
    def test_resolve_post_source_all_platforms(self):
        svc = PreviewService(bot=None)
        cases = [
            ("https://x.com/user/status/1", "X", "sns_x"),
            ("https://twitter.com/user/status/1", "X", "sns_x"),
            ("https://www.instagram.com/p/abc/", "Instagram", "sns_instagram"),
            ("https://weverse.io/stayc/artist/4-244738883", "Weverse", "sns_weverse"),
            ("https://www.threads.com/@u/post/1", "Threads", "sns_threads"),
            ("https://berriz.in/en/g/board/1/post/2/", "Berriz", "sns_berriz"),
            ("https://link.berriz.in/abc", "Berriz", "sns_berriz"),
            ("https://artist.mnetplus.world/main/stg/izna/story/feed/1", "Plus Chat", "sns_pluschat"),
            ("https://h1key.bstage.in/story/feed/1", "b.stage", "sns_bstage"),
            ("https://newartist.bstage.in/story/feed/1", "b.stage", "sns_bstage"),
        ]
        for link, exp_name, exp_emoji in cases:
            post = SocialPost(post_link=link, author=PostAuthor(name="Test", url=""), text="hi")
            name, icon, emoji_name, _color = svc._resolve_post_source(post)
            self.assertEqual(name, exp_name, msg=link)
            self.assertEqual(emoji_name, exp_emoji, msg=link)
            self.assertTrue(icon, msg=link)

    def test_dynamic_upload_limit_by_guild_tier(self):
        svc = PreviewService(bot=None)
        expected = [
            (None, 9.5),
            (0, 9.5),
            (1, 9.5),
            (2, 49.5),
            (3, 99.5),
        ]
        for tier, expected_mb in expected:
            ctx = _DummyCtx(tier=tier)
            got_mb = svc._get_upload_limit_bytes(ctx) / (1024 * 1024)
            self.assertAlmostEqual(got_mb, expected_mb, places=2, msg=f"tier={tier}")

        # 優先讀取 Discord interaction.attachment_size_limit（即使 guild 為 partial/0 也能拿到正確 50MB 上限）
        ctx_interaction = _DummyCtx(tier=0)
        ctx_interaction.interaction = SimpleNamespace(attachment_size_limit=50 * 1024 * 1024)
        self.assertAlmostEqual(svc._get_upload_limit_bytes(ctx_interaction) / (1024 * 1024), 49.5, places=2)

    def test_convert_webp_to_png_bytes(self):
        svc = PreviewService(bot=None)
        img = Image.new("RGBA", (16, 16), (10, 212, 186, 255))
        buf = io.BytesIO()
        img.save(buf, format="WEBP")
        png_bytes = svc._convert_image_to_png_bytes(buf.getvalue())
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    async def test_source_footer_emoji_lookup_and_cache(self):
        bot = _DummyBot(existing_emojis=[_make_fake_emoji("sns_threads", 11111)])
        svc = PreviewService(bot=bot)

        first = await svc._get_source_footer_emoji("sns_threads", "https://example.com/icon.png")
        second = await svc._get_source_footer_emoji("sns_threads", "https://example.com/icon.png")
        self.assertEqual(first, "<:sns_threads:11111>")
        self.assertEqual(second, "<:sns_threads:11111>")
        self.assertEqual(bot.fetch_count, 1)
        self.assertEqual(len(bot.created_emojis), 0)

    async def test_components_v2_cards_across_platforms(self):
        svc = PreviewService(bot=None)
        cases = [
            ("https://x.com/foo/status/1", "Foo (@foo)", None, "**[Foo (@foo)](https://x.com/foo/status/1)**"),
            ("https://www.instagram.com/p/abc/", "ig_user", None, "**[@ig_user](https://www.instagram.com/p/abc/)**"),
            ("https://www.instagram.com/p/Dg60NcmHQJn/", "Yooa_♡ (@yoo__sha)", None, "**[Yooa_♡ (@yoo__sha)](https://www.instagram.com/p/Dg60NcmHQJn/)**"),
            ("https://weverse.io/stayc/artist/1", "Sieun", "Hello", "**[Sieun](https://weverse.io/stayc/artist/1)**"),
            ("https://www.threads.com/@eva/post/1", "eva", None, "**[@eva](https://www.threads.com/@eva/post/1)**"),
        ]
        for link, author_name, title, expected_header in cases:
            post = SocialPost(
                post_link=link,
                author=PostAuthor(name=author_name, url="https://example.com/avatar.jpg"),
                title=title,
                text="測試內文",
                images=[],
                videos=[],
                links=[],
                created_at=datetime(2026, 12, 13, 12, 0, 0),
            )
            ctx = _DummyCtx()
            await svc._send_preview(ctx, post, spoiler=False)
            self.assertEqual(len(ctx.followup.calls), 1)
            view = ctx.followup.calls[0]["view"]
            self.assertTrue(view.is_components_v2())
            comps = view.to_components()
            self.assertEqual(len(comps), 1)
            self.assertEqual(comps[0]["type"], 17)
            first_text = comps[0]["components"][0]["components"][0]["content"]
            self.assertIn(expected_header, first_text)
            if title:
                self.assertIn(f"### {title}", first_text)
            footer_text = comps[0]["components"][-1]["content"]
            self.assertIn(":s>", footer_text)

    async def test_threads_reply_and_quote_merged_into_single_message(self):
        svc = PreviewService(bot=None)
        parent = SocialPost(
            post_link="https://www.threads.com/@orig/post/1",
            author=PostAuthor(name="orig", url=""),
            text="原貼文內容",
            images=[],
            videos=[],
            links=[],
        )
        main = SocialPost(
            post_link="https://www.threads.com/@replyer/post/2",
            author=PostAuthor(name="replyer", url=""),
            text="回覆內容",
            images=[],
            videos=[],
            links=[],
        )
        main.parent_posts = [parent]
        quoted = SocialPost(
            post_link="https://www.threads.com/@quoted/post/3",
            author=PostAuthor(name="quoted", url=""),
            text="被引用內容",
            images=[],
            videos=[],
            links=[],
        )

        ctx = _DummyCtx()
        await svc._send_preview(ctx, main, spoiler=False, quoted_post=quoted)
        self.assertEqual(len(ctx.followup.calls), 1)
        comps = ctx.followup.calls[0]["view"].to_components()
        self.assertEqual(len(comps), 3)
        self.assertEqual(comps[0]["accent_color"], SECONDARY_CARD_COLOR.value)
        self.assertEqual(comps[1]["accent_color"], PRIMARY_CARD_COLOR.value)
        self.assertEqual(comps[2]["accent_color"], SECONDARY_CARD_COLOR.value)

        main_text = comps[1]["components"][0]["content"]
        self.assertIn("↩️ 回覆 @orig", main_text)
        self.assertIn("🔁 引用 @quoted", main_text)
        # 原始卡片不應有冗餘的「原貼文」字樣
        parent_footer = comps[0]["components"][-1]["content"]
        self.assertNotIn("原貼文", parent_footer)

    async def test_threads_text_attachment_splits_full_text_and_spoiler(self):
        svc = PreviewService(bot=None)
        long_para = ("這是一段很長的測試文章，包含 ||雙直線|| 符號來驗證防雷跳脫。" * 8) + "\n\n"
        long_text = (long_para * 25).strip()
        self.assertGreater(len(long_text), 5000)

        post = SocialPost(
            post_link="https://www.threads.com/@writer/post/1",
            author=PostAuthor(name="writer", url=""),
            text="短引文",
            images=[],
            videos=[],
            links=[],
        )
        post.text_attachment = {"title": "長文標題", "text": long_text}

        # Always displays full text attachment, split across multiple messages within 4000 chars, with || escaped
        ctx_all = _DummyCtx()
        await svc._send_preview(ctx_all, post, spoiler=True)
        self.assertGreaterEqual(len(ctx_all.followup.calls), 2)
        found_escaped = False
        for call in ctx_all.followup.calls:
            msg_comps = call["view"].to_components()
            msg_chars = 0
            for c in msg_comps:
                for inner in c["components"]:
                    if inner.get("type") == 10:
                        txt = inner["content"]
                        msg_chars += len(txt)
                        if "|\u200b|" in txt:
                            found_escaped = True
            self.assertLessEqual(msg_chars, 4000)
        self.assertTrue(found_escaped)

    async def test_mixed_media_gallery_and_spoiler_and_overflow_video(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://www.threads.com/@media/post/1",
            author=PostAuthor(name="media", url=""),
            text="圖影混排測試",
            images=["https://scontent.cdninstagram.com/1.jpg", "https://scontent.cdninstagram.com/2.jpg"],
            videos=["https://scontent.cdninstagram.com/small.mp4", "https://scontent.cdninstagram.com/huge.mp4"],
            links=[],
        )

        async def fake_download(url, filename, max_bytes):
            if "huge.mp4" in url:
                return None, 0
            data = b"0" * 1024
            return discord.File(io.BytesIO(data), filename=filename), len(data)

        ctx = _DummyCtx(tier=0)
        with patch.object(svc, "_download_media_for_gallery", side_effect=fake_download):
            await svc._send_preview(ctx, post, spoiler=True)

        # Call 0: Components V2 card with 2 images + 1 small video in MediaGallery (all spoiler=True)
        # Call 1: Overflow huge video fallback link wrapped in ||...||
        self.assertEqual(len(ctx.followup.calls), 2)
        card_call = ctx.followup.calls[0]
        self.assertEqual(len(card_call["files"]), 3)
        comps = card_call["view"].to_components()
        galleries = [c for c in comps[0]["components"] if c.get("type") == 12]
        self.assertEqual(len(galleries), 1)
        self.assertEqual(len(galleries[0]["items"]), 3)
        self.assertTrue(all(item["spoiler"] is True for item in galleries[0]["items"]))

        fallback_call = ctx.followup.calls[1]
        self.assertTrue(fallback_call["content"].startswith("||"))
        self.assertTrue(fallback_call["content"].endswith("||"))
        self.assertIn("https://scontent.cdninstagram.com/huge.mp4", fallback_call["content"])

    async def test_splits_more_than_10_media_items_automatically(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://www.instagram.com/p/many/",
            author=PostAuthor(name="gallery", url=""),
            text="12 張圖測試",
            images=[f"https://scontent.cdninstagram.com/{i}.jpg" for i in range(12)],
            videos=[],
            links=[],
        )

        async def fake_download(url, filename, max_bytes):
            data = b"1" * 512
            return discord.File(io.BytesIO(data), filename=filename), len(data)

        ctx = _DummyCtx(tier=2)
        with patch.object(svc, "_download_media_for_gallery", side_effect=fake_download):
            await svc._send_preview(ctx, post, spoiler=False)

        # First message has 10 files, second message has remaining 2 files
        self.assertEqual(len(ctx.followup.calls), 2)
        self.assertEqual(len(ctx.followup.calls[0]["files"]), 10)
        self.assertEqual(len(ctx.followup.calls[1]["files"]), 2)

    async def test_instagram_unresolved_share_link_falls_back_to_alt_url(self):
        svc = PreviewService(bot=None)
        share_url = "https://www.instagram.com/share/OrIrikY4z"
        ctx = _DummyCtx()
        with patch.object(svc, "_resolve_instagram_share_url", AsyncMock(return_value=share_url)):
            await svc._preview_instagram(ctx, share_url, spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertEqual(ctx.followup.calls[0]["content"], "https://www.oginstagram.com/share/OrIrikY4z")

    async def test_instagram_reel_without_video_falls_back_to_oginstagram(self):
        svc = PreviewService(bot=None)
        reel_url = "https://www.instagram.com/reel/Dg33Qp0OLFn/"
        thumb_only_post = SocialPost(
            post_link=reel_url,
            author=PostAuthor(name="h1key_official", url=""),
            text="reel text",
            images=["https://cdn.example/thumb.jpg"],
            videos=[],
        )
        ctx = _DummyCtx()
        with patch("instagram_crawler.fetch_data_from_graphql", return_value=thumb_only_post):
            await svc._preview_instagram(ctx, reel_url, spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertEqual(ctx.followup.calls[0]["content"], "https://www.oginstagram.com/reel/Dg33Qp0OLFn/")

    async def test_public_cdn_images_use_direct_urls_without_reupload(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://weverse.io/stayc/artist/4-244738883",
            author=PostAuthor(name="나는수민", url=""),
            text="Weverse 測試",
            images=[
                "https://phinf.wevpstatic.net/img1.jpg",
                "https://phinf.wevpstatic.net/img2.jpg",
            ],
            videos=[],
        )
        ctx = _DummyCtx(tier=0)
        with patch.object(svc, "_download_media_for_gallery", AsyncMock(side_effect=AssertionError("should not download"))) as mock_dl:
            await svc._send_preview(ctx, post, spoiler=True)
            mock_dl.assert_not_called()

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertNotIn("files", ctx.followup.calls[0])
        comps = ctx.followup.calls[0]["view"].to_components()
        galleries = [c for c in comps[0]["components"] if c.get("type") == 12]
        self.assertEqual(len(galleries[0]["items"]), 2)
        self.assertEqual(galleries[0]["items"][0]["media"]["url"], "https://phinf.wevpstatic.net/img1.jpg")
        self.assertTrue(galleries[0]["items"][0]["spoiler"])

    async def test_mixed_media_preserves_original_post_order(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://www.instagram.com/p/MIX123/",
            author=PostAuthor(name="Yooa_♡ (@yoo__sha)", url=""),
            text="圖影交錯順序測試",
            images=[
                "https://scontent.cdninstagram.com/1.jpg",
                "https://scontent.cdninstagram.com/3.jpg",
            ],
            videos=[
                "https://scontent.cdninstagram.com/2.mp4",
            ],
        )
        post.media_items = [
            ("https://scontent.cdninstagram.com/1.jpg", False),
            ("https://scontent.cdninstagram.com/2.mp4", True),
            ("https://scontent.cdninstagram.com/3.jpg", False),
        ]

        async def fake_download(url, filename, max_bytes):
            return discord.File(io.BytesIO(b"x" * 100), filename=filename), 100

        ctx = _DummyCtx(tier=0)
        with patch.object(svc, "_download_media_for_gallery", side_effect=fake_download):
            await svc._send_preview(ctx, post, spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 1)
        comps = ctx.followup.calls[0]["view"].to_components()
        galleries = [c for c in comps[0]["components"] if c.get("type") == 12]
        urls = [item["media"]["url"] for item in galleries[0]["items"]]
        self.assertEqual(
            urls,
            [
                "attachment://main_img_0.jpg",
                "attachment://main_vid_1.mp4",
                "attachment://main_img_2.jpg",
            ],
        )

    async def test_resolve_instagram_share_url_retries_and_preserves_original_on_login_block(self):
        svc = PreviewService(bot=None)
        share_url = "https://www.instagram.com/share/_phakDmFm"
        post_url = "https://www.instagram.com/p/Dg7-oAYEjwq/"

        class _FakeSession:
            def __init__(self, responses):
                self._responses = responses

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def get(self, url, **kwargs):
                return self._responses.pop(0)

        # Case 1: attempt 1 hits login page, attempt 2 resolves to post URL
        sessions_retry = [
            _FakeSession([SimpleNamespace(status_code=302, headers={"location": "/accounts/login/"}, text="")]),
            _FakeSession([SimpleNamespace(status_code=302, headers={"location": post_url}, text="")]),
        ]
        used_profiles = []

        def fake_session_factory(impersonate=None):
            used_profiles.append(impersonate)
            return sessions_retry.pop(0)

        with patch("curl_cffi.requests.Session", side_effect=fake_session_factory):
            resolved = await svc._resolve_instagram_share_url(share_url, max_retries=2, retry_delay=0)

        self.assertEqual(resolved, post_url)
        self.assertEqual(used_profiles, ["chrome", "safari"])

        # Case 2: all attempts hit login page -> returns original share_url (not /accounts/login/)
        sessions_fail = [
            _FakeSession([SimpleNamespace(status_code=302, headers={"location": "/accounts/login/"}, text="")]),
            _FakeSession([SimpleNamespace(status_code=302, headers={"location": "/accounts/login/"}, text="")]),
        ]
        with patch("curl_cffi.requests.Session", side_effect=lambda impersonate=None: sessions_fail.pop(0)):
            fallback = await svc._resolve_instagram_share_url(share_url, max_retries=2, retry_delay=0)

        self.assertEqual(fallback, share_url)

    async def test_post_is_spoiler_media_applies_spoiler_even_when_command_flag_is_false(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://www.threads.com/@m11ktea_39/post/DhAP1W9kye_",
            author=PostAuthor(name="m11ktea_39", url=""),
            text="總覺得丁夏妍這次的pass+卡有點眼熟…",
            images=["https://scontent.cdninstagram.com/1.jpg"],
            videos=["https://scontent.cdninstagram.com/huge.mp4"],
        )
        post.is_spoiler_media = True

        async def fake_download(url, filename, max_bytes):
            if "huge.mp4" in url:
                return None, 0
            return discord.File(io.BytesIO(b"x" * 100), filename=filename), 100

        ctx = _DummyCtx(tier=0)
        with patch.object(svc, "_download_media_for_gallery", side_effect=fake_download):
            await svc._send_preview(ctx, post, spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 2)
        comps = ctx.followup.calls[0]["view"].to_components()
        galleries = [c for c in comps[0]["components"] if c.get("type") == 12]
        self.assertTrue(galleries[0]["items"][0]["spoiler"])
        self.assertTrue(ctx.followup.calls[1]["content"].startswith("||"))
        self.assertTrue(ctx.followup.calls[1]["content"].endswith("||"))

    def test_to_fixvx_url_variants(self):
        self.assertEqual(
            PreviewService._to_fixvx_url("https://x.com/user/status/123?s=20&t=abc"),
            "https://fixvx.com/user/status/123",
        )
        self.assertEqual(
            PreviewService._to_fixvx_url("https://twitter.com/user/status/456"),
            "https://fixvx.com/user/status/456",
        )
        self.assertEqual(
            PreviewService._to_fixvx_url("https://mobile.twitter.com/user/status/789?s=46"),
            "https://fixvx.com/user/status/789",
        )

    def test_can_direct_embed_video(self):
        self.assertTrue(
            PreviewService._can_direct_embed_video(
                "https://video.twimg.com/ext_tw_video/123/pu/vid/avc1/1280x720/clip.mp4?tag=12"
            )
        )
        self.assertTrue(
            PreviewService._can_direct_embed_video(
                "https://video.twimg.com/tweet_video/abc.mp4"
            )
        )
        self.assertFalse(
            PreviewService._can_direct_embed_video(
                "https://video.twimg.com/ext_tw_video/123/pu/pl/playlist.m3u8"
            )
        )
        self.assertFalse(
            PreviewService._can_direct_embed_video(
                "https://scontent.cdninstagram.com/v/t50/clip.mp4"
            )
        )

    async def test_twitter_videos_use_direct_urls_in_media_gallery_without_reupload(self):
        svc = PreviewService(bot=None)
        tweet_url = "https://x.com/user/status/123456?s=20"
        vid1 = "https://video.twimg.com/ext_tw_video/1/pu/vid/avc1/1280x720/a.mp4?tag=12"
        vid2 = "https://video.twimg.com/ext_tw_video/2/pu/vid/avc1/1280x720/b.mp4?tag=12"
        img1 = "https://pbs.twimg.com/media/photo1.jpg"
        post = SocialPost(
            post_link="https://x.com/user/status/123456",
            author=PostAuthor(name="User (@user)", url=""),
            text="兩個大影片加圖片",
            images=[img1],
            videos=[vid1, vid2],
        )
        post.media_items = [
            (vid1, True),
            (img1, False),
            (vid2, True),
        ]
        ctx = _DummyCtx(tier=0)

        with (
            patch("twitter_crawler.fetch_data", return_value=post),
            patch.object(
                svc,
                "_download_media_for_gallery",
                AsyncMock(side_effect=AssertionError("should not download twimg direct media")),
            ) as mock_dl,
        ):
            await svc._preview_twitter(ctx, tweet_url, "x.com", spoiler=True)
            mock_dl.assert_not_called()

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertNotIn("files", ctx.followup.calls[0])
        view = ctx.followup.calls[0]["view"]
        self.assertTrue(view.is_components_v2())
        comps = view.to_components()
        galleries = [c for c in comps[0]["components"] if c.get("type") == 12]
        self.assertEqual(len(galleries), 1)
        urls = [item["media"]["url"] for item in galleries[0]["items"]]
        self.assertEqual(urls, [vid1, img1, vid2])
        self.assertTrue(all(item["spoiler"] is True for item in galleries[0]["items"]))

    async def test_twitter_non_direct_video_overflow_falls_back_to_fixvx(self):
        svc = PreviewService(bot=None)
        tweet_url = "https://x.com/user/status/999888"
        post = SocialPost(
            post_link=tweet_url,
            author=PostAuthor(name="User (@user)", url=""),
            text="非直連影片超限測試",
            images=[],
            videos=["https://cdn.example.com/huge_video.mp4"],
        )
        ctx = _DummyCtx(tier=0)

        with (
            patch("twitter_crawler.fetch_data", return_value=post),
            patch.object(svc, "_download_media_for_gallery", AsyncMock(return_value=(None, 0))),
        ):
            await svc._preview_twitter(ctx, tweet_url, "x.com", spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertNotIn("view", ctx.followup.calls[0])
        self.assertEqual(ctx.followup.calls[0]["content"], "https://fixvx.com/user/status/999888")

    async def test_overflow_cards_include_source_logo_and_timestamp_footer(self):
        bot = _DummyBot(existing_emojis=[_make_fake_emoji("sns_x", 22222)])
        svc = PreviewService(bot=bot)
        post = SocialPost(
            post_link="https://x.com/user/status/555666",
            author=PostAuthor(name="User (@user)", url=""),
            text="12 張圖片測試",
            images=[f"https://pbs.twimg.com/media/{i}.jpg" for i in range(12)],
            videos=[],
            created_at=datetime(2026, 12, 17, 15, 0, 0),
        )
        ctx = _DummyCtx(tier=0)
        await svc._send_preview(ctx, post, spoiler=False)

        # 兩張卡片合併在同一則訊息內（皆為外部連結，無檔案上限問題）
        self.assertEqual(len(ctx.followup.calls), 1)
        comps = ctx.followup.calls[0]["view"].to_components()
        self.assertEqual(len(comps), 2)
        for card in comps:
            footer_text = card["components"][-1]["content"]
            self.assertEqual(footer_text, f"-# <:sns_x:22222> • <t:{int(post.created_at.timestamp())}:s>")
            self.assertNotIn(" X", footer_text)

        # 無 Logo emoji 時應退回顯示平台名稱
        svc_no_bot = PreviewService(bot=None)
        ctx_no_bot = _DummyCtx(tier=0)
        await svc_no_bot._send_preview(ctx_no_bot, post, spoiler=False)
        for card in ctx_no_bot.followup.calls[0]["view"].to_components():
            footer_text = card["components"][-1]["content"]
            self.assertEqual(footer_text, f"-# X • <t:{int(post.created_at.timestamp())}:s>")

    async def test_continuation_messages_use_channel_send_instead_of_followup_reply(self):
        svc = PreviewService(bot=None)
        post = SocialPost(
            post_link="https://www.instagram.com/p/many/",
            author=PostAuthor(name="gallery", url=""),
            text="12 張圖測試",
            images=[f"https://scontent.cdninstagram.com/{i}.jpg" for i in range(12)],
            videos=[],
            links=[],
        )

        async def fake_download(url, filename, max_bytes):
            data = b"1" * 512
            return discord.File(io.BytesIO(data), filename=filename), len(data)

        ctx = _DummyCtx(tier=2)
        ctx.channel = _DummyFollowup()
        with patch.object(svc, "_download_media_for_gallery", side_effect=fake_download):
            await svc._send_preview(ctx, post, spoiler=False)

        self.assertEqual(len(ctx.followup.calls), 1)
        self.assertEqual(len(ctx.followup.calls[0]["files"]), 10)
        self.assertEqual(len(ctx.channel.calls), 1)
        self.assertEqual(len(ctx.channel.calls[0]["files"]), 2)
        self.assertEqual(ctx.channel.calls[0]["allowed_mentions"].to_dict(), {"parse": []})


if __name__ == "__main__":
    unittest.main()
