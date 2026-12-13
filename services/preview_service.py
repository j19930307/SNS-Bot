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
TEXT_ATTACHMENT_COLOR = discord.Color.from_rgb(128, 132, 142)


class PreviewService:
    """預覽服務類別"""

    def __init__(self, bot: discord.Bot):
        self.bot = bot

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
        """預覽 Threads 內容"""
        import threads_crawler
        social_post, share_info = await threads_crawler.fetch_data_from_browser(url)

        if social_post:
            await self._send_preview(ctx, social_post, show_all, spoiler)
            if share_info:
                await self._send_preview(ctx, share_info, show_all, spoiler)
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

    async def _download_images_for_embed(self, image_urls: list[str]) -> list[discord.File]:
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

                        filename = f"preview_{idx}.{ext}"
                        if clean_name.endswith(('.heic', '.heif')):
                            file_data, filename = self._convert_heic_to_jpg(data, f"preview_{idx}.heic")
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

    async def _send_preview(self, ctx, social_post, show_all: bool, spoiler: bool = False):
        """發送預覽訊息"""
        _safe_print(f"訊息內容:\n{social_post}")
        use_text_embed = show_all or spoiler
        embeds = build_text_embed(social_post) if use_text_embed else build_embeds(social_post)

        files = []
        if not use_text_embed and social_post.images:
            # 方案 A：下載前 4 張圖片並以 attachment:// 關聯到 Embed，解決 Meta CDN 阻擋 Discord Proxy 造成圖片消失的問題
            files = await self._download_images_for_embed(social_post.images)
            if files:
                for idx, file in enumerate(files):
                    if idx < len(embeds):
                        embeds[idx].set_image(url=f"attachment://{file.filename}")
                # 如果下載的檔案數少於原本產生的 embeds 數量，只保留有成功附加圖片的 embed (至少保留第 1 個)
                if len(files) < len(embeds):
                    embeds = embeds[:max(1, len(files))]

        extra_embeds: list[discord.Embed] = []
        text_attachment = getattr(social_post, "text_attachment", None)
        if text_attachment:
            attachment_embeds = self._build_text_attachment_embeds(
                text_attachment,
                social_post.post_link,
                show_all,
                spoiler,
            )
            current_chars = sum(len(e) for e in embeds)
            for att_embed in attachment_embeds:
                att_chars = len(att_embed)
                if len(embeds) < 10 and current_chars + att_chars <= EMBED_TOTAL_CHARS_LIMIT:
                    embeds.append(att_embed)
                    current_chars += att_chars
                else:
                    extra_embeds.append(att_embed)

        content_url = f"<{social_post.post_link}>" if social_post.post_link else ""
        if files:
            await ctx.followup.send(content=content_url, embeds=embeds, files=files)
        else:
            await ctx.followup.send(content=content_url, embeds=embeds)

        if extra_embeds:
            batch: list[discord.Embed] = []
            batch_chars = 0
            for att_embed in extra_embeds:
                att_chars = len(att_embed)
                if batch and (len(batch) >= 10 or batch_chars + att_chars > EMBED_TOTAL_CHARS_LIMIT):
                    await ctx.followup.send(embeds=batch)
                    batch = []
                    batch_chars = 0
                batch.append(att_embed)
                batch_chars += att_chars
            if batch:
                await ctx.followup.send(embeds=batch)

        if show_all:
            media_urls = (social_post.images or []) + (social_post.videos or [])
            if media_urls:
                all_files = await self._download_media_files(media_urls, spoiler=spoiler)
                if all_files:
                    # Discord 限制一次最多 10 個檔案
                    chunk_size = 10
                    for i in range(0, len(all_files), chunk_size):
                        chunk = all_files[i:i + chunk_size]
                        await ctx.followup.send(files=chunk)
        else:
            if spoiler and social_post.images:
                # Discord Embed 圖片不支援防雷遮罩，改以獨立防雷附件送出全部圖片
                spoiler_files = await self._download_media_files(social_post.images, spoiler=True)
                if spoiler_files:
                    chunk_size = 10
                    for i in range(0, len(spoiler_files), chunk_size):
                        chunk = spoiler_files[i:i + chunk_size]
                        await ctx.followup.send(files=chunk)

            if social_post.videos:
                for idx, video in enumerate(social_post.videos, 1):
                    label = f"🎬 影片 {idx}" if len(social_post.videos) > 1 else "🎬 影片"
                    # 使用 Markdown 超連結隱藏長網址防止洗版，同時保留網址中的 .mp4 特徵觸發 Discord 內建播放器
                    if len(video) <= 1980:
                        url_to_send = f"[{label}]({video})"
                    else:
                        url_to_send = shorten_url(video)
                    if spoiler:
                        url_to_send = f"||{url_to_send}||"
                    await ctx.followup.send(content=url_to_send)

        if social_post.links:
            for link in social_post.links:
                link_to_send = shorten_url(link) if len(link) > 100 else link
                if spoiler:
                    link_to_send = f"||{link_to_send}||"
                await ctx.followup.send(content=link_to_send)
