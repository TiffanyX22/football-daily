import copy
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import agent
import daily_delivery as delivery
import mail_report


def fixture(missing=True):
    matches = []
    for i in range(9):
        absent = missing and i == 8
        matches.append(dict(id=str(i), home='RB Leipzig' if i == 8 else f'Home{i}',
                            away='Lens' if i == 8 else f'Away{i}', league='UCL',
                            slug='uefa.champions', score='1–0',
                            kickoff='2026-11-25T12:00:00-08:00',
                            finished='2026-11-25T14:00:00-08:00',
                            photos=[] if absent else [{'url': 'https://example.invalid/photo'}],
                            highlights=[] if absent else [{'url': 'https://example.invalid/video', 'publisher': 'example'}],
                            poster={'filename': f'{i}.png', 'image_embedded': not absent},
                            standings=['snapshot']))
    return dict(day='2026-11-25', matches=matches, errors=[], partial_day=False)


class DailyDeliveryTests(unittest.TestCase):
    def test_all_nine_retained_and_media_flagged(self):
        report = fixture()
        self.assertEqual(set(delivery.annotate(report)), {'8'})
        self.assertEqual(len(report['matches']), 9)
        self.assertEqual(report['media_status'], 'pending')
        self.assertEqual(report['matches'][8]['media_missing'], ['缺已核实配图', '海报未嵌入图片'])
        self.assertEqual(delivery.phase(report, {}), 'initial')

    def test_highlights_hold_only_the_real_madrid_report(self):
        report = fixture(missing=False)
        report['matches'][0]['highlights'] = []
        self.assertEqual(delivery.missing_media(report), {})
        self.assertEqual(delivery.phase(report, {}, True), 'initial')
        self.assertEqual(delivery.missing_media(report, require_highlights=True), {'0': ['缺官方集锦']})

    def test_daily_retry_skips_matches_missing_only_optional_video(self):
        report = fixture(False)
        report['matches'][0]['highlights'] = []
        with patch('agent.get_json') as lookup:
            agent.refresh_media(report, {})
        lookup.assert_not_called()

    def test_daily_discovery_returns_one_photo_and_skips_video_sources(self):
        match = fixture(False)['matches'][0]
        event = {'id': match['id'], 'date': match['kickoff']}
        with patch('agent.photos', return_value=[{'url': 'first'}, {'url': 'second'}]), \
                patch('match_photos.prepare', return_value=True), patch('media.league_highlights') as videos, \
                patch('media.official_video_pages') as pages, patch('agent.official_highlights') as search:
            assets, clips = agent.discover_media({}, event, 'eng.1', 'A', 'B', agent.instant(match['finished']), {}, score='1–0')
            self.assertEqual((assets, clips), ([{'url': 'first'}], []))
            for lookup in (videos, pages, search):
                lookup.assert_not_called()

    def test_madrid_waits_for_a_linked_gallery_and_video(self):
        report = fixture(False)
        match = report['matches'][0]
        report['matches'] = [match]
        match['highlights'] = []
        gaps = delivery.missing_media(report, require_highlights=True, require_gallery=True)
        self.assertEqual(gaps[match['id']], ['缺本场照片图集', '缺官方集锦'])
        match.update(gallery=match['photos'], gallery_url='https://example.invalid/gallery',
                     highlights=[{'url': 'https://example.invalid/video'}])
        self.assertEqual(delivery.missing_media(report, require_highlights=True, require_gallery=True), {})

    def test_empty_schedule_is_not_missing_media(self):
        report = fixture()
        report['matches'] = []
        self.assertEqual(delivery.annotate(report), {})
        self.assertEqual(delivery.phase(report, {}, True), 'initial')

    def test_strict_manual_wait_survives_retry(self):
        report = fixture()
        self.assertIsNone(delivery.phase(report, {}, True))
        state = {report['day']: {'status': 'waiting', 'strict': True}}
        self.assertIsNone(delivery.phase(report, state))
        self.assertEqual(delivery.phase(fixture(False), state), 'initial')

    def test_pending_then_single_supplement(self):
        report = fixture()
        state = {report['day']: {'status': 'pending'}}
        self.assertIsNone(delivery.phase(report, state))
        self.assertEqual(delivery.phase(fixture(False), state), 'supplement')
        for status in ('reserved', 'needs_review', 'complete'):
            state[report['day']]['status'] = status
            self.assertIsNone(delivery.phase(fixture(False), state))

    def test_historical_and_preview_never_email(self):
        report = fixture(False)
        report['day'] = '2026-11-24'
        self.assertIsNone(delivery.phase(report, {}))
        report['day'] = '2026-11-25'
        report['partial_day'] = True
        self.assertIsNone(delivery.phase(report, {}))

    def test_queue_prioritizes_waiting_initial_editions(self):
        state = {'2026-11-24': {'status': 'pending'},
                 '2026-11-25': {'status': 'complete'},
                 '2026-11-26': {'status': 'pending', 'attempts': 192},
                 '2026-11-27': {'status': 'pending', 'last_attempt': '2026-11-28'},
                 '2026-11-28': {'status': 'waiting'}}
        self.assertEqual(delivery.next_pending(state), '2026-11-28')

    def test_backup_recovers_missing_editions_then_resumes_media_retries(self):
        latest = dt.date(2026, 11, 28)
        state = {'2026-11-26': {'status': 'pending'}, '2026-11-27': {'status': 'reserved'}}
        with tempfile.TemporaryDirectory() as path:
            reports = Path(path)
            self.assertEqual(delivery.next_scheduled_report(state, latest, reports), ('2026-11-28', False))
            (reports / '2026-11-28.json').touch()
            # Published files alone are not evidence that an email was sent.
            self.assertEqual(delivery.next_scheduled_report(state, latest, reports), ('2026-11-28', False))
            state['2026-11-28'] = {'status': 'complete'}
            self.assertEqual(delivery.next_scheduled_report(state, latest, reports), ('2026-11-25', False))
            state['2026-11-25'] = {'status': 'complete'}
            self.assertEqual(delivery.next_scheduled_report(state, latest, reports), ('2026-11-26', True))
            state['2026-11-26']['status'] = 'needs_review'
            self.assertEqual(delivery.next_scheduled_report(state, latest, reports), ('', False))

    def test_retry_accepts_workflow_date_object(self):
        state = {'2026-11-25': {'status': 'pending', 'attempts': 0}}
        with patch('daily_delivery.load', return_value=state), patch('daily_delivery.save'):
            delivery.retry_attempt(dt.date(2026, 11, 25))
        self.assertEqual(state['2026-11-25']['attempts'], 1)

    def test_refresh_preserves_match_set_scores_and_standings(self):
        report = fixture()
        before = copy.deepcopy(report)
        with patch('agent.get_json', return_value={}), patch('agent.discover_media',
              return_value=([{'url': 'https://example.invalid/new'}],
                            [{'url': 'https://example.invalid/clip'}])) as discover:
            agent.refresh_media(report, {})
        self.assertEqual(discover.call_count, 1)
        self.assertEqual(report['matches'][:8], before['matches'][:8])
        self.assertEqual(report['matches'][8]['score'], before['matches'][8]['score'])
        self.assertEqual(report['matches'][8]['standings'], before['matches'][8]['standings'])
        self.assertEqual(len(report['matches']), 9)

    def test_refresh_failure_preserves_snapshot(self):
        report = fixture()
        before = copy.deepcopy(report)
        with patch('agent.get_json', side_effect=TimeoutError), \
             patch('agent.discover_media', side_effect=TimeoutError) as lookup:
            agent.refresh_media(report, {})
            self.assertEqual(lookup.call_args.args[0], {})
        self.assertEqual(report, before)

    def test_dst_fixed_local_window(self):
        for d, elapsed in [(dt.date(2027, 3, 14), 23), (dt.date(2027, 11, 7), 25)]:
            start, end = agent.window(d)
            self.assertEqual((start.hour, end.hour), (16, 16))
            self.assertEqual((end.astimezone(agent.UTC)-start.astimezone(agent.UTC)).total_seconds()/3600, elapsed)

    def test_initial_media_exception_does_not_drop_match(self):
        import sys
        from types import SimpleNamespace
        event = {'id': '8', 'name': 'Leipzig vs Lens',
                 'date': '2026-11-25T20:00:00Z',
                 'competitions': [{'status': {'type': {'completed': True}},
                    'competitors': [{'homeAway': 'home', 'score': '1', 'team': {'displayName': 'RB Leipzig'}},
                                    {'homeAway': 'away', 'score': '0', 'team': {'displayName': 'Lens'}}]}]}
        start, end = agent.window(dt.date(2026, 11, 25))
        with patch.dict(sys.modules, {'players': SimpleNamespace(timeline=lambda s: [])}), \
             patch('agent.get_json', return_value={}), \
             patch('agent.final_time', return_value=dt.datetime(2026,11,25,22,tzinfo=agent.UTC)), \
             patch('agent.standings', return_value=[]), \
             patch('agent.discover_media', side_effect=TimeoutError):
            result = agent.make_match('uefa.champions', event, start, end, {})
        self.assertEqual(result['id'], '8')
        self.assertEqual(result['score'], '1–0')
        self.assertEqual(result['photos'], [])
        self.assertEqual(result['highlights'], [])

    def test_mime_includes_every_match_and_missing_notice(self):
        from PIL import Image
        report = fixture()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root/'posters'/report['day']
            folder.mkdir(parents=True)
            for match in report['matches']:
                Image.new('RGB', (10,10)).save(folder/match['poster']['filename'])
            messages = mail_report.build_messages(report, root, 'a@example.invalid', 'b@example.invalid')
            self.assertEqual(len(messages), 1)
            msg = messages[0]
            self.assertIn('媒体待补', str(msg['Subject']))
            body = msg.get_body(preferencelist=('plain',)).get_content()
            for match in report['matches']:
                self.assertIn(match['home'], body)
            self.assertIn('海报未嵌入图片', body)
            self.assertEqual(len(list(msg.iter_attachments())), 10)

    def test_smtp_reservation_and_ambiguous_failure(self):
        report = fixture(False)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'reports').mkdir()
            (root/'reports'/f"{report['day']}.json").write_text(json.dumps(report))
            state = {report['day']: {'status': 'waiting'}}
            snapshots = []
            smtp = MagicMock()
            smtp.send_message.side_effect = TimeoutError
            def send(message):
                self.assertEqual(snapshots[-1][report['day']]['status'], 'reserved')
                raise TimeoutError
            smtp.send_message.side_effect = send
            with patch.dict(os.environ, {'SMTP_USERNAME':'sender@example.invalid',
                         'SMTP_PASSWORD':'fake','REPORT_EMAIL':'recipient@example.invalid',
                         'REQUIRE_COMPLETE_MEDIA':'false'}), patch('sys.argv',
                         ['mail_report.py','--date',report['day'],'--out',temp]), \
                 patch('daily_delivery.load', return_value=state), \
                 patch('daily_delivery.waiting'), \
                 patch('daily_delivery.save', side_effect=lambda s: snapshots.append(copy.deepcopy(s))), \
                 patch('mail_report.build_messages', return_value=[MagicMock()]), \
                 patch('mail_report.smtplib.SMTP_SSL') as transport:
                transport.return_value.__enter__.return_value = smtp
                with self.assertRaises(TimeoutError):
                    mail_report.main()
                self.assertEqual(state[report['day']]['status'], 'needs_review')
                mail_report.main()
                self.assertEqual(smtp.send_message.call_count, 1)

    def test_media_policy_persists_per_edition_and_respects_explicit_override(self):
        day = '2026-12-20'
        state = {day: {'status': 'waiting', 'strict': True}}
        with patch('daily_delivery.load', return_value=state), patch('daily_delivery.save'):
            for setting, expected in [('auto', True), ('false', False), ('', False), ('true', True)]:
                with patch.dict(os.environ, REQUIRE_COMPLETE_MEDIA=setting):
                    delivery.begin_attempt(day)
                    self.assertIs(state[day]['strict'], expected)
                    self.assertEqual(delivery.phase(fixture(), {'2026-11-25': state[day]}),
                                     None if expected else 'initial')
            with patch.dict(os.environ, REQUIRE_COMPLETE_MEDIA='auto'):
                delivery.begin_attempt('2026-12-21')
                self.assertFalse(state['2026-12-21']['strict'])
            with patch.dict(os.environ, REQUIRE_COMPLETE_MEDIA='typo'), self.assertRaises(ValueError):
                delivery.media_policy({})

    def mail_fixture(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        day = '2026-11-25'
        path = Path(temp) / 'reports' / (day + '.json')
        path.parent.mkdir()
        self.enterContext(patch.dict(os.environ, SMTP_USERNAME='a@example.invalid', SMTP_PASSWORD='test',
                                     REPORT_EMAIL='b@example.invalid', REQUIRE_COMPLETE_MEDIA='false'))
        self.enterContext(patch('sys.argv', ['mail_report.py', '--date', day, '--out', temp]))
        state = {day: {'status': 'waiting', 'strict': True}}
        self.enterContext(patch('daily_delivery.load', return_value=state))
        self.enterContext(patch('daily_delivery.save'))
        self.enterContext(patch('mail_report.build_messages', return_value=[MagicMock()]))
        transport = self.enterContext(patch('mail_report.smtplib.SMTP_SSL'))
        transport.return_value.__enter__.return_value.send_message.return_value = {}
        return path, state[day], transport

    def test_non_strict_sends_once_then_supplements_once(self):
        path, entry, transport = self.mail_fixture()
        path.write_text(json.dumps(fixture()))
        with patch('delay_notice.notify') as notice:
            mail_report.main()
            self.assertEqual((entry['status'], entry['phase']), ('pending', 'initial'))
            mail_report.main()
            self.assertEqual(transport.call_count, 1)
            path.write_text(json.dumps(fixture(False)))
            mail_report.main()
            self.assertEqual((entry['status'], entry['phase']), ('complete', 'supplement'))
            mail_report.main()
            self.assertEqual(transport.call_count, 2)
            notice.assert_not_called()

    def test_media_flag_never_bypasses_names_data_or_reservations(self):
        path, entry, transport = self.mail_fixture()
        with patch('delay_notice.notify') as notice:
            for reason in ('errors', 'names', 'strict'):
                report = fixture()
                if reason == 'errors':
                    report['errors'] = ['score mismatch']
                elif reason == 'names':
                    report['matches'][0]['timeline'] = [{'player': {'id': '1', 'name': 'Missing'}}]
                else:
                    os.environ['REQUIRE_COMPLETE_MEDIA'] = 'true'
                path.write_text(json.dumps(report))
                mail_report.main()
                self.assertEqual(entry['status'], 'waiting')
            self.assertEqual(notice.call_count, 3)
            os.environ['REQUIRE_COMPLETE_MEDIA'] = 'false'
            for status in ('reserved', 'needs_review', 'complete'):
                entry['status'] = status
                mail_report.main()
                self.assertEqual(entry['status'], status)
        transport.assert_not_called()

    def test_material_backoff_applies_to_every_retry_entry(self):
        now = dt.datetime(2026,11,29,17,tzinfo=dt.timezone.utc)
        self.assertFalse(delivery.retry_due({'status':'waiting','attempts':81,'last_attempt':'2026-11-29T16:50:00+00:00'},now))
        self.assertTrue(delivery.retry_due({'status':'waiting','attempts':81,'last_attempt':'2026-11-29T15:50:00+00:00'},now))
        self.assertFalse(delivery.retry_due({'status':'pending','attempts':1,'last_attempt':'2026-11-29T16:50:00+00:00'},now))
        self.assertTrue(delivery.retry_due({'status':'pending','attempts':1,'last_attempt':'2026-11-29T16:40:00+00:00'},now))
        self.assertFalse(delivery.retry_due({'status':'complete','attempts':1},now))

    def test_first_attempt_is_recorded_before_work_and_retries_missing_reports_safely(self):
        state = {}
        now = dt.datetime(2026,11,29,17,tzinfo=dt.timezone.utc)
        with patch('daily_delivery.load', return_value=state), patch('daily_delivery.save'):
            delivery.begin_attempt(dt.date(2026,11,29), now)
        self.assertEqual(state['2026-11-29']['status'], 'waiting')
        self.assertEqual(state['2026-11-29']['attempts'], 1)
        self.assertFalse(delivery.retry_due(state['2026-11-29'], now))


if __name__ == '__main__':
    unittest.main()


class MaterialUpdateTests(unittest.TestCase):
    def test_materials_wake_cooling_old_report_while_delivered_days_stay_closed(self):
        now = dt.datetime(2026, 11, 27, 3, tzinfo=dt.timezone.utc)
        cutoff = dt.date(2026, 11, 26)
        state = {'2026-11-25': {'status': 'pending', 'attempts': 40, 'last_attempt': now.isoformat()},
                 '2026-11-26': {'status': 'complete', 'accepted': 1}}
        self.assertEqual(delivery.next_scheduled_report(state, cutoff, now=now), ('', False))
        self.assertEqual(delivery.next_scheduled_report(state, cutoff, now=now, materials_changed=True),
                         ('2026-11-25', True))
        for status in ('complete', 'needs_review', 'reserved'):
            state['2026-11-25']['status'] = status
            self.assertEqual(delivery.next_scheduled_report(state, cutoff, now=now, materials_changed=True), ('', False))
