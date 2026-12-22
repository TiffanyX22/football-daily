import json
import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from import_player_names import main, merge


class TransliterationsTests(unittest.TestCase):
    def test_only_requested_identity_and_chinese_name_accepted(self):
        requests = {'daily:2026-11-27': {'players': {'1': 'Sample Name'}}}
        cache = {}
        merge(requests, cache, [{'id': '1', 'english': 'Sample Name', 'chinese': '萨姆普尔'}])
        self.assertEqual(cache['1']['kind'], 'transliteration')
        for entry in [{'id':'2','english':'Sample Name','chinese':'姓名'},
                      {'id':'1','english':'Other Name','chinese':'姓名'},
                      {'id':'1','english':'Sample Name','chinese':'Sample Name'}]:
            with self.assertRaises(ValueError):
                merge(requests, cache, [entry])


class CallbackTests(unittest.TestCase):
    def setUp(self):
        self.old = {'id': '88965', 'english': 'Olivier Giroud', 'chinese': '奥利维尔·吉鲁'}
        self.new = {'id': '2', 'english': 'Sample Name', 'chinese': '示例'}
        self.cache = {'88965': {'english': 'Olivier Giroud', 'chinese': '奥利维尔·吉鲁',
                                'source': 'original', 'updated_at': 'unchanged'}}
        self.queue = {'daily:2026-12-20': {'kind': 'daily', 'day': '2026-12-20',
                                           'players': {'2': 'Sample Name'}}}

    def test_exact_replay_preserves_metadata_before_and_after_queue_changes(self):
        original = json.dumps(self.cache)
        for queue in ({'old': {'players': {'88965': 'Olivier Giroud'}}}, self.queue, {}):
            self.assertEqual(merge(queue, self.cache, [self.old]), 0)
            self.assertEqual(json.dumps(self.cache), original)

    def test_partial_overlap_and_in_batch_duplicates_count_once(self):
        original = self.cache['88965'].copy()
        entries = [self.old, dict(self.new, id=2, chinese=' 示例 '), self.new]
        self.assertEqual(merge(self.queue, self.cache, entries), 1)
        self.assertEqual(self.cache['88965'], original)
        self.assertEqual(self.cache['2']['chinese'], '示例')
        self.assertEqual(merge(self.queue, self.cache, entries), 0)

    def test_bad_entry_rejects_whole_batch(self):
        original = json.dumps(self.cache)
        for bad in (dict(self.old, id='999'), dict(self.old, english='Other'),
                    dict(self.old, chinese='不同'), dict(self.new, chinese='冲突'),
                    dict(self.new, english='sample name'), {'id': '999', 'chinese': '姓名'},
                    dict(self.new, id=True), dict(self.new, english=None), None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                merge(self.queue, self.cache, [self.new, bad])
            self.assertEqual(json.dumps(self.cache), original)

    def test_active_identity_cannot_be_bypassed_by_old_cache_or_another_request(self):
        changed = {'a': {'players': {'88965': 'Other'}}}
        with self.assertRaises(ValueError):
            merge(changed, self.cache, [self.old])
        with self.assertRaises(ValueError):
            merge(changed, self.cache, [dict(self.old, english='Other')])
        changed['b'] = {'players': {'88965': 'Olivier Giroud'}}
        with self.assertRaises(ValueError):
            merge(changed, {}, [self.old])

    def test_limits_and_chinese_validation_apply_even_to_duplicates(self):
        self.assertEqual(merge({}, self.cache, [self.old] * 100), 0)
        for batch in (self.old, [self.old] * 101, [self.new]):
            with self.assertRaises(ValueError):
                merge({}, self.cache, batch)
        for value in ('', None, 'Latin', '中' * 101, '<中>', '中\n文', '中\r'):
            self.cache['88965']['chinese'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                merge({}, self.cache, [dict(self.old, chinese=value)])

    def prepare_files(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(chdir(tmp))
        Path('data').mkdir()
        self.requests_path = Path('data/player-name-requests.json')
        self.cache_path = Path('data/player-name-cache.json')
        self.requests_path.write_text(json.dumps(self.queue))
        self.cache_path.write_text(json.dumps(self.cache))
        self.run = self.enterContext(patch('import_player_names.subprocess.run'))
        self.run.return_value.returncode = 1  # git diff --quiet sees staged changes
        self.push = self.enterContext(patch('import_player_names.push'))

    def callback(self, entries):
        with patch.dict(os.environ, TRANSLATED_NAMES=json.dumps(entries)):
            main()

    def test_delayed_callback_never_writes_or_dispatches(self):
        self.prepare_files()
        for queue in (self.queue, {}):
            self.requests_path.write_text(json.dumps(queue))
            with patch.object(Path, 'write_text') as write:
                self.callback([self.old])
                with self.assertRaises(ValueError):
                    self.callback([dict(self.old, id='unknown')])
                write.assert_not_called()
        self.run.assert_not_called()
        self.push.assert_not_called()

    def test_mixed_batch_resumes_only_newly_completed_report_once(self):
        self.queue['partial'] = {'kind': 'madrid', 'players': {'2': 'Sample Name', '3': 'Third'}}
        self.queue['unrelated'] = {'kind': 'madrid', 'players': {'88965': 'Olivier Giroud'}}
        self.prepare_files()
        self.callback([self.old, self.new])
        self.callback([self.old, self.new])
        self.assertEqual(set(json.loads(self.requests_path.read_text())), {'partial', 'unrelated'})
        self.assertEqual(json.loads(self.cache_path.read_text())['88965'], self.cache['88965'])
        self.push.assert_called_once_with()
        dispatches = [c.args[0] for c in self.run.call_args_list if c.args[0][0] == 'gh']
        self.assertEqual(dispatches, [['gh', 'workflow', 'run', 'daily.yml', '-f',
                                      'report_date=2026-12-20', '-f', 'force_retry=true']])

    def test_partial_request_resumes_only_when_last_name_arrives(self):
        self.queue = {'madrid': {'kind': 'madrid', 'players': {'2': 'Sample Name', '3': 'Third'}}}
        self.prepare_files()
        self.callback([self.new])
        self.assertEqual(json.loads(self.requests_path.read_text()), self.queue)
        self.assertFalse(any(c.args[0][0] == 'gh' for c in self.run.call_args_list))
        last = {'id': '3', 'english': 'Third', 'chinese': '第三'}
        self.callback([self.new, last])
        self.callback([last])
        self.assertEqual(json.loads(self.requests_path.read_text()), {})
        dispatches = [c.args[0] for c in self.run.call_args_list if c.args[0][0] == 'gh']
        self.assertEqual(dispatches, [['gh', 'workflow', 'run', 'real-madrid.yml']])
