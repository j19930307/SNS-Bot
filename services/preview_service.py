"""
預覽服務
負責處理各種社群媒體連結的預覽功能
"""
import asyncio
import io
import re
import sys
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import aiohttp
import discord
from PIL import Image
from pillow_heif import register_heif_opener
from sns_core.utils import get_domain_from_url, to_alternative_instagram_url

from utils.url_utils import shorten_url

from sns_core import build_embeds, build_text_embed


def _safe_print(msg: Any) -> None:
    """Safely print objects containing unicode characters without crashing on Windows cp950 console."""
    try:
        print(msg)
    except UnicodeEncodeError:
        text = str(msg)
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(text.encode(encoding, errors="replace").decode(encoding, errors="replace"))

# 註冊 HEIF/HEIC 支援
register_heif_opener()

EMBED_DESCRIPTION_LIMIT = 4096
EMBED_TOTAL_CHARS_LIMIT = 5800
COMPONENTS_V2_TEXT_LIMIT = 3900
DEFAULT_UPLOAD_LIMIT_BYTES = 10 * 1024 * 1024  # Discord 預設（無 Boost / DM）單次上傳上限 10MB
UPLOAD_LIMIT_MARGIN_BYTES = 512 * 1024  # 預留 512KB 給 multipart 與 JSON 封裝
TEXT_ATTACHMENT_COLOR = discord.Color.from_rgb(128, 132, 142)
THREADS_ACCENT_COLOR = discord.Color.from_rgb(24, 24, 24)
THREADS_ICON_URL = "https://i.postimg.cc/RZRCYYHk/free-threads-logo-icon-svg-download-png-8461527.png"


class PreviewService:
    """預覽服務類別"""

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        self._threads_footer_emoji: str | None = None

    async def generate_preview(self, ctx, url: str, show_all: bool = False, spoiler: bool = False):
        """產生連結預覽（支援多個網址）"""
        # 使用正則表達式提取所有 URL（支援連續無空格的情況）
        # 匹配 http:// 或 https:// 開頭，直到遇到下一個 http:// 或 https:// 或字串結尾
        url_pattern = r'https?://(?:(?!https?://).)+?(?=https?://|$)'
        urls = re.findall(url_pattern, url, re.DOTALL)
        # 移除每個網址尾部的空白字元
        urls = [u.strip() for u in urls if u.strip()]

        if not urls:
            await ctx.followup.send("請提供至少一個有效的連結", ephemeral=True)
            return

        await ctx.defer()

        # 處理每個網址
        for url_item in urls:
            try:
                await self._process_single_url(ctx, url_item, show_all, spoiler)
            except Exception as e:
                await ctx.followup.send(f"預覽生成失敗 ({url_item}): {str(e)}", ephemeral=True)

    async def _process_single_url(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """處理單一網址"""
        domain = get_domain_from_url(url)

        if not domain:
            await ctx.followup.send(f"無法識別的連結格式: {url}", ephemeral=True)
            return

        if domain in ['twitter.com', 'x.com']:
            await self._preview_twitter(ctx, url, domain, show_all, spoiler)
        elif domain == 'weverse.io':
            await self._preview_weverse(ctx, url, show_all, spoiler)
        elif domain == 'instagram.com':
            await self._preview_instagram(ctx, url, show_all, spoiler)
        elif domain == 'threads.com':
            await self._preview_threads(ctx, url, show_all, spoiler)
        elif domain == 'link.berriz.in':
            await self._preview_berriz(ctx, url, show_all, spoiler)
        elif "story/feed" in url:
            await self._preview_bstage(ctx, url, show_all, spoiler)
        else:
            await ctx.followup.send(f"不支援的網站: {url}", ephemeral=True)

    async def _preview_twitter(self, ctx, url: str, domain: str, show_all: bool, spoiler: bool = False):
        """預覽 Twitter/X 內容"""
        pattern = r'(https://' + re.escape(domain) + r'/[^?]+)'
        match = re.search(pattern, url)

        if match:
            tweet_url = match.group(1)
            print(f"提取的推文連結: {tweet_url}")

            import twitter_crawler
            social_post = twitter_crawler.fetch_data(tweet_url)
            # 如果只有影片，則改為 fixvx.com
            if len(social_post.images) == 0 and len(social_post.videos) == 1 and not show_all:
                fixvx_url = url.replace("x.com", "fixvx.com")
                await ctx.followup.send(f"||{fixvx_url}||" if spoiler else fixvx_url)
            else:
                await self._send_preview(ctx, social_post, show_all, spoiler)

    async def _preview_weverse(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """預覽 Weverse 內容"""
        match = re.search(r'(https://weverse.io/[^?]+)', url)

        if match:
            weverse_url = match.group(0)
            print(f"提取的 Weverse 連結: {weverse_url}")

            import weverse_crawler
            social_post = await weverse_crawler.fetch_data(weverse_url)
            await self._send_preview(ctx, social_post, show_all, spoiler)

    async def _resolve_instagram_share_url(self, url: str) -> str:
        """解析 Instagram /share/ 短連結，透過 HTTP 重新導向取得實際貼文連結"""
        current_url = url
        post_pattern = r'(?:https?://)?(?:www\.)?instagram\.com/(?:(?!share/)[^/]+/)?(?:p|reel|reels|stories)/[^/?#]+'
        timeout = aiohttp.ClientTimeout(total=10)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                for _ in range(5):
                    async with session.head(current_url, allow_redirects=False) as resp:
                        if resp.status == 405:
                            async with session.get(current_url, allow_redirects=False) as get_resp:
                                status = get_resp.status
                                location = get_resp.headers.get("Location")
                        else:
                            status = resp.status
                            location = resp.headers.get("Location")

                    if status in (301, 302, 303, 307, 308) and location:
                        current_url = urljoin(current_url, location)
                        if re.search(post_pattern, current_url):
                            return current_url
                        if "/accounts/login" in current_url:
                            next_paths = parse_qs(urlparse(current_url).query).get("next")
                            if next_paths:
                                candidate = urljoin("https://www.instagram.com/", next_paths[0])
                                if re.search(post_pattern, candidate):
                                    return candidate
                            break
                    else:
                        break
        except Exception as e:
            print(f"解析 Instagram share 連結失敗 ({url}): {e}")

        return current_url

    async def _preview_instagram(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """預覽 Instagram 內容"""
        # 支援 Instagram 分享短連結: instagram.com/share/{id} 或 instagram.com/share/{type}/{id}
        if re.search(r'(?:https?://)?(?:www\.)?instagram\.com/share/', url):
            resolved_url = await self._resolve_instagram_share_url(url)
            if resolved_url != url:
                print(f"解析 Instagram share 連結: {url} -> {resolved_url}")
                url = resolved_url

        # 通用的 Instagram URL 正則表達式
        # 支援: instagram.com/{username}/p/{id} 和 instagram.com/p/{id}
        pattern = r'(?:https?://)?(?:www\.)?instagram\.com/(?:(?!share/)([^/]+)/)?(?P<type>p|reel|reels|stories)/(?P<id>[^/?#]+)'

        match = re.search(pattern, url)

        if match:
            post_type = match.group('type')
            post_id = match.group('id')
            username = match.group(1)  # 可能為 None

            # 構建標準 URL（不包含用戶名，因為不是必需的）
            instagram_url = f"https://www.instagram.com/{post_type}/{post_id}/"

            print(f"提取的 Instagram 連結: {instagram_url}")
            if username:
                print(f"用戶名: {username}")

            import instagram_crawler
            social_post = instagram_crawler.fetch_data_from_graphql(instagram_url)

            if social_post:
                _safe_print(social_post)
                await self._send_preview(ctx, social_post, show_all, spoiler)
            else:
                alt_url = to_alternative_instagram_url(instagram_url)
                await ctx.followup.send(f"||{alt_url}||" if spoiler else alt_url)
        else:
            print(f"❌ 無法解析 Instagram URL: {url}")
            await ctx.followup.send("❌ 無效的 Instagram 連結")

    async def _preview_threads(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """預覽 Threads 內容（使用 Discord Components V2 支援影片直接嵌入卡片）"""
        import threads_crawler
        social_post, share_info = await threads_crawler.fetch_data_from_browser(url)

        if social_post:
            await self._send_threads_preview(ctx, social_post, show_all, spoiler, quoted_post=share_info)
        else:
            alt_url = threads_crawler.to_fzthreads_url(url)
            await ctx.followup.send(f"||{alt_url}||" if spoiler else alt_url)

    async def _preview_berriz(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """預覽 Berriz 內容"""
        import berriz_crawler
        social_post = berriz_crawler.fetch_data(url)

        if social_post:
            await self._send_preview(ctx, social_post, show_all, spoiler)
        else:
            await ctx.followup.send("抓取資料失敗", ephemeral=True)

    async def _preview_bstage(self, ctx, url: str, show_all: bool, spoiler: bool = False):
        """預覽 B.stage 內容"""
        import bstage_crawler
        social_post = bstage_crawler.fetch_data(url)

        if social_post:
            await self._send_preview(ctx, social_post, show_all, spoiler)
        else:
            await ctx.followup.send("資料解析失敗", ephemeral=True)

    def _convert_heic_to_jpg(self, data: bytes, filename: str) -> tuple[io.BytesIO, str]:
        """將 HEIC 圖片轉換為 JPG 格式"""
        try:
            # 嘗試打開圖片
            image = Image.open(io.BytesIO(data))

            # 轉換為 RGB（JPG 不支援透明度）
            if image.mode in ('RGBA', 'LA', 'P'):
                rgb_image = Image.new('RGB', image.size, (255, 255, 255))
                rgb_image.paste(image, mask=image.split()[-1] if image.mode == 'RGBA' else None)
                image = rgb_image
            elif image.mode != 'RGB':
                image = image.convert('RGB')

            # 將圖片保存為 JPG
            output = io.BytesIO()
            image.save(output, format='JPEG', quality=100)
            output.seek(0)

            # 修改檔名
            new_filename = filename.rsplit('.', 1)[0] + '.jpg'

            return output, new_filename
        except Exception as e:
            print(f"轉換 HEIC 失敗: {e}")
            return io.BytesIO(data), filename

    async def _download_images_for_embed(
        self,
        image_urls: list[str],
        prefix: str = "preview",
    ) -> list[discord.File]:
        """下載前 4 張圖片並轉換為 discord.File 列表（供 Embed 的 attachment:// 使用）"""
        if not image_urls:
            return []

        async def _fetch(session: aiohttp.ClientSession, idx: int, url: str) -> tuple[int, discord.File | None]:
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        clean_name = url.split("/")[-1].split("?")[0].lower()
                        ext = "jpg"
                        for known_ext in ["png", "gif", "webp", "jpeg", "jpg"]:
                            if clean_name.endswith(f".{known_ext}"):
                                ext = "jpg" if known_ext == "jpeg" else known_ext
                                break

                        filename = f"{prefix}_{idx}.{ext}"
                        if clean_name.endswith(('.heic', '.heif')):
                            file_data, filename = self._convert_heic_to_jpg(data, f"{prefix}_{idx}.heic")
                            return idx, discord.File(file_data, filename=filename)
                        else:
                            return idx, discord.File(io.BytesIO(data), filename=filename)
            except Exception as e:
                print(f"下載預覽圖片失敗 ({url}): {e}")
            return idx, None

        async with aiohttp.ClientSession() as session:
            tasks = [_fetch(session, idx, url) for idx, url in enumerate(image_urls[:4])]
            results = await asyncio.gather(*tasks)

        results.sort(key=lambda x: x[0])
        return [file for _, file in results if file is not None]

    async def _get_threads_footer_emoji(self) -> str:
        """取得當前 Bot 的 Threads Application Emoji；若尚未建立則自動上傳並快取"""
        if self._threads_footer_emoji is not None:
            return self._threads_footer_emoji

        if not self.bot:
            return ""

        try:
            if not self.bot.application_id:
                app_info = await self.bot.application_info()
                self.bot._connection.application_id = app_info.id

            emojis = await self.bot.fetch_emojis()
            for emoji in emojis:
                if emoji.name == "threads":
                    self._threads_footer_emoji = str(emoji)
                    return self._threads_footer_emoji

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(THREADS_ICON_URL) as resp:
                    if resp.status == 200:
                        image_bytes = await resp.read()
                        created = await self.bot.create_emoji(name="threads", image=image_bytes)
                        self._threads_footer_emoji = str(created)
                        return self._threads_footer_emoji
        except Exception as e:
            print(f"取得或建立 Threads Application Emoji 失敗: {e}")

        return ""

    def _get_upload_limit_bytes(self, ctx) -> int:
        """動態取得當前伺服器的上傳大小上限（Level 0/1: 10MB, Level 2: 50MB, Level 3: 100MB）"""
        guild = getattr(ctx, "guild", None)
        raw_limit = getattr(guild, "filesize_limit", None) or DEFAULT_UPLOAD_LIMIT_BYTES
        return max(1024 * 1024, raw_limit - UPLOAD_LIMIT_MARGIN_BYTES)

    async def _download_media_for_gallery(
        self,
        url: str,
        filename: str,
        max_bytes: int,
    ) -> tuple[discord.File | None, int]:
        """下載圖片或影片成 discord.File 並回傳實際位元組數（供 Components V2 MediaGallery 使用）"""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return None, 0
                    content_length = resp.headers.get("Content-Length")
                    if content_length and int(content_length) > max_bytes:
                        return None, 0

                    chunks = bytearray()
                    async for chunk in resp.content.iter_chunked(65536):
                        chunks.extend(chunk)
                        if len(chunks) > max_bytes:
                            return None, 0

                    data = bytes(chunks)
                    clean_name = url.split("/")[-1].split("?")[0].lower()
                    if clean_name.endswith(('.heic', '.heif')):
                        file_data, converted_name = self._convert_heic_to_jpg(data, filename)
                        converted_bytes = file_data.getvalue()
                        if len(converted_bytes) > max_bytes:
                            return None, 0
                        return discord.File(io.BytesIO(converted_bytes), filename=converted_name), len(converted_bytes)

                    for known_ext in ("png", "gif", "webp", "jpeg", "jpg", "mp4", "mov", "webm"):
                        if clean_name.endswith(f".{known_ext}"):
                            ext = "jpg" if known_ext == "jpeg" else known_ext
                            base = filename.rsplit(".", 1)[0]
                            filename = f"{base}.{ext}"
                            break

                    return discord.File(io.BytesIO(data), filename=filename), len(data)
        except Exception as e:
            print(f"下載媒體失敗 ({url}): {e}")
            return None, 0

    async def _build_threads_post_containers(
        self,
        post,
        *,
        show_all: bool,
        spoiler: bool,
        file_prefix: str,
        max_upload_bytes: int,
        is_secondary: bool = False,
        reply_to_author: str | None = None,
        quoted_author: str | None = None,
    ) -> tuple[list[tuple[discord.ui.Container, list[discord.File], int, int]], list[str]]:
        """建立單篇 Threads 貼文的 Components V2 Container 群組，並回傳超過大小上限的影片網址"""
        container = discord.ui.Container(
            color=TEXT_ATTACHMENT_COLOR if is_secondary else THREADS_ACCENT_COLOR,
        )
        post_files: list[discord.File] = []
        post_bytes = 0
        post_chars = 0
        overflow_videos: list[str] = []

        # 1. 作者與內文區塊
        author_name = post.author.name if post.author and post.author.name else "Threads"
        author_header = f"**[@{author_name}]({post.post_link})**" if post.post_link else f"**@{author_name}**"
        if reply_to_author:
            author_header += f"\n-# ↩️ 回覆 @{reply_to_author}"
        if quoted_author:
            author_header += f"\n-# 🔁 引用 @{quoted_author}"

        body_text = (post.text or "").strip()
        if len(body_text) > 2500:
            body_text = self._truncate_text_for_embed(body_text, 2500, "…")

        header_and_body = f"{author_header}\n\n{body_text}" if body_text else author_header
        post_chars += len(header_and_body)

        author_avatar = post.author.url if post.author and post.author.url else None
        if author_avatar:
            container.add_section(
                discord.ui.TextDisplay(header_and_body),
                accessory=discord.ui.Thumbnail(author_avatar),
            )
        else:
            container.add_text(header_and_body)

        # 2. 圖片與影片（直接放進同一個卡片的 MediaGallery）
        gallery_items: list[tuple[str, bool]] = []
        image_urls = (post.images or [])[: (10 if show_all else 4)]
        for idx, img_url in enumerate(image_urls):
            remaining_bytes = max_upload_bytes - post_bytes
            if remaining_bytes <= 0 or len(post_files) >= 10:
                break
            img_file, size = await self._download_media_for_gallery(
                img_url,
                filename=f"{file_prefix}_img_{idx}.jpg",
                max_bytes=remaining_bytes,
            )
            if img_file is not None:
                post_files.append(img_file)
                post_bytes += size
                gallery_items.append((f"attachment://{img_file.filename}", spoiler))

        for idx, video_url in enumerate(post.videos or []):
            remaining_bytes = max_upload_bytes - post_bytes
            if remaining_bytes <= 0 or len(post_files) >= 10:
                overflow_videos.append(video_url)
                continue
            vid_file, size = await self._download_media_for_gallery(
                video_url,
                filename=f"{file_prefix}_vid_{idx}.mp4",
                max_bytes=remaining_bytes,
            )
            if vid_file is not None:
                post_files.append(vid_file)
                post_bytes += size
                gallery_items.append((f"attachment://{vid_file.filename}", spoiler))
            else:
                overflow_videos.append(video_url)

        if gallery_items:
            gallery = discord.ui.MediaGallery()
            for item_url, item_spoiler in gallery_items[:10]:
                gallery.add_item(item_url, spoiler=item_spoiler)
            container.add_item(gallery)

        # 3. 文字附件（Snippet Attachment）
        extra_containers: list[tuple[discord.ui.Container, list[discord.File], int, int]] = []
        text_attachment = getattr(post, "text_attachment", None)
        if text_attachment:
            base_title = text_attachment.get("title") or "📄 附加文字"
            raw_text = (text_attachment.get("text") or "").strip()
            if raw_text:
                if spoiler:
                    raw_text = raw_text.replace("||", "|\u200b|")
                spoiler_overhead = 4 if spoiler else 0
                title_prefix = f"**{base_title}**\n"
                footer_reserve = 120
                inline_budget = COMPONENTS_V2_TEXT_LIMIT - post_chars - len(title_prefix) - spoiler_overhead - footer_reserve

                if not show_all:
                    if post.post_link:
                        suffix = f"\n\n… [閱讀完整文章]({post.post_link})"
                    else:
                        suffix = "\n\n…（文字過長已截斷，可使用 show_all 查看全文）"

                    if len(raw_text) <= max(200, inline_budget):
                        display_body = f"||{raw_text}||" if spoiler else raw_text
                    else:
                        budget = max(200, inline_budget)
                        truncated = self._truncate_text_for_embed(raw_text, budget, suffix)
                        if spoiler:
                            body_part = truncated[:-len(suffix)]
                            display_body = f"||{body_part}||" + suffix
                        else:
                            display_body = truncated
                    att_block = f"{title_prefix}{display_body}"
                    container.add_separator(divider=True)
                    container.add_text(att_block)
                    post_chars += len(att_block)
                else:
                    chunk_limit = COMPONENTS_V2_TEXT_LIMIT - 100 - spoiler_overhead
                    chunks = self._split_text_for_embeds(raw_text, chunk_limit)
                    total_chunks = len(chunks)
                    if total_chunks == 1 and len(chunks[0]) <= max(0, inline_budget):
                        display_body = f"||{chunks[0]}||" if spoiler else chunks[0]
                        att_block = f"{title_prefix}{display_body}"
                        container.add_separator(divider=True)
                        container.add_text(att_block)
                        post_chars += len(att_block)
                    else:
                        for c_idx, chunk in enumerate(chunks, 1):
                            c_title = f"**{base_title} ({c_idx}/{total_chunks})**" if total_chunks > 1 else f"**{base_title}**"
                            display_body = f"||{chunk}||" if spoiler else chunk
                            c_text = f"{c_title}\n{display_body}"
                            att_container = discord.ui.Container(color=TEXT_ATTACHMENT_COLOR)
                            att_container.add_text(c_text)
                            extra_containers.append((att_container, [], 0, len(c_text)))

        # 4. 底部來源圖示與時間戳
        footer_parts: list[str] = ["Threads"]
        if post.created_at:
            footer_parts.append(f"<t:{int(post.created_at.timestamp())}:s>")
        threads_emoji = await self._get_threads_footer_emoji()
        footer_prefix = f"{threads_emoji} " if threads_emoji else ""
        footer_line = f"-# {footer_prefix}{' • '.join(footer_parts)}"
        post_chars += len(footer_line)
        container.add_text(footer_line)

        containers = [(container, post_files, post_bytes, post_chars), *extra_containers]
        return containers, overflow_videos

    async def _send_threads_preview(
        self,
        ctx,
        social_post,
        show_all: bool,
        spoiler: bool = False,
        quoted_post=None,
    ):
        """使用 Discord Components V2 發送 Threads 預覽訊息（圖片與影片直接嵌入各自卡片內）"""
        _safe_print(f"訊息內容:\n{social_post}")
        upload_limit_bytes = self._get_upload_limit_bytes(ctx)
        parent_posts = getattr(social_post, "parent_posts", None) or []
        reply_to_author = parent_posts[-1].author.name if parent_posts and parent_posts[-1].author else None
        quoted_author = quoted_post.author.name if quoted_post and quoted_post.author else None

        ordered_entries: list[tuple[Any, str, str]] = []
        for idx, parent in enumerate(parent_posts):
            ordered_entries.append((parent, "parent", f"parent_{idx}"))
        ordered_entries.append((social_post, "main", "main"))
        if quoted_post:
            ordered_entries.append((quoted_post, "quoted", "quoted"))

        all_container_groups: list[tuple[discord.ui.Container, list[discord.File], int, int]] = []
        overflow_video_entries: list[tuple[Any, str, str]] = []

        for post, role, prefix in ordered_entries:
            is_secondary = role != "main"
            groups, overflow_videos = await self._build_threads_post_containers(
                post,
                show_all=show_all,
                spoiler=spoiler,
                file_prefix=prefix,
                max_upload_bytes=upload_limit_bytes,
                is_secondary=is_secondary,
                reply_to_author=reply_to_author if role == "main" else None,
                quoted_author=quoted_author if role == "main" else None,
            )
            all_container_groups.extend(groups)
            for v_url in overflow_videos:
                overflow_video_entries.append((post, role, v_url))

        # 依單則訊息限制（4000 字元、10 檔案、伺服器上傳上限）合併成最少的 Components V2 訊息
        batch_containers: list[discord.ui.Container] = []
        batch_files: list[discord.File] = []
        batch_bytes = 0
        batch_chars = 0

        async def _flush_view():
            nonlocal batch_containers, batch_files, batch_bytes, batch_chars
            if not batch_containers:
                return
            view = discord.ui.DesignerView(store=False, timeout=None)
            for c in batch_containers:
                view.add_item(c)
            if batch_files:
                await ctx.followup.send(view=view, files=batch_files)
            else:
                await ctx.followup.send(view=view)
            batch_containers = []
            batch_files = []
            batch_bytes = 0
            batch_chars = 0

        for container, c_files, c_bytes, c_chars in all_container_groups:
            if batch_containers and (
                len(batch_files) + len(c_files) > 10
                or batch_bytes + c_bytes > upload_limit_bytes
                or batch_chars + c_chars > COMPONENTS_V2_TEXT_LIMIT
            ):
                await _flush_view()
            batch_containers.append(container)
            batch_files.extend(c_files)
            batch_bytes += c_bytes
            batch_chars += c_chars

        await _flush_view()

        # 超過單檔上傳上限無法內嵌的影片，退回連結發送
        has_multiple_posts = len(ordered_entries) > 1
        for post, role, video in overflow_video_entries:
            author_tag = f"（@{post.author.name}）" if (has_multiple_posts and post.author and post.author.name) else ""
            if role == "parent":
                label = f"🎬 原貼文影片{author_tag}"
            elif role == "quoted":
                label = f"🎬 引用貼文影片{author_tag}"
            elif parent_posts:
                label = f"🎬 回覆影片{author_tag}"
            else:
                label = f"🎬 影片{author_tag}"
            url_to_send = f"[{label}]({video})" if len(video) <= 1980 else shorten_url(video)
            if spoiler:
                url_to_send = f"||{url_to_send}||"
            await ctx.followup.send(content=url_to_send)

        # 附加外部連結
        for post, _, _ in ordered_entries:
            if post.links:
                for link in post.links:
                    link_to_send = shorten_url(link) if len(link) > 100 else link
                    if spoiler:
                        link_to_send = f"||{link_to_send}||"
                    await ctx.followup.send(content=link_to_send)

    async def _download_video_if_small(
        self,
        url: str,
        filename: str = "video.mp4",
        spoiler: bool = False,
        max_bytes: int = DEFAULT_UPLOAD_LIMIT_BYTES - UPLOAD_LIMIT_MARGIN_BYTES,
    ) -> discord.File | None:
        """若影片小於當前伺服器上傳上限則直接下載成 discord.File，以確保可原生播放且不受 CDN 阻擋或過期影響"""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return None
                    content_length = resp.headers.get("Content-Length")
                    if content_length and int(content_length) > max_bytes:
                        return None

                    chunks = bytearray()
                    async for chunk in resp.content.iter_chunked(65536):
                        chunks.extend(chunk)
                        if len(chunks) > max_bytes:
                            return None

                    clean_name = url.split("/")[-1].split("?")[0]
                    if clean_name and "." in clean_name:
                        ext = clean_name.rsplit(".", 1)[-1].lower()
                        if ext in ("mp4", "mov", "webm"):
                            filename = f"{filename.rsplit('.', 1)[0]}.{ext}"
                    return discord.File(io.BytesIO(bytes(chunks)), filename=filename, spoiler=spoiler)
        except Exception as e:
            print(f"下載預覽影片失敗 ({url}): {e}")
            return None

    async def _download_media_files(self, media_urls: list[str], spoiler: bool = False) -> list[discord.File]:
        """下載媒體檔案並轉換為 discord.File 列表"""
        all_files = []
        async with aiohttp.ClientSession() as session:
            for url in media_urls:
                try:
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            filename = url.split("/")[-1].split("?")[0]
                            if not filename:
                                filename = "unknown_file"

                            # 檢查是否為 HEIC 格式
                            if filename.lower().endswith(('.heic', '.heif')):
                                file_data, filename = self._convert_heic_to_jpg(data, filename)
                                all_files.append(discord.File(file_data, filename=filename, spoiler=spoiler))
                            else:
                                all_files.append(discord.File(io.BytesIO(data), filename=filename, spoiler=spoiler))
                except Exception as e:
                    print(f"下載檔案失敗 {url}: {e}")
        return all_files

    def _split_text_for_embeds(self, text: str, max_length: int) -> list[str]:
        """將長文依段落/換行切分為不超過 max_length 的區塊"""
        remaining = text.strip()
        if not remaining:
            return []

        chunks: list[str] = []
        while len(remaining) > max_length:
            window = remaining[:max_length]
            split_pos = -1

            # 優先在段落換行處切分，其次為單一換行或空白（僅在後半段尋找避免切出過短區塊）
            min_pos = max_length // 2
            for sep in ("\n\n", "\n", " "):
                pos = window.rfind(sep)
                if pos >= min_pos:
                    split_pos = pos + len(sep)
                    break

            if split_pos == -1:
                split_pos = max_length

            chunk = remaining[:split_pos].rstrip()
            if chunk:
                chunks.append(chunk)
            remaining = remaining[split_pos:].lstrip()

        if remaining:
            chunks.append(remaining)

        return chunks

    def _truncate_text_for_embed(self, text: str, max_length: int, suffix: str) -> str:
        """將文字在自然換行處截斷並加上尾綴，確保總長度不超過 max_length"""
        if len(text) <= max_length:
            return text

        budget = max(1, max_length - len(suffix))
        window = text[:budget]
        min_pos = budget // 2
        cut_pos = budget

        for sep in ("\n\n", "\n", " "):
            pos = window.rfind(sep)
            if pos >= min_pos:
                cut_pos = pos
                break

        return text[:cut_pos].rstrip() + suffix

    def _build_text_attachment_embeds(
        self,
        text_attachment: dict,
        post_link: str | None,
        show_all: bool,
        spoiler: bool = False,
    ) -> list[discord.Embed]:
        """建立 Threads 文字附件（Text Attachment）的 Embed 列表"""
        base_title = text_attachment.get("title") or "📄 附加文字"
        raw_text = (text_attachment.get("text") or "").strip()

        if not raw_text:
            return [discord.Embed(title=base_title, color=TEXT_ATTACHMENT_COLOR)]

        if spoiler:
            raw_text = raw_text.replace("||", "|\u200b|")
        spoiler_overhead = 4 if spoiler else 0

        if show_all:
            chunks = self._split_text_for_embeds(raw_text, EMBED_DESCRIPTION_LIMIT - spoiler_overhead)
            total = len(chunks)
            result: list[discord.Embed] = []
            for idx, chunk in enumerate(chunks, 1):
                title = f"{base_title} ({idx}/{total})" if total > 1 else base_title
                description = f"||{chunk}||" if spoiler else chunk
                result.append(
                    discord.Embed(
                        title=title,
                        description=description,
                        color=TEXT_ATTACHMENT_COLOR,
                    )
                )
            return result

        if post_link:
            suffix = f"\n\n… [閱讀完整文章]({post_link})"
        else:
            suffix = "\n\n…（文字過長已截斷，可使用 show_all 查看全文）"

        max_body_len = EMBED_DESCRIPTION_LIMIT - spoiler_overhead
        if len(raw_text) <= max_body_len:
            description = f"||{raw_text}||" if spoiler else raw_text
        else:
            truncated = self._truncate_text_for_embed(
                raw_text,
                EMBED_DESCRIPTION_LIMIT - spoiler_overhead,
                suffix,
            )
            if spoiler:
                body = truncated[:-len(suffix)]
                description = f"||{body}||" + suffix
            else:
                description = truncated

        return [
            discord.Embed(
                title=base_title,
                description=description,
                color=TEXT_ATTACHMENT_COLOR,
            )
        ]

    async def _prepare_post_embeds(
        self,
        post,
        *,
        use_text_embed: bool,
        show_all: bool,
        spoiler: bool,
        file_prefix: str,
        is_parent: bool = False,
        reply_to_author: str | None = None,
    ) -> tuple[list[discord.Embed], list[discord.File], list[discord.Embed]]:
        """建立單篇貼文的核心 Embeds、圖片附件與文字附件 Embeds"""
        embeds = build_text_embed(post) if use_text_embed else build_embeds(post)
        if embeds:
            footer_text = embeds[0].footer.text if embeds[0].footer else None
            footer_icon = embeds[0].footer.icon_url if embeds[0].footer else discord.Embed.Empty
            if is_parent:
                embeds[0].color = TEXT_ATTACHMENT_COLOR
            elif reply_to_author:
                reply_tag = f"↩️ 回覆 @{reply_to_author}"
                new_footer = f"{reply_tag} • {footer_text}" if footer_text else reply_tag
                embeds[0].set_footer(text=new_footer, icon_url=footer_icon)

        files: list[discord.File] = []
        if not use_text_embed and post.images:
            # 方案 A：下載前 4 張圖片並以 attachment:// 關聯到 Embed，解決 Meta CDN 阻擋 Discord Proxy 造成圖片消失的問題
            files = await self._download_images_for_embed(post.images, prefix=file_prefix)
            if files:
                for idx, file in enumerate(files):
                    if idx < len(embeds):
                        embeds[idx].set_image(url=f"attachment://{file.filename}")
                # 如果下載的檔案數少於原本產生的 embeds 數量，只保留有成功附加圖片的 embed (至少保留第 1 個)
                if len(files) < len(embeds):
                    embeds = embeds[:max(1, len(files))]

        attachment_embeds: list[discord.Embed] = []
        text_attachment = getattr(post, "text_attachment", None)
        if text_attachment:
            attachment_embeds = self._build_text_attachment_embeds(
                text_attachment,
                post.post_link,
                show_all,
                spoiler,
            )

        return embeds, files, attachment_embeds

    async def _send_preview(self, ctx, social_post, show_all: bool, spoiler: bool = False):
        """發送預覽訊息"""
        _safe_print(f"訊息內容:\n{social_post}")
        use_text_embed = show_all or spoiler
        parent_posts = getattr(social_post, "parent_posts", None) or []
        ordered_posts = [*parent_posts, social_post]

        # 將每篇貼文打包成群組（保持 embed 與其對應的 attachment:// 檔案在同一則訊息）
        embed_groups: list[tuple[list[discord.Embed], list[discord.File]]] = []
        reply_to_author = parent_posts[-1].author.name if parent_posts and parent_posts[-1].author else None
        for idx, post in enumerate(ordered_posts):
            is_parent = post is not social_post
            prefix = f"parent_{idx}" if is_parent else "preview"
            post_embeds, post_files, att_embeds = await self._prepare_post_embeds(
                post,
                use_text_embed=use_text_embed,
                show_all=show_all,
                spoiler=spoiler,
                file_prefix=prefix,
                is_parent=is_parent,
                reply_to_author=None if is_parent else reply_to_author,
            )
            embed_groups.append((post_embeds, post_files))
            for att_embed in att_embeds:
                embed_groups.append(([att_embed], []))

        content_url = f"<{social_post.post_link}>" if social_post.post_link else ""
        batch_embeds: list[discord.Embed] = []
        batch_files: list[discord.File] = []
        batch_chars = 0
        first_message = True

        async def _flush_batch():
            nonlocal batch_embeds, batch_files, batch_chars, first_message
            if not batch_embeds:
                return
            kwargs: dict[str, Any] = {"embeds": batch_embeds}
            if first_message and content_url:
                kwargs["content"] = content_url
            if batch_files:
                kwargs["files"] = batch_files
            await ctx.followup.send(**kwargs)
            batch_embeds = []
            batch_files = []
            batch_chars = 0
            first_message = False

        for group_embeds, group_files in embed_groups:
            group_chars = sum(len(e) for e in group_embeds)
            if batch_embeds and (
                len(batch_embeds) + len(group_embeds) > 10
                or len(batch_files) + len(group_files) > 10
                or batch_chars + group_chars > EMBED_TOTAL_CHARS_LIMIT
            ):
                await _flush_batch()
            batch_embeds.extend(group_embeds)
            batch_files.extend(group_files)
            batch_chars += group_chars

        await _flush_batch()

        for post in ordered_posts:
            is_parent = post is not social_post
            if show_all:
                media_urls = (post.images or []) + (post.videos or [])
                if media_urls:
                    all_files = await self._download_media_files(media_urls, spoiler=spoiler)
                    if all_files:
                        # Discord 限制一次最多 10 個檔案
                        chunk_size = 10
                        for i in range(0, len(all_files), chunk_size):
                            chunk = all_files[i:i + chunk_size]
                            await ctx.followup.send(files=chunk)
            else:
                if spoiler and post.images:
                    # Discord Embed 圖片不支援防雷遮罩，改以獨立防雷附件送出全部圖片
                    spoiler_files = await self._download_media_files(post.images, spoiler=True)
                    if spoiler_files:
                        chunk_size = 10
                        for i in range(0, len(spoiler_files), chunk_size):
                            chunk = spoiler_files[i:i + chunk_size]
                            await ctx.followup.send(files=chunk)

                if post.videos:
                    upload_limit_bytes = self._get_upload_limit_bytes(ctx)
                    has_parents = bool(parent_posts)
                    author_tag = f"（@{post.author.name}）" if (has_parents and post.author and post.author.name) else ""
                    if is_parent:
                        video_prefix = "🎬 原貼文影片"
                    elif has_parents:
                        video_prefix = "🎬 回覆影片"
                    else:
                        video_prefix = "🎬 影片"
                    file_prefix = "parent_video" if is_parent else "video"
                    for idx, video in enumerate(post.videos, 1):
                        label = f"{video_prefix} {idx}" if len(post.videos) > 1 else video_prefix
                        video_file = await self._download_video_if_small(
                            video,
                            filename=f"{file_prefix}_{idx}.mp4",
                            spoiler=spoiler,
                            max_bytes=upload_limit_bytes,
                        )
                        if video_file is not None:
                            try:
                                if has_parents:
                                    await ctx.followup.send(content=f"{label}{author_tag}", file=video_file)
                                else:
                                    await ctx.followup.send(file=video_file)
                                continue
                            except discord.HTTPException as e:
                                print(f"上傳影片附件失敗，改用連結送出 ({video}): {e}")

                        # ctx.followup.send() 本身是 Interaction Webhook，支援 [文字](網址) 遮罩超連結並可觸發 Discord 內建 .mp4 播放器
                        if len(video) <= 1980:
                            url_to_send = f"[{label}{author_tag}]({video})"
                        else:
                            url_to_send = shorten_url(video)
                        if spoiler:
                            url_to_send = f"||{url_to_send}||"
                        await ctx.followup.send(content=url_to_send)

            if post.links:
                for link in post.links:
                    link_to_send = shorten_url(link) if len(link) > 100 else link
                    if spoiler:
                        link_to_send = f"||{link_to_send}||"
                    await ctx.followup.send(content=link_to_send)
