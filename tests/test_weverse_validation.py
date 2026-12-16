import unittest
from unittest.mock import Mock, patch

import requests
import weverse_crawler


def response(status, body=None, text=''):
    result = Mock(status_code=status, text=text)
    result.json.return_value = body
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


class WeverseValidationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        cache = patch.object(weverse_crawler, '_signing_key', None)
        cache.start()
        self.addCleanup(cache.stop)

    async def check(self, replies):
        with patch('requests.get', side_effect=replies):
            return await weverse_crawler.community_exists('33')

    def pages(self, api_response):
        return [response(200, text='https://cdn-v2pstatic.weverse.io/weverse3/main.js'),
                response(200, text='bt=o(()=>Qe(()=>"key"'), api_response]

    async def test_valid_community_requires_valid_artist_posts(self):
        result = await self.check(self.pages(response(200, {'content': {'artistPosts': {'data': []}}})))
        self.assertIs(result, True)

    async def test_known_missing_community_is_false(self):
        result = await self.check(self.pages(response(404, {'errorCode': 'common_404'})))
        self.assertIs(result, False)

    async def test_other_404_is_indeterminate(self):
        with self.assertRaises(RuntimeError):
            await self.check(self.pages(response(404, {'errorCode': 'other'})))

    async def test_invalid_response_is_indeterminate(self):
        with self.assertRaises(RuntimeError):
            await self.check(self.pages(response(200, {'content': {}})))

    async def test_network_error_is_indeterminate(self):
        with self.assertRaises(RuntimeError):
            await self.check([requests.ConnectionError('offline')])
