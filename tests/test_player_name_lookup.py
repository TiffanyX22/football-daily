import copy
import unittest
from unittest.mock import patch
from player_name_lookup import pick, enrich_report


class NameLookupTests(unittest.TestCase):
    def test_only_unique_exact_footballer_with_chinese_is_accepted(self):
        person = {'id': 'Q1', 'labels': {'en': {'value': 'Anthony Gordon'}, 'zh-hans': {'value': '安东尼·戈登'}},
                  'descriptions': {'en': {'value': 'English footballer'}}}
        self.assertEqual(pick('Anthony Gordon', {'Q1': person}), ('安东尼·戈登', 'Q1'))
        self.assertIsNone(pick('A different player', {'Q1': person}))
        other = copy.deepcopy(person)
        other['id'] = 'Q2'
        self.assertIsNone(pick('Anthony Gordon', {'Q1': person, 'Q2': other}))
        person['descriptions']['en']['value'] = 'British actor'
        self.assertIsNone(pick('Anthony Gordon', {'Q1': person}))

    def test_backfill_preserves_scores_numbers_and_english(self):
        report = {'matches': [{'id': '1', 'score': '2–0', 'timeline': [{'player': {
                    'id': '268782', 'name': 'Anthony Gordon', 'number': '10', 'name_zh': ''}}]}]}
        with patch('player_name_lookup.persist'):
            self.assertEqual(enrich_report(report), {'1'})
        player = report['matches'][0]['timeline'][0]['player']
        self.assertEqual(player['name_zh'], '安东尼·戈登')
        self.assertEqual((player['name'], player['number']), ('Anthony Gordon', '10'))
        self.assertEqual(report['matches'][0]['score'], '2–0')

    def test_delivery_rejects_name_placeholders(self):
        from player_name_lookup import require_names
        report = {'matches': [{'timeline': [{'player': {'id': '99', 'name': 'Unknown', 'name_zh': ''}}]}]}
        with self.assertRaisesRegex(RuntimeError, 'refuse placeholder'):
            require_names(report)
        report['matches'][0]['timeline'][0]['player']['name_zh'] = '测试姓名'
        require_names(report)

    def test_ayhan_backfill_marks_only_schalke_for_render_and_clears_its_queue(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from player_name_lookup import queue_missing
        player = {'id': '403400', 'name': 'Mert Can Ayhan', 'name_zh': '', 'number': '43'}
        report = {'day': '2026-12-20', 'matches': [
            {'id': '401884693', 'timeline': [{'player': player}]}, {'id': 'other'}]}
        with TemporaryDirectory() as tmp, patch('player_name_lookup.lookup') as lookup:
            path = Path(tmp) / 'requests.json'
            path.write_text(json.dumps({'other': {'players': {'1': 'Other'}}}))
            self.assertTrue(queue_missing(report, path=path))
            self.assertEqual(enrich_report(report), {'401884693'})
            self.assertEqual(player['name_zh'], '梅尔特詹·艾汉')
            self.assertEqual(player['name'], 'Mert Can Ayhan')
            self.assertFalse(queue_missing(report, path=path))
            self.assertEqual(set(json.loads(path.read_text())), {'other'})
            lookup.assert_not_called()
