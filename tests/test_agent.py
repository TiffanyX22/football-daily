import datetime as dt
import unittest
from unittest.mock import patch
import agent


class AgentTests(unittest.TestCase):
    def test_dst_windows_follow_calendar_not_24_hours(self):
        start, end = agent.window(dt.date(2026, 11, 1))
        self.assertEqual((end.astimezone(agent.UTC) - start.astimezone(agent.UTC)).total_seconds(), 25 * 3600)
        start, end = agent.window(dt.date(2026, 3, 8))
        self.assertEqual((end.astimezone(agent.UTC) - start.astimezone(agent.UTC)).total_seconds(), 23 * 3600)
        self.assertEqual((start.hour, end.hour), (16, 16))

    def test_ignores_unrelated_news_photos(self):
        summary = {'article': {'gameId': 'other', 'type': 'Recap', 'images': [{'url': 'https://x/photo/test.jpg'}]}}
        with patch.object(agent, 'valid_photo') as check:
            self.assertEqual(agent.photos(summary, 'our-match'), [])
            check.assert_not_called()

    def test_latest_terminal_event_wins(self):
        summary = {'keyEvents': [
            {'type': {'type': 'end-regular-time'}, 'wallclock': '2026-11-23T22:00Z'},
            {'type': {'type': 'end-extra-time'}, 'wallclock': '2026-11-23T22:40Z'}]}
        self.assertEqual(agent.final_time(summary).hour, 22)
        self.assertEqual(agent.final_time(summary).minute, 40)

    def test_no_terminal_time_is_not_guessed(self):
        self.assertIsNone(agent.final_time({'keyEvents': []}))

    def test_html_is_escaped(self):
        self.assertEqual(agent.esc('<script>'), '&lt;script&gt;')

    def test_independent_source_flags_missing_match(self):
        fixture = '''<tr><th><h2>Premier League</h2></th></tr>
        <tr><td class="finished"></td><td class="team homeTeam">Brentford</td>
        <td class="score"><em>4</em>-<em>0</em></td><td class="team awayTeam">Everton</td></tr>'''
        with patch.object(agent, 'fetch', return_value=fixture):
            audit = agent.reconcile(dt.date(2026, 11, 23), [], ['eng.1'])
        self.assertEqual(audit['expected'], 1)
        self.assertEqual(len(audit['findings']), 1)

    def test_score_conflict_is_not_silent(self):
        fixture = '''<tr><th><h2>Premier League</h2></th></tr>
        <tr><td class="finished"></td><td class="team homeTeam">Brentford</td>
        <td class="score"><em>4</em>-<em>0</em></td><td class="team awayTeam">Everton</td></tr>'''
        with patch.object(agent, 'fetch', return_value=fixture):
            audit = agent.reconcile(dt.date(2026, 11, 23), [{'slug': 'eng.1', 'home': 'Brentford', 'away': 'Everton', 'score': '3–0'}], ['eng.1'])
        self.assertIn('比分冲突', audit['findings'][0])

    def test_provider_short_names_are_checked_against_both_opponents(self):
        rows = ('<tr><th><h2>Premier League</h2></th></tr>'
                '<tr><td class="finished"></td><td class="team homeTeam">Forest</td>'
                '<td class="score"><em>3</em>-<em>2</em></td><td class="team awayTeam">Chelsea</td></tr>')
        match = {'slug': 'eng.1', 'home': 'Nottingham Forest', 'away': 'Chelsea', 'score': '3–2',
                 'team_aliases': {'home': ['Forest']}}
        with patch.object(agent, 'fetch', return_value=rows):
            audit = agent.reconcile(dt.date(2026, 11, 27), [match], ['eng.1'])
            self.assertEqual(audit['findings'], [])
            match['away'] = 'Arsenal'
            self.assertTrue(agent.reconcile(dt.date(2026, 11, 27), [match], ['eng.1'])['findings'])

    def test_nov27_scoreboard_aliases(self):
        for short, official in [("B M'gladbach", 'Borussia Mönchengladbach'), ('Nottm Forest', 'Nottingham Forest')]:
            self.assertEqual(agent.normalized(short), agent.normalized(official))

    def test_retry_recovers_previously_missing_match_and_preserves_snapshot_on_partial_refetch(self):
        day = dt.date(2026, 11, 27)
        window = agent.window(day)
        old = {'id': '1', 'slug': 'eng.1', 'kickoff': '2026-11-27T10:00:00-08:00', 'score': '3–2',
               'standings': ['saved at cutoff'], 'photos': [{'url': 'old-photo'}], 'highlights': []}
        missing = dict(old, id='2', slug='ger.1')
        report = {'matches': [old], 'errors': ['primary scoreboard temporarily unavailable']}
        clean_audit = {'findings': [], 'scope': 'all domestic leagues'}
        with patch('agent.reconcile', return_value=clean_audit) as audit, \
             patch('agent.collect_matches', return_value=([missing], [], [])):
            changed = agent.refresh_data(report, day, *window, {}, agent.LEAGUES)
        self.assertEqual(changed, {'2'})
        self.assertEqual({m['id'] for m in report['matches']}, {'1', '2'})
        self.assertEqual(report['errors'], ['主源尚未重新确认已保存比赛：1'])
        self.assertEqual(audit.call_args.args[2], agent.LEAGUES)
        new = dict(old, photos=[], standings=['later snapshot'])
        with patch('agent.reconcile', return_value=clean_audit), \
             patch('agent.collect_matches', return_value=([missing, new], [], [])):
            agent.refresh_data(report, day, *window, {}, agent.LEAGUES)
        self.assertEqual(report['errors'], [])
        self.assertEqual(new['photos'], old['photos'])
        self.assertEqual(new['standings'], old['standings'])

    def test_provisional_audit_error_is_replaced_only_after_successful_audit(self):
        day = dt.date(2026, 11, 27)
        report = {'matches': [], 'errors': [agent.AUDIT_UNAVAILABLE]}
        with patch('agent.reconcile', side_effect=TimeoutError), patch('agent.collect_matches') as collect:
            agent.refresh_data(report, day, *agent.window(day), {}, agent.LEAGUES)
            self.assertEqual(report['errors'], [agent.AUDIT_UNAVAILABLE])
            collect.assert_not_called()
        with patch('agent.reconcile', return_value={'scope': 'all', 'findings': []}):
            agent.refresh_data(report, day, *agent.window(day), {}, agent.LEAGUES)
        self.assertEqual(report['errors'], [])


if __name__ == '__main__':
    unittest.main()
