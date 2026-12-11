"""
訂閱相關指令模組
包含 B.stage 和 YouTube 的訂閱/取消訂閱功能
"""
import discord
from discord import Option, OptionChoice
from discord.utils import basic_autocomplete
from google.cloud import firestore
from sns_core import SocialPlatform
from sns_core.clients import FirestoreSubscriptionStore

import berriz_crawler
import youtube_crawler


def setup_subscription_commands(bot: discord.Bot, firebase):
    """設定訂閱相關指令"""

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
