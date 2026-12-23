import unittest
from unittest.mock import AsyncMock, patch

from commands.chart_commands import _handle_melon_chart
from melon_chart import top100


def song(rank):
    return {'CURRANK': rank, 'RANKTYPE': 'UP' if rank == 1 else 'NONE',
            'RANKGAP': 3, 'SONGNAME': f'Song {rank:03}',
            'ARTISTLIST': [{'ARTISTNAME': f'Artist {rank:03}'}]}


class MelonChartDisplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_chart_is_sent_in_order_within_discord_limits(self):
        ctx = AsyncMock()
        with patch('commands.chart_commands.top100', new=AsyncMock(return_value=('Melon TOP100 20261222 14', [song(i) for i in range(1, 101)]))):
            await _handle_melon_chart(ctx, 'TOP100')
        calls = ctx.followup.send.await_args_list
        containers = [component for call in calls for component in call.kwargs['view'].to_components()]
        descriptions = '\n'.join(item['content'] for container in containers for item in container['components'])
        self.assertEqual(len(containers), 2)
        self.assertEqual(descriptions.count('Song '), 100)
        self.assertLess(descriptions.index('Song 001'), descriptions.index('Song 100'))
        self.assertIn('Artist 001', descriptions)
        self.assertIn('▲ 3', descriptions)
        self.assertNotIn('```', descriptions)
        self.assertIn('1–50', descriptions)
        self.assertIn('51–100', descriptions)
        for call in calls:
            components = call.kwargs['view'].to_components()
            self.assertLessEqual(sum(len(item['content']) for container in components for item in container['components']), 3900)

    async def test_no_results_shows_empty_message(self):
        ctx = AsyncMock()
        with patch('commands.chart_commands.top100', new=AsyncMock(return_value=('Melon TOP100', []))):
            await _handle_melon_chart(ctx, 'TOP100')
        self.assertIn('沒有', ctx.followup.send.await_args.args[0])

    async def test_fetch_returns_song_data_without_preformatting(self):
        response = {'response': {'RANKDAY': '20261222', 'RANKHOUR': '14', 'SONGLIST': [song(1)]}}
        with patch('melon_chart.requests.get') as get, patch.dict('os.environ', {'MELON_TOP100_CHART_URL': 'https://example.com'}):
            import json
            get.return_value.text = json.dumps(response)
            title, songs = await top100()
        self.assertEqual(title, 'Melon TOP100 20261222 14')
        self.assertEqual(songs, [song(1)])
