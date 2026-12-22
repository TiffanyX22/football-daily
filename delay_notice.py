"""One explanatory delay email per LA reporting day; material waits are not failures."""
import argparse
import datetime as dt
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import html
import json
import os
from pathlib import Path
import smtplib
import ssl
from zoneinfo import ZoneInfo

import daily_delivery as delivery
from player_name_lookup import missing_names

LA = ZoneInfo('America/Los_Angeles')
START_DAY = '2026-11-29'


def missing_items(report):
    if report is None:
        return ['比赛数据或图文生成尚未完成，暂时无法列出逐场缺项。']
    names = json.loads(Path(__file__).with_name('team-names.json').read_text())
    missing = delivery.missing_media(report)
    result = []
    for match in report['matches']:
        fields = list(missing.get(str(match['id']), []))
        players = missing_names({'matches': [match]})
        if players:
            fields.append('缺球员中文名：' + '、'.join(players.values()))
        if fields:
            teams = [names.get(match[side], match[side]) + ' / ' + match[side] for side in ('home', 'away')]
            result.append(' vs '.join(teams) + '：' + '；'.join(fields))
    result.extend('数据核对：' + error for error in report.get('errors', []))
    return result


def due(day, entry, now):
    cutoff = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(16), LA)
    return (day >= START_DAY and now >= cutoff
            and entry.get('status') not in ('complete', 'reserved', 'needs_review')
            and not entry.get('accepted') and not entry.get('delay_notice'))


def build_message(day, items, sender, recipient):
    msg = EmailMessage()
    msg['Subject'] = f'男足日报延迟通知 {day} · 缺项清单（无需操作）'
    msg['From'], msg['To'] = sender, recipient
    msg['Date'], msg['Message-ID'] = formatdate(localtime=False), make_msgid()
    introduction = ('洛杉矶时间下午4点截稿的男足日报尚未齐全，完整日报暂缓发送。\n'
                    '目前缺项如下：\n\n')
    ending = ('\n\n系统会继续自动查找、核对；全部齐全后会自动发送完整日报，附比分海报 PNG 和 ZIP。'
              '\n这封通知当天只发送一次，后续等待不会重复发提醒，也不会作为运行失败发送邮件。'
              '\n无需你手动补跑；预计完成时间取决于素材发布和核对进度。')
    body = introduction + '\n'.join('• ' + item for item in items) + ending
    msg.set_content(body)
    msg.add_alternative('<html><body><p>' + html.escape(body).replace('\n', '<br>') + '</p></body></html>', subtype='html')
    return msg


def notify(day, report=None, now=None, dry_run=None):
    now = now or dt.datetime.now(LA)
    if report and report.get('partial_day'):
        return False
    state = delivery.load()
    entry = state.get(day, {})
    strict = delivery.media_policy(entry)
    # Optional photos are listed in the initial email, not in a separate delay alert.
    if report and not strict and not report.get('errors') and not missing_names(report):
        return False
    items = missing_items(report)
    if not items:
        return False
    if not due(day, entry, now):
        print('No duplicate or premature delay notice')
        return False
    sender = os.environ.get('SMTP_USERNAME', '')
    password = os.environ.get('SMTP_PASSWORD', '')
    recipient = os.environ.get('REPORT_EMAIL', sender)
    if dry_run:
        msg = build_message(day, items, sender or 'sender@example.invalid', recipient or 'recipient@example.invalid')
        Path(dry_run).write_bytes(msg.as_bytes())
        return True
    if not (sender and password and recipient):
        print('::warning::Delay email awaiting configured SMTP credentials')
        return False
    msg = build_message(day, items, sender, recipient)
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context(), timeout=60) as smtp:
            smtp.login(sender, password.replace(' ', ''))
            entry = state.setdefault(day, {'status': 'waiting', 'strict': strict, 'attempts': 0})
            notice = {'status': 'reserved', 'reserved_at': now.isoformat(), 'missing': items}
            entry['delay_notice'] = notice
            # Persist BEFORE SMTP DATA; an ambiguous response must never cause a duplicate.
            delivery.save(state)
            try:
                if smtp.send_message(msg):
                    raise RuntimeError('SMTP refused delay notice recipient')
            except Exception:
                notice['status'] = 'needs_review'
                delivery.save(state)
                raise
            notice.update(status='sent', sent_at=dt.datetime.now(LA).isoformat())
            delivery.save(state)
    except Exception as exc:
        # Expected material waits and notice transport problems must not start failure-email loops.
        print('::warning::Delay notice not confirmed:', type(exc).__name__)
        return False
    print('Sent one daily delay notice; full report remains queued')
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', default=os.environ.get('REPORT_DATE'), required=not os.environ.get('REPORT_DATE'))
    parser.add_argument('--out', default='docs')
    parser.add_argument('--dry-run')
    args = parser.parse_args()
    path = Path(args.out) / 'reports' / (args.date + '.json')
    report = json.loads(path.read_text()) if path.exists() else None
    if report and os.environ.get('BUILD_STARTED') and dt.datetime.fromisoformat(report['generated']) < dt.datetime.fromisoformat(os.environ['BUILD_STARTED']):
        report = None  # Don't claim yesterday's/stale source scan describes this run.
    notify(args.date, report, dry_run=args.dry_run)


if __name__ == '__main__':
    main()
