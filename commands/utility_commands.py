"""
實用工具指令模組
包含預覽連結、時間戳等功能
"""
import datetime
import re

import pytz
from discord import Option, Embed

from services.preview_service import PreviewService


# ── 指令設定 ────────────────────────────────────────────────────────────────

def setup_utility_commands(bot):
    """設定實用工具指令"""

    preview_service = PreviewService(bot)

    @bot.slash_command(description="輸入網址產生預覽訊息 (支援: X, Weverse, Instagram, Threads, Berriz, B.stage)")
    async def preview(
            ctx,
            link: Option(str, "請輸入連結（支援多個網址）", required=True),
            spoiler: Option(bool, "加上防雷遮罩", default=False)
    ):
        await preview_service.generate_preview(ctx, link, spoiler)

    @bot.slash_command(description="將台灣時間轉換為 Discord 時間戳")
    async def hammertime(
            ctx,
            time: Option(str, "台灣時間，例如 2026/12/25 19:30（秒數可省略）", required=True)
    ):
        await _generate_hammertime(ctx, time)


# ── 內部輔助函式 ────────────────────────────────────────────────────────────


async def _generate_hammertime(ctx, input_time: str):
    """產生 Discord 時間戳格式的回覆"""
    pattern = r'(\d{4})([/\-])(\d{1,2})\2(\d{1,2})(?:\s+(\d{1,2})(?::(\d{1,2})(?::(\d{1,2}))?)?)?'
    match = re.fullmatch(pattern, input_time.strip())
    error = "時間格式錯誤，請輸入台灣時間，例如：2026/12/25 19:30"

    if not match:
        await ctx.send_response(content=error, ephemeral=True)
        return

    try:
        year = int(match.group(1))
        month = int(match.group(3))
        day = int(match.group(4))
        hour = int(match.group(5) or 0)
        minute = int(match.group(6) or 0)
        second = int(match.group(7) or 0)

        tz = pytz.timezone('Asia/Taipei')
        dt = tz.localize(datetime.datetime(year, month, day, hour, minute, second))
        timestamp = str(int(dt.timestamp()))

        timestamp_formats = [('完整日期時間', 'F'), ('簡短日期時間', 'f'), ('相對時間', 'R')]
        embeds = [
            Embed(title=f"<t:{timestamp}:{style}>", description=f"{label}\n```\n<t:{timestamp}:{style}>\n```")
            for label, style in timestamp_formats
        ]

        await ctx.send_response(embeds=embeds, ephemeral=True)

    except ValueError:
        await ctx.send_response(content=error, ephemeral=True)
