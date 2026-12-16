import io
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import weverse_crawler
from services.preview_service import PreviewService


class SharedWeversePreviewTests(unittest.IsolatedAsyncioTestCase):
    def test_loader_uses_actual_shared_client(self):
        from sns_core.clients.weverse import WeverseAPI, download_video
        self.assertEqual(weverse_crawler._load_weverse_client(), (WeverseAPI, download_video))

    async def test_fetch_uses_shared_client_and_maps_order_and_timestamp(self):
        payload = {'author': {'profileName': '🐰 Sieun', 'profileImageUrl': ''}, 'plainBody': 'hello',
                   'publishedAt': 1700000000123, 'orderedAttachments': [
                       {'type': 'photo', 'data': {'url': 'https://phinf.wevpstatic.net/1.jpg'}},
                       {'type': 'video', 'data': {'videoId': '4-5'}},
                   ]}
        class API:
            def fetch_post(self, post_id):
                self.post_id = post_id
                return payload
        api = API()
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(lambda: api, None)):
            post = await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')
        self.assertEqual(api.post_id, '4-123')
        self.assertEqual(post.created_at.timestamp(), 1700000000.123)
        self.assertEqual([x['type'] for x in post.weverse_attachments], ['photo', 'video'])

    async def test_shared_path_sends_twenty_one_photos_in_three_ordered_batches(self):
        class Followup:
            def __init__(self): self.calls = []
            async def send(self, **kwargs): self.calls.append(kwargs['view'].to_components())
        sender = Followup()
        ctx = SimpleNamespace(followup=sender, channel=sender, guild=None)
        urls = [f'https://phinf.wevpstatic.net/{i}.jpg' for i in range(21)]
        class API:
            def fetch_post(self, post_id):
                return {'orderedAttachments': [{'type': 'photo', 'data': {'url': u}} for u in urls]}
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(API, None)):
            post = await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')
            await PreviewService(bot=None)._send_preview(ctx, post)
        self.assertEqual(len(ctx.followup.calls), 1)
        cards = ctx.followup.calls[0]
        galleries = [next(c for c in card['components'] if c['type'] == 12) for card in cards]
        self.assertEqual([len(g['items']) for g in galleries], [10, 10, 1])
        self.assertEqual([x['media']['url'] for g in galleries for x in g['items']], urls)
        for card in cards:
            components = card['components']
            self.assertEqual(components[-1]['type'], 10)
            self.assertIn('Weverse', components[-1]['content'])
            self.assertEqual(components[-2]['type'], 12)

    async def test_video_batches_respect_eight_mib_and_preserve_order(self):
        class Followup:
            def __init__(self): self.calls = []
            async def send(self, **kwargs):
                self.calls.append((str(kwargs['view'].to_components()),
                                   [f.fp.getbuffer().nbytes for f in kwargs.get('files', [])]))
        sender = Followup()
        ctx = SimpleNamespace(followup=sender, channel=sender, guild=None)
        payload = {'author': {'profileName': '🐰 Sieun'}, 'plainBody': 'hello',
                   'orderedAttachments': [{'type': 'video', 'data': {'n': i}} for i in range(3)]}
        class API:
            def fetch_post(self, post_id): return payload
        def download(api, data, file, limit):
            file.write(bytes([data['n']]) * (4 * 1024 * 1024))
            return True
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(API, download)):
            post = await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')
            await PreviewService(bot=None)._send_preview(ctx, post)
        self.assertEqual([sizes for _, sizes in ctx.followup.calls], [[4194304, 4194304], [4194304]])
        self.assertIn('🐰 [Sieun]', ctx.followup.calls[0][0])
        self.assertNotIn('Sieun', ctx.followup.calls[1][0])

    async def test_failed_video_is_reported_before_following_photo(self):
        class Followup:
            def __init__(self): self.calls = []
            async def send(self, **kwargs): self.calls.append(kwargs)
        sender = Followup()
        ctx = SimpleNamespace(followup=sender, channel=sender, guild=None)
        payload = {'author': {'profileName': '🐰 Sieun'}, 'plainBody': 'hello', 'publishedAt': 1700000000000,
                   'orderedAttachments': [{'type': 'photo', 'data': {'url': 'https://phinf.wevpstatic.net/1.jpg'}},
                                          {'type': 'video', 'data': {}},
                                          {'type': 'photo', 'data': {'url': 'https://phinf.wevpstatic.net/2.jpg'}}]}
        class API:
            def fetch_post(self, post_id): return payload
        def download(api, data, file, limit): return False
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(API, download)):
            post = await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')
            await PreviewService(bot=None)._send_preview(ctx, post, spoiler=True)
        self.assertEqual(len(ctx.followup.calls), 1)
        rendered = [str(card) for card in ctx.followup.calls[0]['view'].to_components()]
        self.assertEqual(len(rendered), 3)
        self.assertIn('1.jpg', rendered[0])
        self.assertIn('Video unavailable', rendered[1])
        self.assertIn('2.jpg', rendered[2])
        self.assertIn('<t:1700000000:s>', rendered[0])
        self.assertNotIn('Sieun', rendered[2])
        self.assertIn("'spoiler': True", rendered[0])
