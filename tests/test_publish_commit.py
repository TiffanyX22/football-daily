import subprocess
import unittest
from unittest.mock import patch

from publish_commit import push


class PublicationTests(unittest.TestCase):
    def test_simultaneous_branch_update_fetches_then_rebases_without_force(self):
        fail = subprocess.CompletedProcess([], 1, '', "[remote rejected] (cannot lock ref 'refs/heads/main': is at ab12 but expected cd34)")
        ok = subprocess.CompletedProcess([], 0, '', '')
        with patch('publish_commit.subprocess.run', side_effect=[fail, ok, ok, ok]) as git:
            push()
        self.assertEqual([call.args[0][1] for call in git.call_args_list], ['push', 'fetch', 'rebase', 'push'])

    def test_policy_rejections_are_not_retried(self):
        with patch('publish_commit.subprocess.run', return_value=subprocess.CompletedProcess([], 1, '', 'protected branch')) as git:
            with self.assertRaisesRegex(RuntimeError, 'protected branch'):
                push()
        git.assert_called_once()
