"""
預覽服務
負責處理各種社群媒體連結的預覽功能（統一使用 Discord Components V2）
"""
import asyncio
import io
import re
import sys
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse, urlunparse

import aiohttp
import discord
from PIL import Image
from pillow_heif import register_heif_opener
from sns_core.utils import get_domain_from_url

from utils.url_utils import shorten_url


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

COMPONENTS_V2_TEXT_LIMIT = 3900
DEFAULT_UPLOAD_LIMIT_BYTES = 10 * 1024 * 1024  # Discord 預設（無 Boost / DM）單次上傳上限 10MB
UPLOAD_LIMIT_MARGIN_BYTES = 512 * 1024  # 預留 512KB 給 multipart 與 JSON 封裝
SECONDARY_CARD_COLOR = discord.Color.from_rgb(128, 132, 142)
PRIMARY_CARD_COLOR = discord.Color.from_rgb(24, 24, 24)

# 平台顯示名稱、圖示網址、Bot Application Emoji 名稱與卡片色條
PLATFORM_SOURCES: dict[str, tuple[str, str, str, discord.Color]] = {
    "twitter.com": (
        "X",
        "https://i.postimg.cc/Hk2WNNMT/X-icon-2-svg.png",
        "sns_x",
        discord.Color.from_rgb(24, 24, 24),
    ),
    "x.com": (
        "X",
        "https://i.postimg.cc/Hk2WNNMT/X-icon-2-svg.png",
        "sns_x",
        discord.Color.from_rgb(24, 24, 24),
    ),
    "instagram.com": (
        "Instagram",
        "https://i.postimg.cc/4x5400cs/Instagram-icon.png",
        "sns_instagram",
        discord.Color.from_rgb(225, 48, 108),
    ),
    "weverse.io": (
        "Weverse",
        "https://i.postimg.cc/8zHkYYv8/icon.webp",
        "sns_weverse",
        discord.Color.from_rgb(10, 212, 186),
    ),
    "threads.com": (
        "Threads",
        "https://i.postimg.cc/RZRCYYHk/free-threads-logo-icon-svg-download-png-8461527.png",
        "sns_threads",
        discord.Color.from_rgb(24, 24, 24),
    ),
    "berriz.in": (
        "Berriz",
        "https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/bc/89/c1/bc89c180-8705-949a-2bd7-feaef8ddf7dc/AppIcon-0-0-1x_U007epad-0-1-sRGB-85-220.png/512x512bb.jpg",
        "sns_berriz",
        discord.Color.from_rgb(120, 86, 255),
    ),
    "link.berriz.in": (
        "Berriz",
        "https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/bc/89/c1/bc89c180-8705-949a-2bd7-feaef8ddf7dc/AppIcon-0-0-1x_U007epad-0-1-sRGB-85-220.png/512x512bb.jpg",
        "sns_berriz",
        discord.Color.from_rgb(120, 86, 255),
    ),
    "artist.mnetplus.world": (
        "Plus Chat",
        "https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/a7/85/b4/a785b429-0680-f7ca-bee4-da76381dc4be/AppIcon-0-0-1x_U007epad-0-1-85-220.png/512x512bb.jpg",
        "sns_pluschat",
        discord.Color.from_rgb(255, 64, 129),
    ),
}

BSTAGE_SOURCE: tuple[str, str, str, discord.Color] = (
    "b.stage",
    "https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/7a/a6/5f/7aa65f0d-8c9d-dcd0-823a-34d377288f05/AppIcon-0-0-1x_U007epad-0-1-85-220.png/512x512bb.jpg",
    "sns_bstage",
    discord.Color.from_rgb(45, 45, 45),
)

BSTAGE_CUSTOM_DOMAINS = {
    "h1key-official.com",
    "purplekiss.co.kr",
    "kissoflife-official.com",
}

AT_HANDLE_PLATFORMS = {"Threads", "Instagram"}


class PreviewService:
    """預覽服務類別"""

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        self._app_emojis_loaded = False
        self._source_emojis: dict[str, str] = {}

    async def generate_preview(self, ctx, url: str, spoiler: bool = False):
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
                await self._process_single_url(ctx, url_item, spoiler)
            except Exception as e:
                await ctx.followup.send(f"預覽生成失敗 ({url_item}): {str(e)}", ephemeral=True)

    async def _process_single_url(self, ctx, url: str, spoiler: bool = False):
        """處理單一網址"""
        domain = get_domain_from_url(url)

        if not domain:
            await ctx.followup.send(f"無法識別的連結格式: {url}", ephemeral=True)
            return

        if domain in ['twitter.com', 'x.com']:
            await self._preview_twitter(ctx, url, domain, spoiler)
        elif domain == 'weverse.io':
            await self._preview_weverse(ctx, url, spoiler)
        elif domain == 'instagram.com':
            await self._preview_instagram(ctx, url, spoiler)
        elif domain == 'threads.com':
            await self._preview_threads(ctx, url, spoiler)
        elif domain == 'link.berriz.in':
            await self._preview_berriz(ctx, url, spoiler)
        elif "story/feed" in url:
            await self._preview_bstage(ctx, url, spoiler)
        else:
            await ctx.followup.send(f"不支援的網站: {url}", ephemeral=True)

    @staticmethod
    def _to_fixvx_url(url: str) -> str:
        """將 X/Twitter 連結替換為 fixvx.com 替代預覽網址"""
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        if host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com"):
            return urlunparse((
                parsed.scheme or "https",
                "fixvx.com",
                parsed.path,
                parsed.params,
                "",
                parsed.fragment,
            ))
        return url.replace("x.com", "fixvx.com").replace("twitter.com", "fixvx.com")

    async def _preview_twitter(self, ctx, url: str, domain: str, spoiler: bool = False):
        """預覽 Twitter/X 內容"""
        pattern = r'(https://' + re.escape(domain) + r'/[^?]+)'
        match = re.search(pattern, url)

        if match:
            tweet_url = match.group(1)
            print(f"提取的推文連結: {tweet_url}")

            import twitter_crawler
            social_post = twitter_crawler.fetch_data(tweet_url)
            if social_post:
                fixvx_url = self._to_fixvx_url(tweet_url)
                await self._send_preview(
                    ctx,
                    social_post,
                    spoiler,
                    fallback_url_on_overflow=fixvx_url,
                )
            else:
                fixvx_url = self._to_fixvx_url(url)
                await ctx.followup.send(f"||{fixvx_url}||" if spoiler else fixvx_url)

    async def _preview_weverse(self, ctx, url: str, spoiler: bool = False):
        """預覽 Weverse 內容"""
        match = re.search(r'(https://weverse.io/[^?]+)', url)

        if match:
            weverse_url = match.group(0)
            print(f"提取的 Weverse 連結: {weverse_url}")

            import weverse_crawler
            social_post = await weverse_crawler.fetch_data(weverse_url)
            if social_post:
                await self._send_preview(ctx, social_post, spoiler)
            else:
                await ctx.followup.send("抓取 Weverse 資料失敗", ephemeral=True)

    async def _resolve_instagram_share_url(
        self,
        url: str,
        max_retries: int = 2,
        retry_delay: float = 1.0,
    ) -> str:
        """解析 Instagram /share/ 短連結，透過瀏覽器指紋模擬、重試與重新導向取得實際貼文連結"""
        post_pattern = r'(?:https?://)?(?:www\.)?instagram\.com/(?:(?!share/)[^/]+/)?(?:p|reel|reels|stories)/[^/?#]+'
        impersonate_profiles = ("chrome", "safari", "edge")

        def _extract_candidate(candidate_url: str) -> str | None:
            match = re.search(post_pattern, candidate_url)
            if match:
                return candidate_url
            if "/accounts/login" in candidate_url:
                next_paths = parse_qs(urlparse(candidate_url).query).get("next")
                if next_paths:
                    decoded = unquote(next_paths[0])
                    candidate = urljoin("https://www.instagram.com/", decoded)
                    if re.search(post_pattern, candidate):
                        return candidate
            return None

        def _resolve_sync() -> str:
            import time
            from curl_cffi import requests as curl_requests

            headers = {
                "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "accept-language": "en-US,en;q=0.9",
                "upgrade-insecure-requests": "1",
            }
            for attempt in range(max_retries):
                profile = impersonate_profiles[attempt % len(impersonate_profiles)]
                current_url = url
                try:
                    with curl_requests.Session(impersonate=profile) as session:
                        for _ in range(5):
                            resp = session.get(
                                current_url,
                                headers=headers,
                                allow_redirects=False,
                                timeout=10,
                            )
                            status = resp.status_code
                            location = resp.headers.get("location") or resp.headers.get("Location")

                            if status in (301, 302, 303, 307, 308) and location:
                                current_url = urljoin(current_url, location)
                                resolved = _extract_candidate(current_url)
                                if resolved:
                                    return resolved
                                if "/accounts/login" in current_url:
                                    print(
                                        f"Instagram share 導向登入頁 (attempt {attempt + 1}/{max_retries}, "
                                        f"profile={profile}): {url} -> {current_url}"
                                    )
                                    break
                            elif status == 200 and resp.text:
                                # 某些雲端 IP 會直接回傳 HTML，從 og:url 或 canonical 嘗試擷取貼文網址
                                meta_match = re.search(
                                    r'(?:property=["\']og:url["\'][^>]+content=|rel=["\']canonical["\'][^>]+href=)["\']([^"\']+)["\']',
                                    resp.text,
                                )
                                if meta_match:
                                    resolved = _extract_candidate(meta_match.group(1))
                                    if resolved:
                                        return resolved
                                print(
                                    f"Instagram share 回傳 200 但無貼文網址 (attempt {attempt + 1}/{max_retries}, "
                                    f"profile={profile}): {current_url}"
                                )
                                break
                            else:
                                print(
                                    f"Instagram share 無法解析 (attempt {attempt + 1}/{max_retries}, "
                                    f"profile={profile}): {current_url}, status={status}, location={location}"
                                )
                                break
                except Exception as e:
                    print(
                        f"解析 Instagram share 連結例外 (attempt {attempt + 1}/{max_retries}, "
                        f"profile={profile}): {url} -> {e}"
                    )

                if attempt < max_retries - 1 and retry_delay > 0:
                    time.sleep(retry_delay)

            return url

        try:
            return await asyncio.to_thread(_resolve_sync)
        except Exception as e:
            print(f"解析 Instagram share 連結失敗 ({url}): {e}")
            return url

    @staticmethod
    def _to_oginstagram_url(url: str) -> str:
        """將 Instagram 連結替換為 oginstagram.com 替代預覽網址"""
        parsed = urlparse(url)
        netloc = parsed.netloc
        if "instagram.com" in netloc:
            netloc = netloc.replace("instagram.com", "oginstagram.com")
            return urlunparse((
                parsed.scheme or "https",
                netloc,
                parsed.path,
                parsed.params,
                "",
                parsed.fragment,
            ))
        return url.replace("instagram.com", "oginstagram.com")

    async def _preview_instagram(self, ctx, url: str, spoiler: bool = False):
        """預覽 Instagram 內容"""
        is_share_link = bool(re.search(r'(?:https?://)?(?:www\.)?instagram\.com/share/', url))
        # 支援 Instagram 分享短連結: instagram.com/share/{id} 或 instagram.com/share/{type}/{id}
        if is_share_link:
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
            social_post = await asyncio.to_thread(instagram_crawler.fetch_data_from_graphql, instagram_url)

            if social_post and not (post_type in ("reel", "reels") and not social_post.videos):
                _safe_print(social_post)
                await self._send_preview(ctx, social_post, spoiler)
            else:
                alt_url = self._to_oginstagram_url(instagram_url)
                await ctx.followup.send(f"||{alt_url}||" if spoiler else alt_url)
        elif is_share_link:
            # 若雲端 IP 被 Instagram 擋下無法展開 /share/ 短連結，退回替代預覽網址而非誤判為無效連結
            print(f"⚠️ 無法展開 Instagram share 連結，改用替代網址: {url}")
            alt_url = self._to_oginstagram_url(url)
            await ctx.followup.send(f"||{alt_url}||" if spoiler else alt_url)
        else:
            print(f"❌ 無法解析 Instagram URL: {url}")
            await ctx.followup.send("❌ 無效的 Instagram 連結")

    async def _preview_threads(self, ctx, url: str, spoiler: bool = False):
        """預覽 Threads 內容"""
        import threads_crawler
        social_post, share_info = await threads_crawler.fetch_data_from_browser(url)

        if social_post:
            await self._send_preview(ctx, social_post, spoiler, quoted_post=share_info)
        else:
            alt_url = threads_crawler.to_fzthreads_url(url)
            await ctx.followup.send(f"||{alt_url}||" if spoiler else alt_url)

    async def _preview_berriz(self, ctx, url: str, spoiler: bool = False):
        """預覽 Berriz 內容"""
        import berriz_crawler
        social_post = berriz_crawler.fetch_data(url)

        if social_post:
            await self._send_preview(ctx, social_post, spoiler)
        else:
            await ctx.followup.send("抓取資料失敗", ephemeral=True)

    async def _preview_bstage(self, ctx, url: str, spoiler: bool = False):
        """預覽 B.stage 內容"""
        import bstage_crawler
        social_post = bstage_crawler.fetch_data(url)

        if social_post:
            await self._send_preview(ctx, social_post, spoiler)
        else:
            await ctx.followup.send("資料解析失敗", ephemeral=True)

    def _resolve_post_source(self, post) -> tuple[str | None, str | None, str | None, discord.Color]:
        """依據貼文網址解析平台名稱、圖示 URL、Application Emoji 名稱與色條顏色"""
        domain = get_domain_from_url(post.post_link or "") or ""
        if domain in PLATFORM_SOURCES:
            return PLATFORM_SOURCES[domain]
        if domain in BSTAGE_CUSTOM_DOMAINS or domain.endswith(".bstage.in") or "story/feed" in (post.post_link or ""):
            return BSTAGE_SOURCE
        return None, None, None, PRIMARY_CARD_COLOR

    def _convert_image_to_png_bytes(self, data: bytes) -> bytes:
        """將非 PNG/JPEG/GIF 格式（例如 WebP）轉換成 PNG 位元組，供 Discord Application Emoji 上傳"""
        image = Image.open(io.BytesIO(data))
        if image.mode != "RGBA":
            image = image.convert("RGBA")
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()

    async def _get_source_footer_emoji(self, emoji_name: str | None, icon_url: str | None) -> str:
        """取得當前 Bot 的平台 Application Emoji；若尚未建立則自動上傳並快取"""
        if not emoji_name or not self.bot:
            return ""

        if emoji_name in self._source_emojis:
            return self._source_emojis[emoji_name]

        try:
            if not self.bot.application_id:
                app_info = await self.bot.application_info()
                self.bot._connection.application_id = app_info.id

            if not self._app_emojis_loaded:
                emojis = await self.bot.fetch_emojis()
                for emoji in emojis:
                    self._source_emojis[emoji.name] = str(emoji)
                self._app_emojis_loaded = True
                if emoji_name in self._source_emojis:
                    return self._source_emojis[emoji_name]

            if not icon_url:
                return ""

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(icon_url) as resp:
                    if resp.status == 200:
                        image_bytes = await resp.read()
                        content_type = (resp.headers.get("Content-Type") or "").lower()
                        if "webp" in content_type or icon_url.lower().endswith(".webp"):
                            image_bytes = self._convert_image_to_png_bytes(image_bytes)
                        created = await self.bot.create_emoji(name=emoji_name, image=image_bytes)
                        self._source_emojis[emoji_name] = str(created)
                        return self._source_emojis[emoji_name]
        except Exception as e:
            print(f"取得或建立 {emoji_name} Application Emoji 失敗: {e}")

        return ""

    async def _build_footer_line(
        self,
        source_name: str | None,
        icon_url: str | None,
        emoji_name: str | None,
        created_at,
    ) -> str:
        """建立卡片底部來源圖示與時間戳（有 Logo 時省略平台名稱，無 Logo 時退回顯示平台名稱）"""
        source_emoji = await self._get_source_footer_emoji(emoji_name, icon_url) if source_name else ""
        footer_parts: list[str] = []
        if source_emoji:
            footer_parts.append(source_emoji)
        elif source_name:
            footer_parts.append(source_name)
        if created_at:
            footer_parts.append(f"<t:{int(created_at.timestamp())}:s>")
        return f"-# {' • '.join(footer_parts)}" if footer_parts else ""

    def _convert_heic_to_jpg(self, data: bytes, filename: str) -> tuple[io.BytesIO, str]:
        """將 HEIC 圖片轉換為 JPG 格式"""
        try:
            image = Image.open(io.BytesIO(data))

            # 轉換為 RGB（JPG 不支援透明度）
            if image.mode in ('RGBA', 'LA', 'P'):
                rgb_image = Image.new('RGB', image.size, (255, 255, 255))
                rgb_image.paste(image, mask=image.split()[-1] if image.mode == 'RGBA' else None)
                image = rgb_image
            elif image.mode != 'RGB':
                image = image.convert('RGB')

            output = io.BytesIO()
            image.save(output, format='JPEG', quality=100)
            output.seek(0)

            new_filename = filename.rsplit('.', 1)[0] + '.jpg'
            return output, new_filename
        except Exception as e:
            print(f"轉換 HEIC 失敗: {e}")
            return io.BytesIO(data), filename

    def _get_upload_limit_bytes(self, ctx) -> int:
        """動態取得當前互動/伺服器的上傳大小上限（優先使用 Discord Interaction 回傳的 attachment_size_limit）"""
        interaction = getattr(ctx, "interaction", None)
        attachment_limit = getattr(interaction, "attachment_size_limit", None)
        guild = getattr(ctx, "guild", None)
        guild_limit = getattr(guild, "filesize_limit", None)
        raw_limit = attachment_limit or guild_limit or DEFAULT_UPLOAD_LIMIT_BYTES
        return max(1024 * 1024, raw_limit - UPLOAD_LIMIT_MARGIN_BYTES)

    @staticmethod
    def _needs_reupload_image(url: str) -> bool:
        """判斷圖片是否需要先下載再以附件上傳（Meta CDN 會擋 Discord Proxy/過期，HEIC 需轉 JPG）"""
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").lower()
        if any(domain in host for domain in ("cdninstagram.com", "fbcdn.net")):
            return True
        if path.endswith((".heic", ".heif")):
            return True
        return False

    @staticmethod
    def _can_direct_embed_video(url: str) -> bool:
        """判斷影片是否可直接以外部網址嵌入 MediaGallery（無需下載重傳，不受伺服器上傳上限限制）"""
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").lower()
        if (host == "twimg.com" or host.endswith(".twimg.com")) and path.endswith((".mp4", ".mov", ".webm")):
            return True
        return False

    async def _download_media_for_gallery(
        self,
        url: str,
        filename: str,
        max_bytes: int,
        session: aiohttp.ClientSession | None = None,
    ) -> tuple[discord.File | None, int]:
        """下載圖片或影片成 discord.File 並回傳實際位元組數（供 Components V2 MediaGallery 使用）"""
        async def _do_download(active_session: aiohttp.ClientSession) -> tuple[discord.File | None, int]:
            async with active_session.get(url) as resp:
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

                resolved_name = filename
                for known_ext in ("png", "gif", "webp", "jpeg", "jpg", "mp4", "mov", "webm"):
                    if clean_name.endswith(f".{known_ext}"):
                        ext = "jpg" if known_ext == "jpeg" else known_ext
                        base = filename.rsplit(".", 1)[0]
                        resolved_name = f"{base}.{ext}"
                        break

                return discord.File(io.BytesIO(data), filename=resolved_name), len(data)

        try:
            if session is not None:
                return await _do_download(session)
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as owned_session:
                return await _do_download(owned_session)
        except Exception as e:
            print(f"下載媒體失敗 ({url}): {e}")
            return None, 0

    def _split_text_for_cards(self, text: str, max_length: int) -> list[str]:
        """將長文依段落/換行切分為不超過 max_length 的區塊"""
        remaining = text.strip()
        if not remaining:
            return []

        chunks: list[str] = []
        while len(remaining) > max_length:
            window = remaining[:max_length]
            split_pos = -1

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

    def _truncate_text(self, text: str, max_length: int, suffix: str) -> str:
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

    async def _build_post_containers(
        self,
        post,
        *,
        spoiler: bool,
        file_prefix: str,
        max_upload_bytes: int,
        is_secondary: bool = False,
        reply_to_author: str | None = None,
        quoted_author: str | None = None,
        include_footer: bool = True,
    ) -> tuple[list[tuple[discord.ui.Container, list[discord.File], int, int]], list[str]]:
        """建立單篇貼文的 Components V2 Container 群組，並回傳超過大小上限的影片網址"""
        source_name, icon_url, emoji_name, accent_color = self._resolve_post_source(post)
        container = discord.ui.Container(
            color=SECONDARY_CARD_COLOR if is_secondary else accent_color,
        )
        post_files: list[discord.File] = []
        post_bytes = 0
        post_chars = 0
        overflow_videos: list[str] = []
        extra_containers: list[tuple[discord.ui.Container, list[discord.File], int, int]] = []

        # 1. 作者、標題與內文區塊
        raw_author = (post.author.name if post.author and post.author.name else "") or (source_name or "Post")
        if source_name in AT_HANDLE_PLATFORMS and not raw_author.startswith("@") and "(@" not in raw_author:
            display_author = f"@{raw_author}"
        else:
            display_author = raw_author

        author_header = f"**[{display_author}]({post.post_link})**" if post.post_link else f"**{display_author}**"
        if hasattr(post, 'weverse_attachments') and post.post_link:
            name = re.sub(r'[\x00-\x1f\x7f]', ' ', display_author[:100])
            match = None if '<' in name or '>' in name else re.search(r'[A-Za-z\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7a3]+', name)
            if match and not ((match.start() and name[match.start() - 1] == '\u200d') or
                              (match.end() < len(name) and name[match.end()] in '\u200d\ufe0e\ufe0f\u20e3')):
                author_header = f"**{name[:match.start()]}[{match.group()}]({post.post_link}){name[match.end():]}**"
            else:
                author_header = f"**{name} [查看貼文]({post.post_link})**"
        if reply_to_author:
            reply_display = reply_to_author if reply_to_author.startswith("@") else f"@{reply_to_author}"
            author_header += f"\n-# ↩️ 回覆 {reply_display}"
        if quoted_author:
            quoted_display = quoted_author if quoted_author.startswith("@") else f"@{quoted_author}"
            author_header += f"\n-# 🔁 引用 {quoted_display}"

        body_parts: list[str] = []
        if post.title:
            body_parts.append(f"### {post.title.strip()}")
        raw_body = (post.text or "").strip()
        if raw_body:
            if len(raw_body) > 2500:
                raw_body = self._truncate_text(raw_body, 2500, "…")
            body_parts.append(raw_body)

        body_text = "\n\n".join(body_parts)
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

        # 2. 圖片與影片（全部顯示；若有 media_items 則依原貼文順序排列，每張卡片 MediaGallery 最多 10 個媒體）
        ordered_media = getattr(post, "media_items", None)
        if ordered_media:
            media_queue: list[tuple[str, str, bool]] = [
                (
                    m_url,
                    f"{file_prefix}_{'vid' if m_is_video else 'img'}_{i}.{'mp4' if m_is_video else 'jpg'}",
                    bool(m_is_video),
                )
                for i, (m_url, m_is_video) in enumerate(ordered_media)
                if m_url
            ]
        else:
            image_urls = list(post.images or [])
            video_urls = list(post.videos or [])
            media_queue = [
                (u, f"{file_prefix}_img_{i}.jpg", False) for i, u in enumerate(image_urls)
            ] + [
                (u, f"{file_prefix}_vid_{i}.mp4", True) for i, u in enumerate(video_urls)
            ]

        primary_gallery_items: list[tuple[str, bool]] = []
        overflow_gallery_groups: list[tuple[list[discord.File], int, list[tuple[str, bool]]]] = []

        # 僅針對需要重傳的媒體（Meta CDN 圖片、HEIC、需重傳的影片）進行並發下載；公開永久直連 CDN 直接使用原網址
        resolved_media: list[tuple[str, bool, str | None, discord.File | None, int]] = []
        if media_queue:
            sem = asyncio.Semaphore(5)
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as media_session:
                async def _resolve_one(m_url: str, m_name: str, m_is_video: bool):
                    if not m_is_video and not self._needs_reupload_image(m_url):
                        return m_url, False, m_url, None, 0
                    if m_is_video and self._can_direct_embed_video(m_url):
                        return m_url, True, m_url, None, 0
                    async with sem:
                        try:
                            m_file, m_size = await self._download_media_for_gallery(
                                m_url,
                                filename=m_name,
                                max_bytes=max_upload_bytes,
                                session=media_session,
                            )
                        except TypeError:
                            # 相容測試中未宣告 session 參數的 mock
                            m_file, m_size = await self._download_media_for_gallery(
                                m_url,
                                filename=m_name,
                                max_bytes=max_upload_bytes,
                            )
                        item_url = f"attachment://{m_file.filename}" if m_file is not None else None
                        return m_url, m_is_video, item_url, m_file, m_size

                resolved_media = list(
                    await asyncio.gather(*(_resolve_one(u, fn, is_v) for u, fn, is_v in media_queue))
                )

        media_spoiler = bool(spoiler or getattr(post, "is_spoiler_media", False))
        for media_url, is_video, item_url, media_file, size in resolved_media:
            if item_url is None:
                if is_video:
                    overflow_videos.append(media_url)
                continue

            item = (item_url, media_spoiler)
            file_increment = 1 if media_file is not None else 0
            # 優先放入主卡片（最多 10 個媒體、最多 10 檔且不超過伺服器上傳上限）
            if (
                not overflow_gallery_groups
                and len(primary_gallery_items) < 10
                and len(post_files) + file_increment <= 10
                and post_bytes + size <= max_upload_bytes
            ):
                if media_file is not None:
                    post_files.append(media_file)
                    post_bytes += size
                primary_gallery_items.append(item)
            else:
                if (
                    not overflow_gallery_groups
                    or len(overflow_gallery_groups[-1][2]) >= 10
                    or len(overflow_gallery_groups[-1][0]) + file_increment > 10
                    or overflow_gallery_groups[-1][1] + size > max_upload_bytes
                ):
                    new_files = [media_file] if media_file is not None else []
                    overflow_gallery_groups.append((new_files, size, [item]))
                else:
                    g_files, g_bytes, g_items = overflow_gallery_groups[-1]
                    if media_file is not None:
                        g_files.append(media_file)
                    g_items.append(item)
                    overflow_gallery_groups[-1] = (g_files, g_bytes + size, g_items)

        if primary_gallery_items:
            gallery = discord.ui.MediaGallery()
            for item_url, item_spoiler in primary_gallery_items:
                gallery.add_item(item_url, spoiler=item_spoiler)
            container.add_item(gallery)

        for g_files, g_bytes, g_items in overflow_gallery_groups:
            extra_c = discord.ui.Container(color=SECONDARY_CARD_COLOR if is_secondary else accent_color)
            extra_g = discord.ui.MediaGallery()
            for item_url, item_spoiler in g_items:
                extra_g.add_item(item_url, spoiler=item_spoiler)
            extra_c.add_item(extra_g)
            extra_containers.append((extra_c, g_files, g_bytes, 0))

        # 3. 文字附件（Threads Snippet Attachment；完整顯示，超過單則字數上限時自動分段）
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

                chunk_limit = COMPONENTS_V2_TEXT_LIMIT - 160 - spoiler_overhead
                chunks = self._split_text_for_cards(raw_text, chunk_limit)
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
                        att_container = discord.ui.Container(color=SECONDARY_CARD_COLOR)
                        att_container.add_text(c_text)
                        extra_containers.append((att_container, [], 0, len(c_text)))

        # 4. 底部來源圖示與時間戳（主卡片與拆分的額外卡片皆加上，確保各平台多張卡片底部一致）
        footer_line = (
            await self._build_footer_line(source_name, icon_url, emoji_name, post.created_at)
            if include_footer
            else ""
        )
        if footer_line:
            post_chars += len(footer_line)
            container.add_text(footer_line)

        if footer_line and extra_containers:
            updated_extra: list[tuple[discord.ui.Container, list[discord.File], int, int]] = []
            for extra_c, extra_files, extra_bytes, extra_chars in extra_containers:
                extra_c.add_text(footer_line)
                updated_extra.append((extra_c, extra_files, extra_bytes, extra_chars + len(footer_line)))
            extra_containers = updated_extra

        containers = [(container, post_files, post_bytes, post_chars), *extra_containers]
        return containers, overflow_videos

    async def _send_weverse_media(self, ctx, post, spoiler):
        """Send ordered Weverse media, preserving gaps when a video fails."""
        from urllib.parse import urlsplit
        limit = min(self._get_upload_limit_bytes(ctx), 8 * 1024 * 1024)
        groups, _ = await self._build_post_containers(
            post, spoiler=spoiler, file_prefix='main', max_upload_bytes=limit, include_footer=False)
        first = groups[0][0]
        source_name, icon_url, emoji_name, _ = self._resolve_post_source(post)
        footer_line = await self._build_footer_line(source_name, icon_url, emoji_name, post.created_at) or None
        pending, files, total = [], [], 0
        cards, component_count = [], 0
        sent = False
        first_card = True
        video_index = 0

        def count_components(component):
            return (1 + sum(count_components(child) for child in component.get('components', []))
                    + (count_components(component['accessory']) if component.get('accessory') else 0))

        async def send_message():
            nonlocal cards, files, total, component_count, sent
            if not cards:
                return
            view = discord.ui.DesignerView(store=False, timeout=None)
            for card in cards:
                view.add_item(card)
            try:
                kwargs = {'view': view}
                if files:
                    kwargs['files'] = files
                if sent:
                    kwargs['allowed_mentions'] = discord.AllowedMentions.none()
                    await ctx.channel.send(**kwargs)
                else:
                    await ctx.followup.send(**kwargs)
            finally:
                for file in files:
                    file.close()
                    file.fp.close()
                files, total = [], 0
            cards, component_count, sent = [], 0, True

        async def flush(notice=False, force=False):
            nonlocal pending, cards, component_count, first_card, total
            if not pending and not notice and not force:
                return
            container = first if first_card else discord.ui.Container(color=0x0AD4BA)
            if pending:
                gallery = discord.ui.MediaGallery()
                for item in pending:
                    gallery.add_item(item, spoiler=spoiler)
                container.add_item(gallery)
            if notice:
                text = 'Video unavailable or exceeds upload limit; view it on Weverse.'
                container.add_text(f'||{text}||' if spoiler else text)
            if footer_line:
                container.add_text(footer_line)
            card_count = count_components(container.to_component_dict())
            if cards and component_count + card_count > 40:
                # Files for the pending card must accompany that card, not the
                # message being sent. Transfer ownership across the boundary.
                pending_files = [f for f in files if f'attachment://{f.filename}' in pending]
                for file in pending_files:
                    files.remove(file)
                pending_bytes = sum(f.fp.getbuffer().nbytes for f in pending_files)
                try:
                    await send_message()
                except BaseException:
                    for file in pending_files:
                        file.close()
                        file.fp.close()
                    raise
                files.extend(pending_files)
                total = pending_bytes
            cards.append(container)
            component_count += card_count
            pending = []
            first_card = False

        try:
            for attachment in post.weverse_attachments:
                if not isinstance(attachment, dict):
                    continue
                data = attachment.get('data')
                if attachment.get('type') == 'photo' and isinstance(data, dict):
                    url = data.get('url')
                    if not isinstance(url, str) or any(c.isspace() or c in '<>()\\\\' for c in url):
                        continue
                    try:
                        parsed = urlsplit(url)
                    except ValueError:
                        continue
                    if parsed.scheme != 'https' or parsed.netloc != 'phinf.wevpstatic.net':
                        continue
                    if len(pending) == 10:
                        await flush()
                    pending.append(url)
                elif attachment.get('type') == 'video':
                    buffer = io.BytesIO()
                    try:
                        ok = await asyncio.to_thread(post.weverse_download, post.weverse_api, data, buffer, limit)
                        size = buffer.getbuffer().nbytes
                        ok = ok and 0 < size <= limit
                    except Exception:
                        ok = False
                    if not ok:
                        buffer.close()
                        await flush()
                        await flush(notice=True)
                        continue
                    try:
                        if len(pending) == 10:
                            await flush()
                        if len(files) >= 10 or total + size > limit:
                            await flush()
                            await send_message()
                        buffer.seek(0)
                        file = discord.File(buffer, filename=f'weverse_{video_index}.mp4', spoiler=spoiler)
                    except BaseException:
                        buffer.close()
                        raise
                    video_index += 1
                    files.append(file)
                    total += size
                    pending.append(f'attachment://{file.filename}')
            await flush(force=first_card)
            await send_message()
        finally:
            for file in files:
                file.close()
                file.fp.close()

    async def _send_preview(
        self,
        ctx,
        social_post,
        spoiler: bool = False,
        quoted_post=None,
        fallback_url_on_overflow: str | None = None,
    ):
        """使用 Discord Components V2 發送預覽訊息（支援全平台、圖片與影片直接嵌入卡片內）"""
        if hasattr(social_post, 'weverse_attachments') and quoted_post is None:
            await self._send_weverse_media(ctx, social_post, spoiler)
            return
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
            groups, overflow_videos = await self._build_post_containers(
                post,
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

        if overflow_video_entries and fallback_url_on_overflow:
            for _, c_files, _, _ in all_container_groups:
                for file in c_files:
                    try:
                        file.close()
                        if getattr(file, "fp", None):
                            file.fp.close()
                    except Exception:
                        pass
            use_spoiler = bool(spoiler or getattr(social_post, "is_spoiler_media", False))
            await ctx.followup.send(f"||{fallback_url_on_overflow}||" if use_spoiler else fallback_url_on_overflow)
            return

        # 依單則訊息限制（4000 字元、10 檔案、伺服器上傳上限）合併成最少的 Components V2 訊息
        batch_containers: list[discord.ui.Container] = []
        batch_files: list[discord.File] = []
        batch_bytes = 0
        batch_chars = 0
        sent = False
        channel = getattr(ctx, "channel", None)

        async def _send_message(**kwargs):
            nonlocal sent
            if sent and channel is not None:
                kwargs.setdefault("allowed_mentions", discord.AllowedMentions.none())
                await channel.send(**kwargs)
            else:
                await ctx.followup.send(**kwargs)
            sent = True

        async def _flush_view():
            nonlocal batch_containers, batch_files, batch_bytes, batch_chars
            if not batch_containers:
                return
            view = discord.ui.DesignerView(store=False, timeout=None)
            for c in batch_containers:
                view.add_item(c)
            if batch_files:
                await _send_message(view=view, files=batch_files)
            else:
                await _send_message(view=view)
            batch_containers = []
            batch_files = []
            batch_bytes = 0
            batch_chars = 0

        weverse_only = len(ordered_entries) == 1 and self._resolve_post_source(social_post)[0] == "Weverse"
        for container, c_files, c_bytes, c_chars in all_container_groups:
            if batch_containers and (
                weverse_only
                or len(batch_files) + len(c_files) > 10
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
            if spoiler or getattr(post, "is_spoiler_media", False):
                url_to_send = f"||{url_to_send}||"
            await _send_message(content=url_to_send)

        # 附加外部連結
        for post, _, _ in ordered_entries:
            if post.links:
                for link in post.links:
                    link_to_send = shorten_url(link) if len(link) > 100 else link
                    if spoiler:
                        link_to_send = f"||{link_to_send}||"
                    await _send_message(content=link_to_send)
