import datetime as dt
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

import agent
import domestic_cups
from cup_cutoff import observed_final
from media import rfef_highlight
from standings_chart import export_tables


class DomesticCupTests(unittest.TestCase):
    def test_detection_and_coverage(self):
        self.assertTrue(set(domestic_cups.NAMES) <= set(agent.LEAGUES))
        self.assertEqual(len(domestic_cups.NAMES), 11)
        self.assertEqual(set(slug[:3] for slug in domestic_cups.NAMES), {'ger', 'esp', 'ita', 'eng', 'fra'})

    def test_round_of_16_shootout_and_first_leg(self):
        sides = [{'team': {'displayName': 'Bayern'}, 'winner': True, 'shootoutScore': 4},
                 {'team': {'displayName': 'Hertha'}, 'winner': False, 'shootoutScore': 3}]
        e = {'season': {'slug': 'round-of-16'}}
        c = {'status': {'type': {'name': 'STATUS_FINAL_PEN'}}}
        outcome = domestic_cups.outcome('ger.dfb_pokal', e, c, sides)
        self.assertIn('Bayern 晋级', outcome['impact'])
        self.assertIn('4–3', outcome['decision'])
        self.assertEqual(outcome['standings'], [])
        self.assertIn('夺冠', domestic_cups.outcome('ger.super_cup', e, c, sides)['impact'])
        e['season']['slug'] = 'semifinals'
        self.assertIn('总比分', domestic_cups.outcome('esp.copa_del_rey', e, c, sides)['impact'])

    def test_penalties_cannot_end_at_end_of_regulation(self):
        c = {'status': {'type': {'name': 'STATUS_FINAL_PEN'}}}
        summary = {'keyEvents': [{'type': {'type': 'end-regular-time'}, 'wallclock': '2026-12-01T23:58:00Z'}]}
        self.assertIsNone(domestic_cups.terminal_time(summary, c))
        summary['keyEvents'].append({'type': {'type': 'end-shootout'}, 'wallclock': '2026-12-02T00:35:00Z'})
        self.assertEqual(domestic_cups.terminal_time(summary, c), dt.datetime(2026,12,2,0,35,tzinfo=dt.timezone.utc))

    def test_cups_do_not_generate_missing_table_error(self):
        report = {'matches': [{'slug': 'ger.dfb_pokal', 'league': '德国杯'}], 'errors': []}
        fetch = Mock(side_effect=AssertionError('standings requested for cup'))
        with TemporaryDirectory() as root:
            self.assertEqual(export_tables(report, Path(root), fetch, 'https://example.com', Path(root)), [])
        self.assertEqual(report['errors'], [])
        fetch.assert_not_called()

    def test_observation_requires_a_completed_score_before_cutoff(self):
        start, cutoff = agent.window(dt.date(2026, 12, 1))
        sides = [{'homeAway': 'away', 'score': '1'}, {'homeAway': 'home', 'score': '6'}]
        event = {'id': '9', 'date': '2026-12-01T20:00:00Z', 'competitions': [
            {'competitors': sides, 'status': {'type': {'completed': True}}}]}
        before = cutoff - dt.timedelta(seconds=1)
        record = observed_final(event, 'ger.dfb_pokal', before, start, cutoff)
        self.assertEqual(record['score'], ['6', '1'])
        self.assertIsNone(observed_final(event, 'ger.dfb_pokal', cutoff, start, cutoff))
        with TemporaryDirectory() as tmp, patch.object(domestic_cups, 'CUTOFF_ROOT', Path(tmp)):
            import json
            Path(tmp, '2026-12-01.json').write_text(json.dumps({'9': record}))
            with patch('media.league_highlights', return_value=[]) as discover:
                self.assertEqual(agent.recover_completion('ger.dfb_pokal', event, {}, start, cutoff)[0], before)
                discover.assert_not_called()
        event['competitions'][0]['status']['type']['completed'] = False
        self.assertIsNone(observed_final(event, 'ger.dfb_pokal', before, start, cutoff))

    def test_retry_reuses_completion_already_verified_in_a_saved_report(self):
        import json
        sides = [{'homeAway': 'home', 'score': '2', 'team': {'displayName': 'Ceuta'}},
                 {'homeAway': 'away', 'score': '1', 'team': {'displayName': 'Cádiz'}}]
        event = {'id': '7', 'date': '2026-12-02T19:00:00Z', 'competitions': [
            {'competitors': sides, 'status': {'type': {'completed': True}}}]}
        proof = {'kind': 'confirmed_by', 'at': '2026-12-02T21:52:08+00:00',
                 'source': 'https://www.youtube.com/watch?v=abcdefghijk'}
        saved = {'matches': [{'id': '7', 'score': '2–1', 'kickoff': '2026-12-02T11:00:00-08:00',
                              'finished': '2026-12-02T13:52:08-08:00', 'completion_evidence': proof}]}
        with TemporaryDirectory() as reports, TemporaryDirectory() as cutoffs, \
                patch.object(agent, 'REPORT_ROOT', Path(reports)), \
                patch.object(domestic_cups, 'CUTOFF_ROOT', Path(cutoffs)), \
                patch('media.league_highlights', return_value=[]) as discover:
            Path(reports, '2026-12-02.json').write_text(json.dumps(saved))
            same_day = agent.window(dt.date(2026, 12, 2))
            when, evidence = agent.recover_completion('esp.copa_del_rey', event, {}, *same_day)
            self.assertEqual(when, agent.instant(proof['at']))
            self.assertEqual(evidence['source'], proof['source'])
            next_day = agent.window(dt.date(2026, 12, 3))
            when, _ = agent.recover_completion('esp.copa_del_rey', event, {}, *next_day)
            self.assertLess(when, next_day[0])
            discover.assert_not_called()
            sides[0]['score'] = '3'
            with patch('fixture_recap.match_recap', return_value=None), patch('broadcast_sources.ard_fixture', return_value=None), patch('broadcast_sources.bbc_fixture', return_value=None):
                self.assertEqual(agent.recover_completion('esp.copa_del_rey', event, {}, *same_day), (None, {}))

    def test_unproven_finish_only_blocks_editions_it_could_belong_to(self):
        sides = [{'homeAway': 'home', 'score': '0', 'team': {'displayName': 'Leverkusen'}},
                 {'homeAway': 'away', 'score': '1', 'team': {'displayName': 'Leipzig'}}]
        event = {'id': '5', 'name': 'RB Leipzig at Bayer Leverkusen', 'date': '2026-12-02T17:00:00Z',
                 'competitions': [{'competitors': sides, 'status': {'type': {'completed': True}}}]}
        with patch('agent.get_json', return_value={}), \
                patch('agent.recover_completion', return_value=(None, {})):
            with self.assertRaises(ValueError):
                agent.make_match('ger.dfb_pokal', event, *agent.window(dt.date(2026, 12, 2)), {})
            self.assertIsNone(agent.make_match('ger.dfb_pokal', event, *agent.window(dt.date(2026, 12, 3)), {}))
            event['date'] = '2026-12-02T21:00:00Z'
            with self.assertRaises(ValueError):
                agent.make_match('ger.dfb_pokal', event, *agent.window(dt.date(2026, 12, 3)), {})

    def test_federation_table_requires_dated_fixture_link_and_official_video(self):
        import json
        kickoff = agent.instant('2026-12-01T20:00:00Z')
        match_title = lambda title: all(t in title for t in ('Europa', 'Rayo'))
        row = ('<tr><td>1 de diciembre</td><td>CE Europa 4-4 Rayo Vallecano</td>'
               '<td><a href="https://youtu.be/abcdefghijk">Pincha aquí</a></td></tr>')
        meta = {'type': 'video', 'author_url': 'https://www.youtube.com/@RFEFutbol',
                'title': 'Resumen Copa del Rey CE Europa - Rayo Vallecano'}
        for example, author, expected in [(row, meta['author_url'], True), (row, 'fan', False),
                (row.replace('1 de', '11 de'), meta['author_url'], False),
                (row.replace('Rayo', 'Eibar'), meta['author_url'], False),
                (row.replace('href=', 'title='), meta['author_url'], False)]:
            with patch('media.rfef_round_tables', return_value=[('https://rfef.es/es/noticias/copa', example)]):
                fetch = Mock(return_value=json.dumps({**meta, 'author_url': author}))
                self.assertEqual(bool(rfef_highlight(kickoff, match_title, fetch)), expected)
