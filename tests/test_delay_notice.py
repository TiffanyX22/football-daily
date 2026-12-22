import copy
import datetime as dt
import os
import unittest
from unittest.mock import MagicMock, patch

import delay_notice as notice
import daily_delivery as delivery


def fixture():
    return {'day':'2026-11-29','partial_day':False,'errors':[], 'matches':[
        {'id':'m','home':'Real Madrid','away':'Alavés','photos':[],'highlights':[],
         'poster':{'image_embedded':False},'timeline':[{'player':{'id':'p','name':'Test Player'}}]}]}


class DelayNoticeTests(unittest.TestCase):
    def test_cutoff_uses_la_time_and_dst(self):
        for day, utc in [('2026-11-29', '2026-11-30T00:00:00+00:00'),
                         ('2027-03-14', '2027-03-14T23:00:00+00:00')]:
            now=dt.datetime.fromisoformat(utc)
            self.assertFalse(notice.due(day,{},now-dt.timedelta(seconds=1)))
            self.assertTrue(notice.due(day,{},now))
        self.assertFalse(notice.due('2026-11-28',{},dt.datetime(2026,11,30,tzinfo=dt.timezone.utc)))

    def test_specific_bilingual_missing_list_and_single_notification(self):
        report=fixture();state={report['day']:{'status':'waiting','attempts':1,'strict':True}}
        smtp=MagicMock();smtp.send_message.return_value={};snapshots=[]
        with patch.dict(os.environ,{'SMTP_USERNAME':'s@example.invalid','SMTP_PASSWORD':'test','REPORT_EMAIL':'r@example.invalid'}), \
             patch('daily_delivery.load',return_value=state), \
             patch('daily_delivery.save',side_effect=lambda x:snapshots.append(copy.deepcopy(x))), \
             patch('delay_notice.smtplib.SMTP_SSL') as transport:
            transport.return_value.__enter__.return_value=smtp
            def send(msg):
                self.assertEqual(snapshots[-1][report['day']]['delay_notice']['status'],'reserved')
                body=msg.get_body(('plain',)).get_content()
                for word in ['皇家马德里 / Real Madrid','缺已核实配图','缺球员中文名：Test Player','自动发送完整日报']:
                    self.assertIn(word,body)
                self.assertNotIn('缺官方集锦',body)
                self.assertEqual(list(msg.iter_attachments()),[])
                return {}
            smtp.send_message.side_effect=send
            self.assertTrue(notice.notify(report['day'],report,dt.datetime(2026,11,30,tzinfo=dt.timezone.utc)))
            self.assertFalse(notice.notify(report['day'],report,dt.datetime(2026,11,30,1,tzinfo=dt.timezone.utc)))
            self.assertEqual(smtp.send_message.call_count,1)
        self.assertEqual(state[report['day']]['delay_notice']['status'],'sent')
        self.assertEqual(state[report['day']]['status'],'waiting')
        # A notice is separate from the complete report's delivery reservation.
        report['matches'][0].update(photos=[{'url':'https://example.invalid/match.jpg'}],highlights=[{'url':'https://example.invalid/video'}],poster={'image_embedded':True})
        report['matches'][0]['timeline'][0]['player']['name_zh']='球员'
        self.assertEqual(delivery.phase(report,state,True),'initial')
        self.assertEqual(notice.missing_items(report),[])

    def test_ambiguous_smtp_does_not_repeat_or_fail_material_wait(self):
        report=fixture();state={report['day']:{'status':'waiting'}}
        smtp=MagicMock();smtp.send_message.side_effect=TimeoutError
        with patch.dict(os.environ,{'SMTP_USERNAME':'s@example.invalid','SMTP_PASSWORD':'test','REPORT_EMAIL':'r@example.invalid'}), \
             patch('daily_delivery.load',return_value=state), patch('daily_delivery.save'), \
             patch('delay_notice.smtplib.SMTP_SSL') as transport:
            transport.return_value.__enter__.return_value=smtp
            now=dt.datetime(2026,11,30,tzinfo=dt.timezone.utc)
            self.assertFalse(notice.notify(report['day'],report,now))
            self.assertFalse(notice.notify(report['day'],report,now))
        self.assertEqual(smtp.send_message.call_count,1)
        self.assertEqual(state[report['day']]['delay_notice']['status'],'needs_review')
        self.assertEqual(state[report['day']]['status'],'waiting')

    def test_complete_partial_sent_and_reserved_do_not_notify(self):
        now=dt.datetime(2026,11,30,tzinfo=dt.timezone.utc)
        for entry in [{'status':'complete'},{'status':'reserved'},{'status':'needs_review'},
                      {'accepted':1},{'delay_notice':{'status':'sent'}}]:
            self.assertFalse(notice.due('2026-11-29',entry,now))
        report=fixture();report['partial_day']=True
        with patch('delay_notice.smtplib.SMTP_SSL') as smtp:
            self.assertFalse(notice.notify(report['day'],report,now))
            smtp.assert_not_called()

    def test_missing_report_explains_scan_is_incomplete(self):
        self.assertIn('比赛数据或图文生成尚未完成',notice.missing_items(None)[0])

    def test_optional_photos_do_not_trigger_separate_delay_email(self):
        report = fixture()
        report['matches'][0]['timeline'][0]['player']['name_zh'] = '球员'
        now = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc)
        with patch.dict(os.environ, REQUIRE_COMPLETE_MEDIA='false'), \
             patch('daily_delivery.load', return_value={}), patch('delay_notice.smtplib.SMTP_SSL') as smtp:
            self.assertFalse(notice.notify(report['day'], report, now))
            smtp.assert_not_called()
