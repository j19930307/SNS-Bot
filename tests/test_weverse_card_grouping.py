import unittest
from types import SimpleNamespace
from unittest.mock import patch

import weverse_crawler
from services.preview_service import PreviewService


class Recorder:
    def __init__(self, events, kind, fail=False):
        self.events, self.kind, self.fail = events, kind, fail

    async def send(self, **kwargs):
        self.events.append((self.kind, kwargs['view'].to_components(), list(kwargs.get('files', [])), kwargs))
        if self.fail:
            raise RuntimeError('send failed')


class CardGroupingTests(unittest.IsolatedAsyncioTestCase):
    async def send_post(self, attachments, download=None, fail_channel=False, fail_followup=False, spoiler=False):
        events = []
        ctx = SimpleNamespace(followup=Recorder(events, 'followup', fail_followup),
                              channel=Recorder(events, 'channel', fail_channel), guild=None)
        class API:
            def fetch_post(self, post_id):
                return {'author': {'profileName': 'Artist'}, 'plainBody': 'body', 'orderedAttachments': attachments}
        with patch.object(weverse_crawler, '_load_weverse_client', return_value=(API, download)):
            post = await weverse_crawler.fetch_data('https://weverse.io/stayc/artist/4-123')
        try:
            await PreviewService(None)._send_preview(ctx, post, spoiler=spoiler)
        except RuntimeError:
            if not (fail_channel or fail_followup):
                raise
        return events

    @staticmethod
    def photos(n):
        return [{'type': 'photo', 'data': {'url': f'https://phinf.wevpstatic.net/{i}.jpg'}} for i in range(n)]

    async def test_seventeen_and_twenty_one_photos_share_one_message(self):
        for n, sizes in [(17, [10, 7]), (21, [10, 10, 1])]:
            with self.subTest(n=n):
                events = await self.send_post(self.photos(n), spoiler=True)
                self.assertEqual(len(events), 1)
                cards = events[0][1]
                galleries = [next(c for c in card['components'] if c['type'] == 12) for card in cards]
                self.assertEqual([len(g['items']) for g in galleries], sizes)
                self.assertEqual([i['media']['url'] for g in galleries for i in g['items']],
                                 [a['data']['url'] for a in self.photos(n)])
                self.assertTrue(all(i['spoiler'] for g in galleries for i in g['items']))
                self.assertEqual(sum('Artist' in str(card) for card in cards), 1)
                self.assertTrue(all('Weverse' in card['components'][-1]['content'] for card in cards))

    async def test_mixed_video_and_notice_preserve_order_in_one_message(self):
        def download(api, data, file, limit):
            if data.get('bad'): return False
            file.write(b'video')
            return True
        attachments = self.photos(11) + [{'type': 'video', 'data': {}}, {'type': 'video', 'data': {'bad': True}}] + self.photos(1)
        events = await self.send_post(attachments, download, spoiler=True)
        self.assertEqual(len(events), 1)
        rendered = str(events[0][1])
        self.assertLess(rendered.index('10.jpg'), rendered.index('attachment://'))
        self.assertLess(rendered.index('attachment://'), rendered.index('Video unavailable'))
        self.assertLess(rendered.index('Video unavailable'), rendered.rindex('0.jpg'))
        self.assertTrue(events[0][2][0].fp.closed)

    async def test_component_limit_splits_messages_and_uses_channel(self):
        events = await self.send_post(self.photos(200))
        self.assertGreater(len(events), 1)
        self.assertEqual([e[0] for e in events], ['followup'] + ['channel'] * (len(events) - 1))
        def count(x):
            return sum(1 + count(c.get('components', [])) for c in x)
        self.assertTrue(all(count(e[1]) <= 40 for e in events))
        urls = [i['media']['url'] for e in events for card in e[1] for c in card['components'] if c['type'] == 12 for i in c['items']]
        self.assertEqual(urls, [a['data']['url'] for a in self.photos(200)])
        self.assertTrue(all('reference' not in e[3] for e in events))
        self.assertTrue(all(e[3]['allowed_mentions'].to_dict() == {'parse': []} for e in events[1:]))

    async def test_file_count_splits_at_ten_and_closes_files(self):
        def download(api, data, file, limit):
            file.write(b'video')
            return True
        events = await self.send_post([{'type': 'video', 'data': {}}] * 11, download)
        self.assertEqual([e[0] for e in events], ['followup', 'channel'])
        self.assertEqual([len(e[2]) for e in events], [10, 1])
        self.assertTrue(all(f.fp.closed for e in events for f in e[2]))

    async def test_failure_closes_all_queued_files(self):
        def download(api, data, file, limit):
            file.write(b'video')
            return True
        attachments = self.photos(11) + [{'type': 'video', 'data': {}}]
        events = await self.send_post(attachments, download, fail_followup=True)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(events[0][2]), 1)
        self.assertTrue(events[0][2][0].fp.closed)
