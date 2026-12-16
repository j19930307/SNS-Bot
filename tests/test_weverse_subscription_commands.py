import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from commands.subscription_commands import setup_subscription_commands, weverse_document_id


class MemoryDocument:
    def __init__(self, store, key):
        self.store, self.key = store, key

    async def create(self, data):
        if self.key in self.store:
            raise AlreadyExists('exists')
        self.store[self.key] = dict(data)

    async def delete(self):
        self.store.pop(self.key, None)

    @property
    def reference(self):
        return self

    def to_dict(self):
        return self.store[self.key].copy()


class MemoryCollection:
    def __init__(self):
        self.store = {}
        self.field = self.value = None

    def document(self, key):
        return MemoryDocument(self.store, key)

    def where(self, *args, **kwargs):
        filt = kwargs['filter']
        query = MemoryCollection()
        query.store = self.store
        query.field, query.value = filt.field_path, filt.value
        return query

    async def stream(self):
        for key, data in list(self.store.items()):
            if data[self.field] == self.value:
                yield MemoryDocument(self.store, key)


class WeverseRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_weverse_commands_are_registered(self):
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace())
        names = {command.name for command in bot.pending_application_commands}
        self.assertIn('weverse_subscribe', names)
        self.assertIn('weverse_unsubscribe', names)


class WeverseCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        validator = patch('commands.subscription_commands.weverse_community_exists', new_callable=AsyncMock, return_value=True)
        validator.start()
        self.addCleanup(validator.stop)
        search = patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(side_effect=lambda keyword: [(keyword, {'STAYC': '33', 'OTHER': '44', 'MISSING': '99999999999999999999'}.get(keyword, '0'))]))
        search.start()
        self.addCleanup(search.stop)
        self.collection = MemoryCollection()
        db = SimpleNamespace(collection=self.get_collection)
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace(_db=db))
        self.commands = {command.name: command for command in bot.pending_application_commands}

    def get_collection(self, name):
        self.assertEqual(name, 'Weverse')
        return self.collection

    def context(self, channel):
        return SimpleNamespace(channel=SimpleNamespace(id=channel), defer=AsyncMock(),
                               followup=SimpleNamespace(send=AsyncMock()), respond=AsyncMock())

    async def invoke(self, name, ctx, value):
        await self.commands[name].callback(ctx, value)

    async def test_readable_id_and_name_are_stored(self):
        ctx = self.context(101)
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('QWER', '164')])):
            await self.invoke('weverse_subscribe', ctx, '["164","QWER"]')
        self.assertEqual(self.collection.store['QWER']['artist_name'], 'QWER')

    async def test_selected_qwer_shows_name_and_stores_id(self):
        ctx = self.context(101)
        option = self.commands['weverse_subscribe'].options[0]
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('QWER', '164')])):
            choices = await option.autocomplete(SimpleNamespace(value='QWER'))
            await self.invoke('weverse_subscribe', ctx, choices[0].value)
        self.assertEqual(self.collection.store['QWER']['community_id'], '164')
        self.assertIn('QWER', ctx.followup.send.await_args.args[0])

    async def test_plain_values_and_forged_pair_are_rejected(self):
        ctx = self.context(101)
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('QWER', '164')])):
            for value in ('164', 'QWER', '["999","QWER"]'):
                await self.invoke('weverse_subscribe', ctx, value)
                self.assertIn('選擇', ctx.followup.send.await_args.args[0])
        self.assertEqual(self.collection.store, {})

    async def test_shortened_forged_name_is_rejected(self):
        ctx = self.context(101)
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('QWER', '164')])):
            await self.invoke('weverse_subscribe', ctx, '["164","Q"]')
        self.assertEqual(self.collection.store, {})
        self.assertIn('選擇', ctx.followup.send.await_args.args[0])

    async def test_long_name_choice_round_trips_within_discord_limit(self):
        name = '藝' * 100
        ctx = self.context(101)
        option = self.commands['weverse_subscribe'].options[0]
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[(name, '164')])):
            choices = await option.autocomplete(SimpleNamespace(value='藝'))
            self.assertLessEqual(len(choices[0].value), 100)
            await self.invoke('weverse_subscribe', ctx, choices[0].value)
        self.assertIn(name, ctx.followup.send.await_args.args[0])
        self.assertIn(name, self.collection.store)

    async def test_failed_search_never_writes(self):
        ctx = self.context(101)
        for result in ([], None):
            with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=result)):
                await self.invoke('weverse_subscribe', ctx, '["164","QWER"]')
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(side_effect=RuntimeError('secret'))):
            await self.invoke('weverse_subscribe', ctx, '["164","QWER"]')
        self.assertEqual(self.collection.store, {})
        self.assertNotIn('secret', ctx.followup.send.await_args.args[0])

    async def test_nonexistent_community_is_not_subscribed(self):
        ctx = self.context(101)
        with patch('commands.subscription_commands.weverse_community_exists', new=AsyncMock(return_value=False), create=True):
            await self.invoke('weverse_subscribe', ctx, '["99999999999999999999","MISSING"]')
        self.assertEqual(self.collection.store, {})
        self.assertIn('不存在', ctx.followup.send.await_args.args[0])

    async def test_validation_failure_does_not_subscribe_and_requests_retry(self):
        ctx = self.context(101)
        with patch('commands.subscription_commands.weverse_community_exists', new=AsyncMock(side_effect=RuntimeError('offline')), create=True):
            await self.invoke('weverse_subscribe', ctx, '["33","STAYC"]')
        self.assertEqual(self.collection.store, {})
        self.assertIn('再試', ctx.followup.send.await_args.args[0])

    async def test_create_contract(self):
        ctx = self.context(101)
        await self.invoke('weverse_subscribe', ctx, '["33","STAYC"]')
        self.assertEqual(self.collection.store, {'STAYC': {
            'artist_name': 'STAYC', 'community_id': '33', 'discord_channel_id': '101',
            'subscribed_at': firestore.SERVER_TIMESTAMP, 'cursor_ms': None, 'cursor_ids': []}})

    async def test_duplicate_preserves_cursor_and_channels_are_global(self):
        first, second = self.context(101), self.context(202)
        await self.invoke('weverse_subscribe', first, '["33","STAYC"]')
        self.collection.store['STAYC']['cursor_ms'] = 123
        self.collection.store['STAYC']['cursor_ids'] = ['post']
        await self.invoke('weverse_subscribe', first, '["33","STAYC"]')
        await self.invoke('weverse_subscribe', second, '["33","STAYC"]')
        self.assertEqual(self.collection.store['STAYC']['cursor_ms'], 123)
        self.assertEqual(self.collection.store['STAYC']['cursor_ids'], ['post'])
        self.assertEqual(list(self.collection.store), ['STAYC'])
        self.assertIn('已訂閱', second.followup.send.await_args.args[0])
        self.assertIn('已訂閱', first.followup.send.await_args.args[0])
        self.assertIn('STAYC', first.followup.send.await_args.args[0])

    async def test_unsubscribe_is_scoped_to_channel(self):
        first, second = self.context(101), self.context(202)
        await self.invoke('weverse_subscribe', first, '["33","STAYC"]')
        await self.invoke('weverse_subscribe', second, '["33","STAYC"]')
        await self.invoke('weverse_unsubscribe', second, 'STAYC')
        self.assertIn('STAYC', self.collection.store)
        await self.invoke('weverse_unsubscribe', first, 'STAYC')
        self.assertNotIn('STAYC', self.collection.store)

    async def test_invalid_ids_are_rejected_without_writing(self):
        ctx = self.context(101)
        for value in ('abc', '../33', '３３', '', '-1'):
            await self.invoke('weverse_subscribe', ctx, value)
        self.assertEqual(self.collection.store, {})
        self.assertGreaterEqual(ctx.followup.send.await_count, 5)

    async def test_autocomplete_only_lists_current_channel(self):
        first, second = self.context(101), self.context(202)
        await self.invoke('weverse_subscribe', first, '["33","STAYC"]')
        await self.invoke('weverse_subscribe', second, '["44","OTHER"]')
        option = self.commands['weverse_unsubscribe'].options[0]
        self.assertIsNotNone(option.autocomplete)
        ctx = SimpleNamespace(interaction=SimpleNamespace(channel=SimpleNamespace(id=101)), value='')
        result = await option.autocomplete(ctx)
        self.assertEqual([choice.value for choice in result], ['STAYC'])

    async def test_rename_does_not_create_duplicate_or_reset_cursor(self):
        ctx = self.context(101)
        await self.invoke('weverse_subscribe', ctx, '["33","STAYC"]')
        self.collection.store['STAYC']['cursor_ms'] = 123
        with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('NEW', '33')])):
            await self.invoke('weverse_subscribe', self.context(202), '["33","NEW"]')
        self.assertEqual(list(self.collection.store), ['STAYC'])
        self.assertEqual(self.collection.store['STAYC']['cursor_ms'], 123)

    async def test_autocomplete_searches_artist_name_case_insensitively(self):
        await self.invoke('weverse_subscribe', self.context(101), '["33","STAYC"]')
        option = self.commands['weverse_unsubscribe'].options[0]
        choices = await option.autocomplete(SimpleNamespace(interaction=SimpleNamespace(channel=SimpleNamespace(id=101)), value='tay'))
        self.assertEqual([(choice.name, choice.value) for choice in choices], [('STAYC', 'STAYC')])

    async def test_same_name_different_communities_are_rejected(self):
        ctx = self.context(101)
        for community in ('33', '44'):
            with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('SAME', community)])):
                await self.invoke('weverse_subscribe', ctx, f'["{community}","SAME"]')
        self.assertEqual(set(self.collection.store), {'SAME'})
        self.assertEqual(self.collection.store['SAME']['community_id'], '33')
        self.assertIn('衝突', ctx.followup.send.await_args.args[0])

    async def test_slash_sanitization_collision_is_rejected(self):
        ctx = self.context(101)
        for name, community in [('A/B', '33'), ('A_B', '44')]:
            with patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[(name, community)])):
                await self.invoke('weverse_subscribe', ctx, f'["{community}","{name}"]')
        self.assertEqual(self.collection.store['A_B']['artist_name'], 'A/B')
        self.assertIn('衝突', ctx.followup.send.await_args.args[0])

    async def test_ambiguous_long_names_are_never_unsubscribed(self):
        prefix = 'X' * 100
        for suffix, community in [('a', '33'), ('b', '44')]:
            name = prefix + suffix
            self.collection.store[name] = {'artist_name': name, 'community_id': community, 'discord_channel_id': '101'}
        ctx = self.context(101)
        await self.invoke('weverse_unsubscribe', ctx, prefix)
        self.assertEqual(len(self.collection.store), 2)
        self.assertIn('衝突', ctx.followup.send.await_args.args[0])

    async def test_unsubscribe_escapes_artist_name(self):
        self.collection.store['@everyone **X**'] = {'artist_name': '@everyone **X**', 'community_id': '33', 'discord_channel_id': '101'}
        ctx = self.context(101)
        await self.invoke('weverse_unsubscribe', ctx, '@everyone **X**')
        self.assertIn(r'\*\*X\*\*', ctx.followup.send.await_args.args[0])
        self.assertEqual(ctx.followup.send.await_args.kwargs['allowed_mentions'].everyone, False)

    def test_document_id_sanitizes_slash_and_limits_utf8(self):
        identifier = weverse_document_id('藝' * 1000 + '/x')
        self.assertLessEqual(len(identifier.encode('utf-8')), 1500)
        self.assertNotIn('/', identifier)
        self.assertEqual(weverse_document_id('A/B'), 'A_B')
        for name in ('', '.', '..', '__reserved__'):
            self.assertNotIn(weverse_document_id(name), ('', '.', '..', '__reserved__'))
