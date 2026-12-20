import unittest
from types import SimpleNamespace
from unittest.mock import patch

import discord
import weverse_crawler
from services.preview_service import PreviewService


class Recorder:
    def __init__(self, events, kind, fail=False):
        self.events, self.kind, self.fail = events, kind, fail

    async def send(self, **kwargs):
        self.events.append((self.kind, kwargs, kwargs['view'].to_components(), list(kwargs.get('files', []))))
        if self.fail:
            raise RuntimeError('channel failed')


class WeverseContinuationTests(unittest.IsolatedAsyncioTestCase):
    async def make_post(self, attachments, download=None):
        class API:
            def fetch_post(self, post_id):
                return {'author': {'profileName': 'Artist'}, 'plainBody': '@everyone', 'orderedAttachments': attachments}
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(API, download)):
            return await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')

    async def test_mixed_batches_are_independent_ordered_and_safe(self):
        events = []
        ctx = SimpleNamespace(followup=Recorder(events, 'followup'), channel=Recorder(events, 'channel'), guild=None)
        photos = [{'type': 'photo', 'data': {'url': f'https://phinf.wevpstatic.net/{i}.jpg'}} for i in range(11)]
        def download(api, data, file, limit):
            file.write(b'video')
            return True
        post = await self.make_post(photos + [{'type': 'video', 'data': {}}], download)
        await PreviewService(None)._send_preview(ctx, post, spoiler=True)
        self.assertEqual([event[0] for event in events], ['followup'])
        components = [str(card) for card in events[0][2]]
        self.assertIn('9.jpg', components[0])
        self.assertIn('10.jpg', components[1])
        self.assertIn("'spoiler': True", components[1])
        self.assertTrue(events[0][3][0].fp.closed)

    async def test_continuation_failure_propagates_and_closes_video(self):
        events = []
        class FailOnSecondRecorder(Recorder):
            async def send(self, **kwargs):
                self.events.append((self.kind, kwargs, kwargs['view'].to_components(), list(kwargs.get('files', []))))
                if len(self.events) >= 2:
                    raise RuntimeError('followup failed')
        ctx = SimpleNamespace(followup=FailOnSecondRecorder(events, 'followup'), channel=Recorder(events, 'channel'), guild=None)
        photos = [{'type': 'photo', 'data': {'url': f'https://phinf.wevpstatic.net/{i}.jpg'}} for i in range(10)]
        def download(api, data, file, limit):
            file.write(b'video')
            return True
        post = await self.make_post(photos + [{'type': 'video', 'data': {}}] * 11, download)
        with self.assertRaisesRegex(RuntimeError, 'followup failed'):
            await PreviewService(None)._send_preview(ctx, post)
        self.assertEqual([event[0] for event in events], ['followup', 'followup'])
        self.assertTrue(events[-1][3][0].fp.closed)

    async def test_each_post_starts_with_a_followup(self):
        events = []
        ctx = SimpleNamespace(followup=Recorder(events, 'followup'), channel=Recorder(events, 'channel'), guild=None)
        async def defer(): pass
        ctx.defer = defer
        photos = [{'type': 'photo', 'data': {'url': f'https://phinf.wevpstatic.net/{i}.jpg'}} for i in range(11)]
        post = await self.make_post(photos)
        with patch.object(weverse_crawler, 'fetch_data', return_value=post):
            await PreviewService(None).generate_preview(ctx, 'https://weverse.io/stayc/artist/4-123 https://weverse.io/a/artist/2')
        self.assertEqual([event[0] for event in events], ['followup', 'followup'])
