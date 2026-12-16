import unittest
from unittest.mock import patch

import weverse_crawler
from test_weverse_validation import response


class SigningCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cache = patch.object(weverse_crawler, '_signing_key', None)
        cache.start()
        self.addCleanup(cache.stop)

    async def test_rejected_key_is_refreshed_once(self):
        replies = [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                   response(200, text='bt=o(()=>Qe(()=>"old"'),
                   response(403),
                   response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/new.js'),
                   response(200, text='bt=o(()=>Qe(()=>"new"'),
                   response(200, {'data': [{'communityId': 33, 'communityName': 'STAYC'}]}),
                   response(200, {'data': []})]
        with patch('requests.get', side_effect=replies) as get:
            result = await weverse_crawler.search_communities('STAYC')
            await weverse_crawler.search_communities('x')
        self.assertEqual(result, [('STAYC', '33')])
        self.assertEqual(get.call_count, 7)

    async def test_repeated_auth_failure_stops_after_one_refresh(self):
        replies = [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                   response(200, text='bt=o(()=>Qe(()=>"old"'), response(403),
                   response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/new.js'),
                   response(200, text='bt=o(()=>Qe(()=>"new"'), response(403)]
        with patch('requests.get', side_effect=replies) as get:
            self.assertEqual(await weverse_crawler.search_communities('x'), [])
        self.assertEqual(get.call_count, 6)

    async def test_warmup_populates_cache(self):
        replies = [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                   response(200, text='bt=o(()=>Qe(()=>"key"'), response(200, {'data': []})]
        with patch('requests.get', side_effect=replies) as get:
            await weverse_crawler.warm_signing_config()
            await weverse_crawler.search_communities('x')
        self.assertEqual(get.call_count, 3)

    async def test_two_searches_reuse_signing_configuration(self):
        replies = [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                   response(200, text='bt=o(()=>Qe(()=>"key"'),
                   response(200, {'data': [{'communityId': 33, 'communityName': 'STAYC'}]}),
                   response(200, {'data': [{'communityId': 33, 'communityName': 'STAYC'}]})]
        with patch('requests.get', side_effect=replies) as get:
            first = await weverse_crawler.search_communities('STAY')
            second = await weverse_crawler.search_communities('STAYC')
        self.assertEqual(first, [('STAYC', '33')])
        self.assertEqual(second, [('STAYC', '33')])
        self.assertEqual(get.call_count, 4)
