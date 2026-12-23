"""
榜單指令模組
處理 Melon 音樂榜單查詢
"""
from discord import AllowedMentions, Option, ui
from discord.utils import escape_markdown, escape_mentions
from melon_chart import top100, hot100, daily, weekly, monthly


def setup_chart_commands(bot):
    """設定榜單指令"""

    chart_type = ["TOP100", "HOT100", "日榜", "周榜", "月榜"]

    @bot.slash_command(description="Melon 榜單")
    async def melon_chart(ctx, option: Option(str, description="請選擇榜單類型", choices=chart_type, required=True)):
        await _handle_melon_chart(ctx, option)


async def _handle_melon_chart(ctx, chart_option: str):
    """處理 Melon 榜單查詢"""
    await ctx.defer()

    chart_handlers = {
        "TOP100": top100,
        "HOT100": hot100,
        "日榜": daily,
        "周榜": weekly,
        "月榜": monthly
    }

    handler = chart_handlers.get(chart_option)
    if handler:
        try:
            title, songs = await handler()
            if not songs:
                await ctx.followup.send("目前沒有可顯示的榜單資料。")
                return

            for view in _build_chart_views(title, songs):
                await ctx.followup.send(view=view, allowed_mentions=AllowedMentions.none())
        except Exception as e:
            await ctx.followup.send(f"取得榜單時發生錯誤: {str(e)}")
    else:
        await ctx.followup.send("請選擇正確的榜單類型")


def _build_chart_views(title, songs):
    """建立適合手機閱讀的 Components V2 榜單。"""
    def safe(value):
        return ' '.join(escape_mentions(escape_markdown(str(value))).splitlines())

    entries = []
    for song in songs:
        rank_type = song.get('RANKTYPE')
        gap = safe(song.get('RANKGAP', ''))
        change = {'UP': f'▲ {gap}', 'DOWN': f'▼ {gap}', 'NONE': '—', 'NEW': 'NEW'}.get(rank_type, '—')
        artists = ', '.join(safe(artist['ARTISTNAME']) for artist in song['ARTISTLIST'])
        rank = safe(song['CURRANK'])
        entries.append((rank, f"**{rank}**　{change}　{safe(song['SONGNAME'])}\n-# {artists}"))

    cards = []
    lines = []
    ranks = []

    def add_card():
        heading = f"**{safe(title)}・{ranks[0]}–{ranks[-1]}**"
        text = heading + '\n' + '\n'.join(lines)
        card = ui.Container(color=0x5C9870)
        card.add_text(text)
        cards.append((card, len(text)))

    for index, (rank, entry) in enumerate(entries):
        if lines and index % 50 == 0:
            add_card()
            lines, ranks = [], []
        chunks = [entry[i:i + 3400] for i in range(0, len(entry), 3400)] or ['']
        for chunk in chunks:
            if lines and len('\n'.join(lines)) + len(chunk) + len(title) + 40 > 3800:
                add_card()
                lines, ranks = [], []
            lines.append(chunk)
            ranks.append(rank)
    if lines:
        add_card()

    views = []
    view = ui.DesignerView(store=False, timeout=None)
    size = 0
    for card, length in cards:
        if view.children and (size + length > 3900 or len(view.children) >= 10):
            views.append(view)
            view = ui.DesignerView(store=False, timeout=None)
            size = 0
        view.add_item(card)
        size += length
    if view.children:
        views.append(view)
    return views