"""
訂閱相關指令模組
包含 B.stage 和 YouTube 的訂閱/取消訂閱功能
"""
import asyncio
import json
import re

import discord
from discord import Option, OptionChoice
from discord.utils import basic_autocomplete
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from google.api_core.exceptions import AlreadyExists
from sns_core import SocialPlatform
from sns_core.clients import FirestoreSubscriptionStore

import berriz_crawler
import youtube_crawler
from weverse_crawler import community_exists as weverse_community_exists
from weverse_crawler import search_communities as weverse_search_communities


def weverse_document_id(artist_name):
    name = artist_name.replace('/', '_')
    name = ''.join(c for c in name if ord(c) >= 32 and ord(c) != 127)
    name = name.encode('utf-8')[:1500].decode('utf-8', 'ignore')
    if not name or name in ('.', '..') or re.fullmatch(r'__.*__', name):
        name = 'artist'
    return name


def setup_subscription_commands(bot: discord.Bot, firebase):
    """設定訂閱相關指令"""

    def valid_community_id(value):
        return bool(value) and value.isascii() and value.isdecimal() and len(value) <= 100

    def selection_value(name, community_id):
        prefix = name
        while prefix:
            value = json.dumps([community_id, prefix], ensure_ascii=False, separators=(',', ':'))
            if len(value) <= 100:
                return value
            prefix = prefix[:-1]
        return None

    async def search_weverse_artists(ctx):
        try:
            results = await asyncio.wait_for(weverse_search_communities(ctx.value), timeout=2.5)
            choices = []
            for name, community_id in results[:25]:
                if not isinstance(name, str) or not name.strip() or not isinstance(community_id, str) or not valid_community_id(community_id):
                    continue
                value = selection_value(name, community_id)
                if value:
                    choices.append(OptionChoice(name=name[:100], value=value))
            return choices
        except (asyncio.TimeoutError, RuntimeError, TypeError, ValueError):
            return []

    @bot.slash_command(description="訂閱 Weverse 社群通知")
    async def weverse_subscribe(ctx, community_id: Option(str, "搜尋藝人並從清單選擇", required=True,
                                                         autocomplete=search_weverse_artists)):
        await ctx.defer()
        try:
            if not isinstance(community_id, str) or len(community_id) > 100:
                raise ValueError
            submitted_value = community_id
            selected = json.loads(community_id)
            if (not isinstance(selected, list) or len(selected) != 2
                    or not all(isinstance(part, str) for part in selected)):
                raise ValueError
            community_id, prefix = selected
            if not valid_community_id(community_id) or not prefix.strip():
                raise ValueError
        except (ValueError, TypeError):
            await ctx.followup.send("請搜尋藝人並從清單選擇")
            return
        try:
            results = await asyncio.wait_for(weverse_search_communities(prefix), timeout=2.5)
            matches = [name for name, cid in results if cid == community_id and isinstance(name, str)
                       and selection_value(name, cid) == submitted_value]
            if len(matches) != 1:
                await ctx.followup.send("無法確認藝人，請重新搜尋並從清單選擇")
                return
            artist_name = matches[0]
            exists = await weverse_community_exists(community_id)
        except (asyncio.TimeoutError, RuntimeError, TypeError, ValueError):
            await ctx.followup.send("無法驗證 Weverse 社群，請稍後再試")
            return
        if not exists:
            await ctx.followup.send("Weverse 社群不存在")
            return
        channel_id = str(ctx.channel.id)
        collection = firebase._db.collection("Weverse")
        query = collection.where(filter=FieldFilter("community_id", "==", community_id))
        async for existing in query.stream():
            if existing.to_dict().get("community_id") == community_id:
                await ctx.followup.send(f"{discord.utils.escape_markdown(artist_name)} 已訂閱過", allowed_mentions=discord.AllowedMentions.none())
                return
        doc = collection.document(weverse_document_id(artist_name))
        try:
            await doc.create({"artist_name": artist_name, "community_id": community_id, "discord_channel_id": channel_id,
                              "subscribed_at": firestore.SERVER_TIMESTAMP, "cursor_ms": None,
                              "cursor_ids": []})
        except AlreadyExists:
            await ctx.followup.send(f"{discord.utils.escape_markdown(artist_name)} 名稱衝突或已訂閱，無法新增", allowed_mentions=discord.AllowedMentions.none())
            return
        await ctx.followup.send(f"{discord.utils.escape_markdown(artist_name)} 訂閱成功", allowed_mentions=discord.AllowedMentions.none())

    async def weverse_autocomplete(ctx):
        channel_id = str(ctx.interaction.channel.id)
        query = firebase._db.collection("Weverse").where(
            filter=FieldFilter("discord_channel_id", "==", channel_id))
        choices = []
        async for doc in query.stream():
            data = doc.to_dict()
            artist_name = data.get("artist_name")
            if isinstance(artist_name, str) and ctx.value.casefold() in artist_name.casefold():
                choices.append(OptionChoice(name=artist_name[:100], value=artist_name[:100]))
                if len(choices) == 25:
                    break
        return choices

    @bot.slash_command(description="取消訂閱 Weverse 社群通知")
    async def weverse_unsubscribe(ctx, artist_name: Option(str, "選擇要取消訂閱的藝人", required=True,
                                                           autocomplete=weverse_autocomplete)):
        await ctx.defer()
        if not isinstance(artist_name, str) or not artist_name:
            await ctx.followup.send("請選擇要取消訂閱的藝人")
            return
        channel_id = str(ctx.channel.id)
        query = firebase._db.collection("Weverse").where(
            filter=FieldFilter("discord_channel_id", "==", channel_id))
        matches = []
        async for doc in query.stream():
            data = doc.to_dict()
            name = data.get("artist_name")
            if isinstance(name, str) and name[:100] == artist_name:
                matches.append((doc, name))
        if len(matches) != 1:
            await ctx.followup.send("找不到訂閱或藝人名稱衝突，請聯絡管理員")
            return
        doc, artist_name = matches[0]
        await doc.reference.delete()
        await ctx.followup.send(f"{discord.utils.escape_markdown(artist_name)} 已取消訂閱", allowed_mentions=discord.AllowedMentions.none())

    # B.stage 相關指令
    bstage_type = [SocialPlatform.BSTAGE.value, SocialPlatform.MNET_PLUS.value]

    @bot.slash_command(description="訂閱 B.stage 帳號通知")
    async def bstage_subscribe(
            ctx,
            option: Option(str, description="請選擇訂閱平台", choices=bstage_type, required=True),
            account: Option(str,
                            "請輸入訂閱帳號，例如 https://h1key.bstage.in，帳號則為 h1key；https://artist.mnetplus.world/main/stg/izna 帳號則為 izna",
                            required=True)
    ):
        if option == SocialPlatform.BSTAGE.value:
            await _add_bstage_account(ctx, firebase, SocialPlatform.BSTAGE, account.strip())
        elif option == SocialPlatform.MNET_PLUS.value:
            await _add_bstage_account(ctx, firebase, SocialPlatform.MNET_PLUS, account.strip())

    async def _get_subscribed_list_by_platform(ctx: discord.AutocompleteContext):
        """取得 B.stage or Mnet Plus 訂閱清單（自動完成用）"""
        platform_value = ctx.options.get("option")
        if not platform_value:
            return []

        try:
            platform = SocialPlatform(platform_value)
        except ValueError:
            return []

        tuple_list = await firebase.get_subscribed_list_from_discord_id(platform, str(ctx.interaction.channel.id))
        return [OptionChoice(name=username, value=id) for (username, id) in tuple_list]

    @bot.slash_command(description="取消訂閱 B.stage 帳號通知")
    async def bstage_unsubscribe(
            ctx,
            option: Option(str, description="請選擇訂閱平台", choices=bstage_type, required=True),
            value: discord.Option(str, "選擇要取消訂閱的帳號",
                                  autocomplete=_get_subscribed_list_by_platform)
    ):
        try:
            platform = SocialPlatform(option)
        except ValueError:
            await ctx.respond("不支援的平台", ephemeral=True)
            return

        await _remove_account(ctx, firebase, platform, value.strip())

    # YouTube 相關指令
    @bot.slash_command(description="訂閱 YouTube 頻道影片通知")
    async def youtube_subscribe(
            ctx,
            account: Option(str, "請輸入要訂閱頻道的帳號代碼。例如網址為 https://www.youtube.com/@STAYC，代碼則為 STAYC",
                            required=True)
    ):
        await _add_youtube_account(ctx, firebase, account.strip())

    async def _get_youtube_subscribed_list(ctx: discord.AutocompleteContext):
        """取得 YouTube 訂閱清單（自動完成用）"""
        channel_list = await firebase.get_youtube_subscribed_list_from_discord_id(str(ctx.interaction.channel.id))
        return [OptionChoice(name=id, value=id) for id in channel_list]

    @bot.slash_command(description="取消訂閱 YouTube 頻道影片通知")
    async def youtube_unsubscribe(
            ctx,
            value: discord.Option(str, "選擇要取消訂閱頻道的帳號",
                                  autocomplete=basic_autocomplete(_get_youtube_subscribed_list))
    ):
        await _remove_account(ctx, firebase, SocialPlatform.YOUTUBE, value)

    @bot.slash_command(description="訂閱 Berriz 帳號貼文通知")
    async def berriz_subscribe(ctx, account: Option(str, "請輸入要訂閱頻道的帳號代碼。", required=True)):
        await _add_berriz_account(ctx=ctx, firebase=firebase, account=account.strip().lower())

    async def _get_berriz_subscribed_list(ctx: discord.AutocompleteContext):
        """取得 Berriz 訂閱清單（自動完成用）"""
        id_list = await firebase.get_berriz_subscribed_list(str(ctx.interaction.channel.id))
        return [OptionChoice(name=id, value=id) for id in id_list]

    @bot.slash_command(description="取消訂閱 Berriz 帳號貼文通知")
    async def berriz_unsubscribe(
            ctx, value: discord.Option(str, "選擇要取消訂閱的帳號",
                                       autocomplete=basic_autocomplete(_get_berriz_subscribed_list))
    ):
        await _remove_account(ctx, firebase, SocialPlatform.BERRIZ, value)


async def _add_bstage_account(ctx, firebase, sns_type: SocialPlatform, account: str):
    """新增 B.stage 帳號訂閱"""
    await ctx.defer()
    if await firebase.is_account_exists(sns_type, account):
        await ctx.followup.send(f"{account} 已訂閱過")
    else:
        await firebase.add_account(
            sns_type,
            account_id=account,
            username=account,
            discord_channel_id=str(ctx.channel.id),
            updated_at=firestore.SERVER_TIMESTAMP
        )
        await ctx.followup.send(f"{account} 訂閱成功")


async def _add_youtube_account(ctx, firebase, handle: str):
    """新增 YouTube 頻道訂閱"""
    await ctx.defer()
    if await firebase.is_account_exists(SocialPlatform.YOUTUBE, handle):
        await ctx.followup.send(f"{handle} 已訂閱過")
    else:
        channel_info = youtube_crawler.get_channel_info(handle)
        if channel_info is None:
            await ctx.followup.send("頻道不存在")
            return

        channel_id, channel_name = channel_info
        existing_channels = await firebase.get_documents(SocialPlatform.YOUTUBE)
        if any(doc.id == channel_id or doc.to_dict().get("youtube_channel_id") == channel_id
               for doc in existing_channels):
            await ctx.followup.send(f"{channel_name} 已訂閱過")
            return

        # 取得最新影片資訊
        videos_id = youtube_crawler.get_latest_videos(handle)
        shorts_id = youtube_crawler.get_latest_shorts(handle)
        streams_id = youtube_crawler.get_latest_streams(handle)

        latest_video_id = videos_id[0] if len(videos_id) > 0 else ""
        latest_short_id = shorts_id[0] if len(shorts_id) > 0 else ""
        latest_stream_id = streams_id[0] if len(streams_id) > 0 else ""

        latest_video_published_at = youtube_crawler.get_video_published_at(video_id=latest_video_id)
        latest_short_published_at = youtube_crawler.get_video_published_at(video_id=latest_short_id)
        latest_stream_published_at = youtube_crawler.get_video_published_at(video_id=latest_stream_id)

        await firebase.add_youtube_account(
            handle=channel_id,
            channel_name=channel_name,
            discord_channel_id=str(ctx.channel.id),
            latest_video_id=latest_video_id,
            latest_video_published_at=latest_video_published_at,
            latest_short_id=latest_short_id,
            latest_short_published_at=latest_short_published_at,
            latest_stream_id=latest_stream_id,
            latest_stream_published_at=latest_stream_published_at
        )
        await ctx.followup.send(f"{channel_name} 訂閱成功")


async def _remove_account(ctx, firebase, sns_type: SocialPlatform, id):
    """移除帳號訂閱"""
    await ctx.defer()
    await firebase.delete_account(sns_type, id)
    await ctx.followup.send("取消訂閱成功")


async def _add_berriz_account(ctx, firebase: FirestoreSubscriptionStore, account: str):
    """新增 Berriz 帳號訂閱"""
    await ctx.defer()
    if await firebase.is_account_exists(SocialPlatform.BERRIZ, account):
        await ctx.followup.send(f"{account} 已訂閱過")
    else:
        community_id = berriz_crawler.get_community_id(account)
        board_id = berriz_crawler.get_board_id(community_id)
        if community_id and board_id:
            await firebase.add_berriz_account(username=account, community_id=community_id, board_id=board_id,
                                        discord_channel_id=str(ctx.channel.id), updated_at=firestore.SERVER_TIMESTAMP
                                        )
            await ctx.followup.send(f"{account} 訂閱成功")
        else:
            await ctx.followup.send(f"帳號不存在")
