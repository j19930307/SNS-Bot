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

    @bot.slash_command(description="時間戳指示符")
    async def hammertime(
            ctx,
            time: Option(str, "請輸入時間 (格式：年/月/日 時:分:秒)", required=True)
    ):
        await _generate_hammertime(ctx, time)


# ── 內部輔助函式 ────────────────────────────────────────────────────────────


async def _generate_hammertime(ctx, input_time: str):
    """產生 Discord 時間戳格式的回覆"""
    pattern = r'(\d{4})/(\d{1,2})/(\d{1,2}) ?(\d{1,2})?:?(\d{1,2})?:?(\d{1,2})?'
    match = re.match(pattern, input_time)

    if not match:
        await ctx.send_response(content="時間格式錯誤", ephemeral=True)
        return

    try:
        year = int(match.group(1))
        month = int(match.group(2))
        day = int(match.group(3))
        hour = int(match.group(4)) if match.group(4) else 0
        minute = int(match.group(5)) if match.group(5) else 0
        second = int(match.group(6)) if match.group(6) else 0

        tz = pytz.timezone('Asia/Taipei')
        dt = tz.localize(datetime.datetime(year, month, day, hour, minute, second))
        timestamp = str(int(dt.timestamp()))

        # 產生三種常用的 Discord 時間戳格式
        timestamp_formats = [
            (f"<t:{timestamp}:F>", f"\\<t:{timestamp}:F\\>"),  # 完整日期時間
            (f"<t:{timestamp}:f>", f"\\<t:{timestamp}:f\\>"),  # 簡短日期時間
            (f"<t:{timestamp}:R>", f"\\<t:{timestamp}:R\\>"),  # 相對時間
        ]

        embeds = [
            Embed(title=display, description=code)
            for display, code in timestamp_formats
        ]

        await ctx.send_response(embeds=embeds, ephemeral=True)

    except ValueError:
        await ctx.send_response(content="時間格式錯誤", ephemeral=True)
