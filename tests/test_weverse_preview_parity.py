import unittest
from types import SimpleNamespace

from sns_core import PostAuthor, SocialPost
from services.preview_service import PreviewService


class WeversePreviewParityTests(unittest.IsolatedAsyncioTestCase):
    async def test_many_photos_are_sent_in_order_in_separate_ten_item_groups(self):
        class Followup:
            def __init__(self):
                self.calls = []

            async def send(self, **kwargs):
                self.calls.append(kwargs)

        ctx = SimpleNamespace(followup=Followup(), guild=None)
        images = [f'https://phinf.wevpstatic.net/{i}.jpg' for i in range(21)]
        post = SocialPost(post_link='https://weverse.io/stayc/artist/1',
                          author=PostAuthor(name='Sieun', url=''), text='hello', images=images)
        await PreviewService(bot=None)._send_preview(ctx, post)
        self.assertEqual(len(ctx.followup.calls), 3)
        galleries = []
        for index, call in enumerate(ctx.followup.calls):
            components = call['view'].to_components()[0]['components']
            galleries.extend(c for c in components if c['type'] == 12)
            if index:
                self.assertNotIn('Sieun', str(components))
        self.assertEqual([len(g['items']) for g in galleries], [10, 10, 1])
        self.assertEqual([item['media']['url'] for g in galleries for item in g['items']], images)
