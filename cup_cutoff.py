"""Save provider-confirmed final scores while the LA edition is still open."""
import concurrent.futures
import datetime as dt
import json
import http.client
import subprocess

from agent import BASE, LA, LEAGUES, UTC, instant, secondary_fetch, window
from domestic_cups import CUTOFF_ROOT
from publish_commit import push


def observed_final(event, slug, observed, start, end):
    contest = event['competitions'][0]
    if not start <= instant(event['date']) <= observed < end or not contest['status']['type'].get('completed'):
        return None
    sides = sorted(contest['competitors'], key=lambda side: side['homeAway'] != 'home')
    return {'slug': slug, 'at': observed.isoformat(), 'kickoff': event['date'],
            'score': [str(side['score']) for side in sides], 'source': BASE + slug + '/summary?event=' + event['id']}


def main():
    now = dt.datetime.now(LA)
    if now.hour not in (14, 15):
        return
    start, end = window(now.date())
    path = CUTOFF_ROOT / (now.date().isoformat() + '.json')
    old = json.loads(path.read_text()) if path.exists() else {}
    records = dict(old)
    dates = {start.astimezone(UTC).strftime('%Y%m%d'), now.astimezone(UTC).strftime('%Y%m%d')}

    def sample(pair):
        slug, day = pair
        try:
            data = json.loads(secondary_fetch(BASE + slug + '/scoreboard?dates=' + day + '&limit=1000'))
            stamp = dt.datetime.now(UTC)
            return {e['id']: record for e in data['events'] if (record := observed_final(e, slug, stamp, start, end))}
        except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
            print('Cutoff observation deferred', slug, type(exc).__name__)
            return {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for batch in pool.map(sample, [(slug, day) for slug in LEAGUES for day in dates]):
            for key, record in batch.items():
                if key not in records or records[key]['score'] != record['score']:
                    records[key] = record
    if records != old:
        CUTOFF_ROOT.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(records, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
        subprocess.run(['git', 'add', str(path)], check=True)
        subprocess.run(['git', '-c', 'user.name=github-actions[bot]', '-c',
                        'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                        'commit', '-m', 'Save verified full-time results before the LA cutoff'], check=True)
        push()


if __name__ == '__main__':
    main()
