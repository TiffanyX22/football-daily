"""Accept translated proper names only for identities requested by the agent."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
from publish_commit import push


def valid_chinese(value):
    return (isinstance(value, str) and len(value) <= 100
            and any('\u4e00' <= c <= '\u9fff' for c in value)
            and not any(c in value for c in '<>\r\n'))


def merge(requests, cache, entries):
    """Validate the whole callback before adding unique, newly requested names."""
    if not isinstance(entries, list) or len(entries) > 100:
        raise ValueError('Expected at most 100 requested player names')
    allowed = {}
    for request in requests.values():
        for pid, name in request['players'].items():
            allowed.setdefault(str(pid), set()).add(name)

    pending = {}
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get('id')) not in (str, int):
            raise ValueError('Invalid player identity')
        pid = str(entry['id'])
        english = entry.get('english')
        if not pid.strip() or not isinstance(english, str) or not english.strip():
            raise ValueError('Invalid player identity')
        if pid in allowed and allowed[pid] != {english}:
            raise ValueError('Player identity conflicts with the current request queue')
        if not valid_chinese(entry.get('chinese')):
            raise ValueError('Invalid Chinese transliteration')
        chinese = entry['chinese'].strip()

        # A queued run may check out main after an earlier import cleared its IDs.
        if pid in cache or pid in pending:
            previous = cache[pid] if pid in cache else pending[pid]
            if (not isinstance(previous, dict) or previous.get('english') != english
                    or previous.get('chinese') != chinese):
                raise ValueError('Conflicting player identity or transliteration')
            continue
        if pid not in allowed:
            raise ValueError('Player identity is not in the current request queue')
        pending[pid] = {
            'english': english, 'chinese': chinese, 'kind': 'transliteration',
            'source': 'Google Apps Script LanguageApp',
            'updated_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        }
    cache.update(pending)
    return len(pending)


def newly_complete(players, cache, added):
    if added.isdisjoint(players):
        return False
    for pid, name in players.items():
        record = cache.get(pid)
        if not isinstance(record, dict) or record.get('english') != name or not valid_chinese(record.get('chinese')):
            return False
    return True


def main():
    requests_path = Path('data/player-name-requests.json')
    requests = json.loads(requests_path.read_text())
    cache_path = Path('data/player-name-cache.json')
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    entries = json.loads(os.environ['TRANSLATED_NAMES'])
    existing = set(cache)
    if not merge(requests, cache, entries):
        print('No new player names to import')
        return
    added = cache.keys() - existing
    complete = []
    for key, request in list(requests.items()):
        if newly_complete(request['players'], cache, added):
            complete.append(requests.pop(key))
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + '\n')
    if complete:
        requests_path.write_text(json.dumps(requests, ensure_ascii=False, indent=2) + '\n')
    subprocess.run(['git', 'add', 'data/player-name-cache.json', 'data/player-name-requests.json'], check=True)
    changed = subprocess.run(['git', 'diff', '--cached', '--quiet']).returncode != 0
    if changed:
        subprocess.run(['git', '-c', 'user.name=github-actions[bot]', '-c', 'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                        'commit', '-m', 'Cache automatically transliterated football player names'], check=True)
        push()
    for request in complete:
        if request['kind'] == 'daily':
            args = ['gh', 'workflow', 'run', 'daily.yml', '-f', 'report_date=' + request['day'], '-f', 'force_retry=true']
        else:
            args = ['gh', 'workflow', 'run', 'real-madrid.yml']
        subprocess.run(args, check=True)


if __name__ == '__main__':
    main()
