import datetime as dt
import unittest
from unittest.mock import Mock
from pathlib import Path
from tempfile import TemporaryDirectory

import agent
import domestic_cups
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
