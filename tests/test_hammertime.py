import datetime
import unittest
from unittest.mock import AsyncMock

import pytz

from commands.utility_commands import _generate_hammertime


class HammertimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_supported_formats_show_labelled_copyable_timestamps(self):
        expected = int(pytz.timezone('Asia/Taipei').localize(
            datetime.datetime(2026, 12, 25, 19, 30)
        ).timestamp())
        for value in ('2026/12/25 19:30', '2026-12-25 19:30',
                      '2026/12/25 19:30:00', ' 2026-12-25 19:30 '):
            with self.subTest(value=value):
                ctx = AsyncMock()
                await _generate_hammertime(ctx, value)
                kwargs = ctx.send_response.await_args.kwargs
                self.assertTrue(kwargs['ephemeral'])
                embeds = kwargs['embeds']
                self.assertEqual(len(embeds), 3)
                for embed, label, style in zip(embeds, ('完整日期時間', '簡短日期時間', '相對時間'), ('F', 'f', 'R')):
                    self.assertIn(label, embed.description)
                    self.assertIn(f'<t:{expected}:{style}>', embed.title)
                    self.assertIn(f'```\n<t:{expected}:{style}>\n```', embed.description)

    async def test_date_only_defaults_to_midnight_in_taipei(self):
        ctx = AsyncMock()
        await _generate_hammertime(ctx, '2026-12-25')
        expected = int(pytz.timezone('Asia/Taipei').localize(datetime.datetime(2026, 12, 25)).timestamp())
        self.assertIn(f'<t:{expected}:F>', ctx.send_response.await_args.kwargs['embeds'][0].title)

    async def test_invalid_input_provides_example(self):
        for value in ('2026/12/25 trailing', '2026/02/30 19:30', '2026/12/25 25:00', '2026/12/25 19:30:00extra', '2026-12/25', ''):
            with self.subTest(value=value):
                ctx = AsyncMock()
                await _generate_hammertime(ctx, value)
                kwargs = ctx.send_response.await_args.kwargs
                self.assertTrue(kwargs['ephemeral'])
                self.assertIn('時間格式錯誤', kwargs['content'])
                self.assertIn('2026/12/25 19:30', kwargs['content'])
                self.assertIn('台灣時間', kwargs['content'])
