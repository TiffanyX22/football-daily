"""Daily report media and durable delivery policy (independent of SMTP)."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
from publish_commit import push

STATE = Path('data/daily-delivery.json')
FIRST_DAY = '2026-11-25'
SLOW_RETRY_AFTER = 192


def missing_media(report, require_highlights=False, *, require_gallery=False):
    """Daily editions need a real photo per match; official highlights are required only for the
    Real Madrid post-match report (require_highlights=True)."""
    missing = {}
    for match in report['matches']:
        fields = []
        if not any(p.get('kind', '') not in ('video-cover', 'cover', 'logo') for p in match.get('photos', [])):
            fields.append('缺已核实配图')
        if require_gallery and not (match.get('gallery') and match.get('gallery_url')):
            fields.append('缺本场照片图集')
        if require_highlights and not match.get('highlights'):
            fields.append('缺官方集锦')
        if not match.get('poster', {}).get('image_embedded'):
            fields.append('海报未嵌入图片')
        if fields:
            missing[str(match['id'])] = fields
    return missing


def annotate(report):
    missing = missing_media(report)
    for match in report['matches']:
        match['media_missing'] = missing.get(str(match['id']), [])
    report['media_status'] = 'pending' if missing else 'complete'
    return missing


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n')
    # The shared workflow concurrency group serializes writers. Persist before SMTP.
    subprocess.run(['git', 'add', str(STATE)], check=True)
    subprocess.run(['git', 'commit', '-m', 'Record daily email delivery state'], check=True)
    push()


def media_policy(entry):
    """Scheduled retries inherit the edition's policy. New dailies allow a photo supplement."""
    value = os.environ.get('REQUIRE_COMPLETE_MEDIA', '').strip().lower()
    if value in ('', 'auto'):
        return entry.get('strict', False)
    if value not in ('true', 'false'):
        raise ValueError('REQUIRE_COMPLETE_MEDIA must be auto, true or false')
    return value == 'true'


def phase(report, state, strict=None):
    day = report['day']
    if day < FIRST_DAY or report.get('partial_day'):
        return None
    entry = state.get(day, {})
    if entry.get('status') in ('reserved', 'needs_review', 'complete'):
        return None
    missing = missing_media(report)
    if entry.get('status') == 'pending':
        return 'supplement' if not missing else None
    if strict is None:
        strict = entry.get('strict', False)
    if strict and missing:
        return None
    return 'initial'


def retry_interval(attempts):
    if attempts >= SLOW_RETRY_AFTER:
        return dt.timedelta(days=1)
    return dt.timedelta(minutes=15 if attempts < 12 else 60)


def retry_due(entry, now=None):
    if entry.get('status') not in ('waiting', 'pending'):
        return False
    last = entry.get('last_attempt')
    if not last:
        return True
    now = now or dt.datetime.now(dt.timezone.utc)
    previous = dt.datetime.fromisoformat(last)
    if previous.tzinfo is None:
        previous = previous.replace(tzinfo=dt.timezone.utc)
    return now - previous >= retry_interval(entry.get('attempts', 0))


def next_pending(state, now=None, latest_due=None, materials_changed=False):
    candidates = []
    for day, entry in state.items():
        if entry.get('status') not in ('waiting', 'pending') or day < FIRST_DAY or (latest_due and day > str(latest_due)):
            continue
        if not materials_changed and not retry_due(entry, now):
            continue
        last = dt.datetime.fromisoformat(entry.get('last_attempt') or '1970-01-01')
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
        candidates.append((entry['status'] != 'waiting', last, day))
    return min(candidates)[2] if candidates else ''


def next_scheduled_report(state, latest_due, reports=Path('docs/reports'), now=None, materials_changed=False):
    """Pick one missing edition before using a backup slot for media retries."""
    latest = state.get(str(latest_due), {})
    if latest.get('status') == 'waiting' and (materials_changed or retry_due(latest, now)):
        return str(latest_due), True
    day = latest_due
    first = dt.date.fromisoformat(FIRST_DAY)
    while day >= first:
        key = day.isoformat()
        if key not in state:
            return key, False
        day -= dt.timedelta(days=1)
    pending = next_pending(state, now, latest_due, materials_changed)
    return pending, bool(pending)


def begin_attempt(day, now=None):
    """Record attempts before install/generation, including the first edition."""
    day = str(day)
    state = load()
    entry = state.setdefault(day, {'status': 'waiting', 'attempts': 0})
    if entry.get('status') == 'waiting':
        entry['strict'] = media_policy(entry)
    if entry.get('status') in ('reserved', 'needs_review', 'complete'):
        return
    entry['attempts'] = entry.get('attempts', 0) + 1
    entry['last_attempt'] = (now or dt.datetime.now(dt.timezone.utc)).isoformat()
    save(state)


def retry_attempt(day):
    day = str(day)
    state = load()
    entry = state[day]
    entry['attempts'] = entry.get('attempts', 0) + 1
    entry['last_attempt'] = dt.datetime.now(dt.timezone.utc).isoformat()
    save(state)


def waiting(day, strict=None):
    state = load()
    if day < FIRST_DAY:
        return
    if strict is None:
        strict = media_policy(state.get(day, {}))
    if day not in state:
        state[day] = {'status': 'waiting', 'attempts': 0, 'strict': strict}
        save(state)
    elif state[day].get('status') == 'waiting' and state[day].get('strict') != strict:
        state[day]['strict'] = strict
        save(state)


if __name__ == '__main__':
    import sys
    if sys.argv[1] == 'next':
        print(next_pending(load()))
    elif sys.argv[1] == 'attempt':
        retry_attempt(sys.argv[2])
