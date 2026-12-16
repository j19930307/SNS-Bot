import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import discord
import requests
import weverse_crawler
from commands.subscription_commands import setup_subscription_commands
from test_weverse_validation import response


class WeverseSearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cache = patch.object(weverse_crawler, '_signing_key', None)
        cache.start()
        self.addCleanup(cache.stop)

    def pages(self, result):
        return [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                response(200, text='bt=o(()=>Qe(()=>"key"'), result]

    async def test_search_uses_signed_api_and_returns_names_and_ids(self):
        with patch('requests.get', side_effect=self.pages(response(200, {'data': [
                {'communityId': 33, 'communityName': 'STAYC'}]}))) as get:
            result = await weverse_crawler.search_communities('STAYC')
        self.assertEqual(result, [('STAYC', '33')])
        url = urlparse(get.call_args_list[-1].args[0])
        self.assertEqual(url.path, '/wev-web/wevweb/community/v1.0/search')
        params = parse_qs(url.query)
        self.assertEqual(params['keyword'], ['STAYC'])
        self.assertEqual(params['pageNo'], ['1'])
        self.assertEqual(params['limit'], ['25'])
        self.assertEqual(params['fields'], ['communityId,communityName'])
        self.assertIn('wmd', params)
        self.assertIn('wmsgpad', params)

    async def test_blank_keyword_avoids_network(self):
        with patch('requests.get') as get:
            self.assertEqual(await weverse_crawler.search_communities('  '), [])
            get.assert_not_called()

    async def test_malformed_entries_are_skipped_and_results_limited(self):
        entries = [None, {}, {'communityId': True, 'communityName': 'bad'},
                   {'communityId': '../1', 'communityName': 'bad'},
                   {'communityId': 1, 'communityName': ''},
                   {'communityId': 2, 'communityName': 'x' * 101}]
        entries += [{'communityId': i, 'communityName': f'artist {i}'} for i in range(30)]
        with patch('requests.get', side_effect=self.pages(response(200, {'data': entries}))):
            result = await weverse_crawler.search_communities('artist')
        self.assertEqual(len(result), 25)
        self.assertEqual(result[0], ('artist 0', '0'))

    async def test_bad_response_and_network_failures_return_empty(self):
        for replies in (self.pages(response(200, {'data': {}})),
                        self.pages(response(500, {})),
                        [requests.ConnectionError('offline')],
                        self.pages(response(200, None))):
            with self.subTest(replies=replies), patch.object(weverse_crawler, '_signing_key', None), patch('requests.get', side_effect=replies):
                self.assertEqual(await weverse_crawler.search_communities('x'), [])

    async def test_search_runs_off_event_loop(self):
        event_thread = __import__('threading').get_ident()
        threads = []
        def get(*args, **kwargs):
            threads.append(__import__('threading').get_ident())
            return self.pages(response(200, {'data': []}))[len(threads)-1]
        with patch('requests.get', side_effect=get):
            await weverse_crawler.search_communities('x')
        self.assertTrue(threads)
        self.assertTrue(all(thread != event_thread for thread in threads))


class WeverseAutocompleteTests(unittest.IsolatedAsyncioTestCase):
    async def test_registered_autocomplete_returns_visible_name_and_id(self):
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace())
        command = next(c for c in bot.pending_application_commands if c.name == 'weverse_subscribe')
        option = command.options[0]
        self.assertIsNotNone(option.autocomplete)
        with patch('commands.subscription_commands.weverse_search_communities',
                   new=AsyncMock(return_value=[('STAYC', '33')])) as search:
            choices = await option.autocomplete(SimpleNamespace(value='STAYC'))
        search.assert_awaited_once_with('STAYC')
        self.assertEqual([(c.name, c.value) for c in choices], [('STAYC', '["33","STAYC"]')])
        context = SimpleNamespace(channel=SimpleNamespace(id=101), defer=AsyncMock(),
                                  followup=SimpleNamespace(send=AsyncMock()))
        document = SimpleNamespace(create=AsyncMock())
        async def empty_stream():
            if False:
                yield None
        query = SimpleNamespace(stream=empty_stream)
        collection = SimpleNamespace(document=lambda key: document, where=lambda **kwargs: query)
        database = SimpleNamespace(collection=lambda name: collection)
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace(_db=database))
        command = next(c for c in bot.pending_application_commands if c.name == 'weverse_subscribe')
        with patch('commands.subscription_commands.weverse_community_exists', new=AsyncMock(return_value=True)) as validate, \
             patch('commands.subscription_commands.weverse_search_communities', new=AsyncMock(return_value=[('STAYC', '33')])):
            await command.callback(context, choices[0].value)
        context.defer.assert_awaited_once()
        validate.assert_awaited_once_with('33')
        self.assertEqual(document.create.await_args.args[0]['community_id'], '33')

    async def test_slow_search_is_bounded(self):
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace())
        command = next(c for c in bot.pending_application_commands if c.name == 'weverse_subscribe')
        async def slow(value):
            await asyncio.sleep(4)
            return [('late', '1')]
        with patch('commands.subscription_commands.weverse_search_communities', new=slow):
            result = await asyncio.wait_for(command.options[0].autocomplete(SimpleNamespace(value='x')), 3)
        self.assertEqual(result, [])

    async def test_autocomplete_failure_returns_empty(self):
        bot = discord.Bot()
        setup_subscription_commands(bot, SimpleNamespace())
        command = next(c for c in bot.pending_application_commands if c.name == 'weverse_subscribe')
        with patch('commands.subscription_commands.weverse_search_communities',
                   new=AsyncMock(side_effect=RuntimeError('offline'))):
            self.assertEqual(await command.options[0].autocomplete(SimpleNamespace(value='x')), [])
