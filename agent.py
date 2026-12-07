"""Daily men's football digest. Python standard library only; no paid APIs."""
import argparse
import concurrent.futures
import datetime as dt
import html
import http.client
import functools
import json
import os
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from zoneinfo import ZoneInfo
import domestic_cups
import fixture_recap
import broadcast_sources
import match_photos
import report_photos

LA = ZoneInfo('America/Los_Angeles')
UTC = dt.timezone.utc
BASE = 'https://site.api.espn.com/apis/site/v2/sports/soccer/'
REPORT_ROOT = Path('docs/reports')
# Longest a match can run from kickoff to its last whistle (extra time, penalties and stoppages).
# Used only to rule a fixture out of a later edition, never to publish a finishing time.
MAX_MATCH_SPAN = dt.timedelta(hours=4)
LEAGUES = {
    **{slug: names[0] for slug, names in domestic_cups.NAMES.items()},
    'eng.1': '英超', 'esp.1': '西甲', 'fra.1': '法甲', 'ita.1': '意甲',
    'ger.1': '德甲', 'uefa.champions': '欧冠', 'fifa.world': '世界杯',
    'fifa.worldq.uefa': '世预赛欧洲', 'fifa.worldq.conmebol': '世预赛南美',
    'fifa.worldq.concacaf': '世预赛中北美', 'fifa.worldq.afc': '世预赛亚洲',
    'fifa.worldq.caf': '世预赛非洲', 'fifa.worldq.ofc': '世预赛大洋洲',
    'uefa.euro': '欧洲杯', 'uefa.nations': '欧国联',
    'conmebol.america': '美洲杯', 'concacaf.gold': '金杯赛',
    'concacaf.nations.league': '中北美国联', 'caf.nations': '非洲杯',
    'afc.asian.cup': '亚洲杯', 'fifa.confederations': '联合会杯',
    'fifa.friendly': '成年男足友谊赛',
}
LEAGUE_DOMAINS = {**{slug: (['efl.com'] if slug == 'eng.league_cup' else domestic_cups.DOMAINS[slug.split('.')[0]])
                     for slug in domestic_cups.NAMES},
                 'eng.1': ['premierleague.com'], 'esp.1': ['laliga.com'],
                  'ita.1': ['legaseriea.it'], 'ger.1': ['bundesliga.com'],
                  'fra.1': ['ligue1.com'], 'uefa.champions': ['uefa.com']}


class MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta':
            self.meta[a.get('property', a.get('name', ''))] = a.get('content', '')


def curated_assets(event_id, home, away, include_highlights=True):
    """Reviewed exact-event URLs are supplemental, never a substitute for discovery."""
    path = Path(__file__).with_name('reviewed-media.json')
    item = json.loads(path.read_text()).get(str(event_id), {}) if path.exists() else {}
    images, videos = [], []
    # Exact-event editorial photographs reviewed against their official match page.
    # Never treat a highlight thumbnail as a match photograph.
    for photo in item.get('verified_photos', []):
        try:
            if photo.get('kind') != 'match_photo' or not photo.get('source', '').startswith('https://'):
                continue
            _, mime = fetch(photo['url'], binary=True)
            if mime.startswith('image/'):
                images.append(photo)
        except Exception:
            continue
    for page in item.get('pages', []):
        if page.get('video') and not include_highlights:
            continue
        try:
            body = fetch(page['url'])
            meta = MetaParser()
            meta.feed(body)
            if page['date'] not in body:
                continue
            image = meta.meta.get('og:image', '')
            if not page.get('video') and image.startswith('https://'):
                _, mime = fetch(image, binary=True)
                if mime.startswith('image/'):
                    images.append({'url': image, 'caption': page['caption'],
                                   'credit': page['publisher'], 'source': page['url']})
            if include_highlights and page.get('video') and re.search(r'VideoObject|<video|<iframe|videoId|video-js|brightcove', body, re.I):
                videos.append({'url': page['url'], 'title': page['caption'], 'publisher': page['publisher']})
        except Exception:
            continue
    if include_highlights:
        from media import official_video_pages
        videos.extend(official_video_pages(item.get('official_video_pages', []), fetch))
    return images, videos


def normalized(name):
    import unicodedata
    name = ''.join(c for c in unicodedata.normalize('NFKD', name.lower()) if not unicodedata.combining(c))
    aliases = {'man utd': 'manchester united', 'man city': 'manchester city', 'milan': 'ac milan',
               'atl madrid': 'atletico madrid', 'w bremen': 'werder bremen', 'sociedad': 'real sociedad',
               'racing': 'racing santander', 'racing de santander': 'racing santander', 'paris fc': 'paris fc', 'le mans': 'le mans',
               'leeds': 'leeds united', 'coventry': 'coventry city', 'ipswich': 'ipswich town',
               'inter': 'internazionale', 'paderborn': 'sc paderborn 07', 'schalke': 'schalke 04',
               'hamburg': 'hamburg sv', 'b munich': 'bayern munich', 'cologne': 'fc cologne',
               'elversberg': 'sv elversberg', 'union berlin': '1. fc union berlin',
               'stuttgart': 'vfb stuttgart', 'e frankfurt': 'eintracht frankfurt',
               'ath bilbao': 'athletic club', 'le havre': 'le havre ac', 'psg': 'paris saint-germain',
               'bournemouth': 'afc bournemouth', 'brighton': 'brighton & hove albion',
               'newcastle': 'newcastle united', 'c palace': 'crystal palace', 'hull': 'hull city',
               'tottenham': 'tottenham hotspur', 'roma': 'as roma', 'freiburg': 'sc freiburg',
               'hoffenheim': 'tsg hoffenheim', 'augsburg': 'fc augsburg', 'b dortmund': 'borussia dortmund',
               'b leverkusen': 'bayer leverkusen', 'auxerre': 'aj auxerre', 'rennes': 'stade rennais',
               "b m'gladbach": 'borussia monchengladbach', 'nottm forest': 'nottingham forest',
               'monaco': 'as monaco'}
    name = aliases.get(name, name)
    return re.sub(r'[^a-z0-9]', '', name)


def reconcile(day, matches, leagues):
    """Independent daily score count audit for the five domestic leagues.

    Soccerbase uses UK calendar dates; only compare when its entire UK date
    lies inside the LA reporting window (true for normal European evenings).
    Cups/nationals remain explicitly primary-provider only.
    """
    url = 'https://www.soccerbase.com/matches/results.sd?date=' + str(day)
    body = fetch(url)
    competition_map = {'Premier League': 'eng.1', 'Italian Serie A': 'ita.1',
                       'German Bundesliga': 'ger.1', 'Spanish La Liga': 'esp.1', 'French Ligue 1': 'fra.1'}
    current, expected = None, []
    for row in re.findall(r'<tr\b[^>]*>.*?</tr>', body, re.S | re.I):
        heading = re.search(r'<h2[^>]*>.*?</h2>', row, re.S)
        if heading:
            name = html.unescape(re.sub('<[^>]+>', '', heading.group()))
            current = competition_map.get(name)
        if not current or current not in leagues or 'homeTeam' not in row or 'class="finished"' not in row:
            continue
        def cell(kind):
            match = re.search(r'<td[^>]*class="[^"]*' + kind + r'[^\"]*"[^>]*>(.*?)</td>', row, re.S)
            return html.unescape(re.sub('<[^>]+>', '', match.group(1))).strip() if match else ''
        home, away = cell('homeTeam'), cell('awayTeam')
        score = re.findall(r'<em>(\d+)</em>', row)
        if home and away and len(score) == 2:
            expected.append((current, home, away, '–'.join(score)))
    findings = []
    for slug, home, away, score in expected:
        def same_team(match, side, name):
            aliases = match.get('team_aliases', {}).get(side, [])
            return any(normalized(value) == normalized(name) for value in [match[side], *aliases])
        candidates = [m for m in matches if m['slug'] == slug and same_team(m, 'home', home)
                      and same_team(m, 'away', away)]
        if not candidates:
            findings.append(f'独立赛果源有记录但主清单未匹配：{home} {score} {away}（可能漏报或队名别名缺失）')
        elif len(candidates) > 1:
            findings.append(f'球队别名匹配到多场比赛：{home} vs {away}')
        elif candidates[0]['score'] != score:
            findings.append(f'比分冲突：{home} vs {away}')
    return {'url': url, 'expected': len(expected), 'findings': findings,
            'scope': '五大联赛当日UK赛果单向交叉核对；跨日及国家队/欧冠仍以主源为准'}


def fetch(url, binary=False, *, attempts=3, timeout=20):
    if not url.startswith('https://'):
        raise ValueError('Only HTTPS sources allowed')
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'FootballDigest/1.0 (personal noncommercial digest)'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                limit = 12_000_000 if binary else 4_000_000
                data = r.read(limit + 1)
                if len(data) > limit:
                    raise ValueError('Source exceeds download size limit')
                if binary:
                    return data, r.headers.get('Content-Type', '')
                return data.decode('utf-8', errors='replace')
        except Exception:
            if attempt + 1 == attempts:
                raise
            time.sleep(attempt + 1)


def get_json(url):
    return json.loads(fetch(url))


def instant(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))


def window(day):
    end = dt.datetime.combine(day, dt.time(16), LA)
    # Calendar-day arithmetic preserves 16:00 over DST transitions.
    start = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(16), LA)
    return start, end


def final_time(summary):
    events = summary.get('keyEvents', [])
    endings = [e for e in events if e.get('type', {}).get('type') in
               ('end-regular-time', 'end-extra-time', 'end-shootout', 'end-match') and e.get('wallclock')]
    return max((instant(e['wallclock']) for e in endings), default=None)


def source_url(event):
    return next((x['href'] for x in event.get('links', [])
                 if 'summary' in x.get('rel', [])),
                'https://www.espn.com/soccer/match/_/gameId/' + event['id'])


def collect(day, leagues=None):
    start, end = window(day)
    # Include overlapping UTC dates plus a prior day for long/delayed fixtures.
    dates = [(start.astimezone(UTC).date() + dt.timedelta(days=n)).strftime('%Y%m%d')
             for n in (-1, 0, 1)]
    events, errors, scans = {}, [], []

    def scan(slug, date):
        url = BASE + slug + '/scoreboard?' + urllib.parse.urlencode({'dates': date, 'limit': 1000})
        d = get_json(url)
        if 'events' not in d:
            raise ValueError('No events field in scoreboard')
        if len(d['events']) >= 1000:
            raise ValueError('Possible truncated scoreboard')
        return slug, date, d['events']

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {pool.submit(scan, slug, date): (slug, date)
                 for slug in (leagues or LEAGUES) for date in dates}
        for task in concurrent.futures.as_completed(tasks):
            slug, date = tasks[task]
            try:
                _, _, found = task.result()
                scans.append({'league': slug, 'date': date, 'count': len(found)})
                for event in found:
                    kickoff = instant(event['date'])
                    if start - dt.timedelta(hours=8) <= kickoff < end:
                        events[(slug, event['id'])] = event
            except Exception as e:
                errors.append(f'{slug} {date}: {type(e).__name__}: {e}')
    return events, errors, scans


def valid_photo(image):
    url = image.get('url', '')
    if not url.startswith('https://') or '/photo/' not in url:
        return False
    if image.get('width', 0) < 600 or image.get('height', 0) < 300:
        return False
    try:
        _, content_type = fetch(url, binary=True)
        return content_type.startswith('image/')
    except Exception:
        return False


def photos(summary, event_id, limit=2):
    # Only the recap explicitly tied to this event. League-wide news often
    # contains unrelated transfer images and must NEVER supply match photos.
    article = summary.get('article') or {}
    if str(article.get('gameId', '')) != str(event_id) or article.get('type') != 'Recap':
        return []
    result = []
    for image in article.get('images', []):
        if valid_photo(image):
            result.append({'url': image['url'], 'caption': image.get('alt') or image.get('name', ''),
                           'credit': image.get('credit', ''),
                           'source': f'https://www.espn.com/soccer/report/_/gameId/{event_id}'})
        if len(result) >= limit:
            break
    return result


@functools.lru_cache(maxsize=4)
def recap_links(index, path, fetcher):
    links = []
    for href in re.findall(r'<a\b[^>]*\bhref="([^"]+)"', fetcher(index), re.I):
        url = urllib.parse.urljoin(index, html.unescape(href))
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme == 'https' and parsed.netloc == urllib.parse.urlsplit(index).netloc and parsed.path.startswith(path):
            links.append(url)
    return list(dict.fromkeys(links))


def official_recap_photo(slug, home, away, score, finished, fetcher):
    """Look for a dated, scored first-team recap in the publisher's own news index."""
    from media import key_spaced
    italian = slug == 'ita.1'
    if italian:
        index, path, credit = 'https://www.legaseriea.it/serie-a/news', '/serie-a/news/', 'Lega Serie A'
        names = [{'AC Milan': 'Milan', 'Internazionale': 'Inter', 'AS Roma': 'Roma'}.get(t, t) for t in (home, away)]
    elif slug == 'esp.1' and 'Espanyol' in (home, away):
        index, path, credit = 'https://www.rcdespanyol.com/es/noticias/primer-equipo/2', '/es/noticia/', 'RCD Espanyol'
        names = [away if home == 'Espanyol' else home]
    else:
        return []
    indexes = [(index, path)]
    if not italian:
        indexes.insert(0, ('https://www.rcdespanyol.com/en/', '/en/new/'))
    links = []
    for index, path in indexes:
        links.extend(optional_source(recap_links, index, path, fetcher) or [])
    score = score.replace('–', '-')
    for url in links:
        words = key_spaced(urllib.parse.unquote(urllib.parse.urlsplit(url).path)).split()
        if not all(set(key_spaced(n).split()) <= set(words) for n in names):
            continue
        try:
            body = fetcher(url)
            parser = MetaParser()
            parser.feed(body)
            meta = parser.meta
            title, image = meta.get('og:title', ''), meta.get('og:image', '')
            if not re.search(r'(?<!\d)' + re.escape(score) + r'(?!\d)', title.replace('–', '-')):
                continue
            if italian:
                pair = ' '.join(key_spaced(n) for n in names)
                if not key_spaced(title).startswith(pair + ' ') or meta.get('og:type') != 'article':
                    continue
                published = instant(meta['article:published_time'])
                if not finished <= published <= finished + dt.timedelta(days=2):
                    continue
                if not image.startswith('https://images.legaseriea.it/image/private/') or '/prd/assets/' in image:
                    continue
            else:
                article_id = urllib.parse.urlsplit(url).path.rstrip('/').split('/')[-1]
                published = re.search(r'<span class="dia">([^<]+)</span>\s*<span class="hora">([^<]+)</span>', body)
                if not published or not article_id.isdigit() or f' {key_spaced(names[0])} ' not in f' {key_spaced(title)} ':
                    continue
                date = dt.datetime.strptime(' '.join(published.groups()), '%d/%m/%Y %H:%M:%S').replace(tzinfo=ZoneInfo('Europe/Madrid'))
                # Some club recaps publish only the hour. Accept that hour for photos only
                # when the title itself identifies both teams, the score and a match report.
                earliest = finished
                if ('match report' in title.lower() and 'espanyol' in title.lower()
                        and date.minute == date.second == 0):
                    earliest = finished.astimezone(date.tzinfo).replace(minute=0, second=0, microsecond=0)
                if not earliest <= date <= finished + dt.timedelta(days=1):
                    continue
                if not image.startswith(f'https://www.rcdespanyol.com/uploads/_images/news/{article_id}/') or 'backendGallery.jpg' not in body:
                    continue
            _, mime = fetcher(image, binary=True)
            if mime.startswith('image/'):
                return [dict(url=image, caption=title, credit=credit, source=url, kind='match_photo')]
        except (KeyError, ValueError, OSError, TypeError):
            continue
    return []


def official_highlights(home, away, day, rules, slug):
    """Search discovered URLs, never fabricate paths. Verify publisher and metadata.

    Allowlisted publishers are configured in publishers.json. No search URL is
    presented as a video. When discovery is blocked, return explicit missing data.
    """
    domains = list(dict.fromkeys(rules.get(home, []) + rules.get(away, []) + LEAGUE_DOMAINS.get(slug, [])))
    matches = []
    for domain in domains[:3]:
        query = f'site:{domain} "{home}" "{away}" {day.isoformat()} highlights resumen'
        url = 'https://www.bing.com/search?' + urllib.parse.urlencode({'q': query, 'format': 'rss'})
        try:
            root = ET.fromstring(fetch(url))
            for item in root.findall('.//item')[:4]:
                link = item.findtext('link', '')
                host = urllib.parse.urlparse(link).hostname or ''
                if not (host == domain or host.endswith('.' + domain)):
                    continue
                body = fetch(link)
                title = re.search(r'<title[^>]*>(.*?)</title>', body, re.S | re.I)
                title = html.unescape(re.sub('<[^>]+>', '', title.group(1))) if title else ''
                if not all(name.casefold() in title.casefold() for name in (home, away)):
                    continue
                if not re.search(r'highlights|resumen|sintesi|集锦', title, re.I):
                    continue
                # Require publication/match date on page as well as video evidence.
                if day.isoformat() not in body or not re.search(r'VideoObject|<video|<iframe|"videoId"', body, re.I):
                    continue
                matches.append({'url': link, 'title': title, 'publisher': domain})
                return matches
        except Exception:
            continue
    return matches


def standings(summary, competitors):
    rows = []
    for group in summary.get('standings', {}).get('groups', []):
        for entry in group.get('standings', {}).get('entries', []):
            stats = {s['name']: s.get('value') for s in entry.get('stats', [])}
            rows.append({'id': str(entry.get('id', '')), 'name': entry.get('team'), **stats})
    result = []
    for team in competitors:
        row = next((r for r in rows if r['id'] == str(team['id'])), None)
        if not row:
            continue
        pts, rank = row.get('points'), row.get('rank')
        text = f"{team['team']['displayName']}：{int(pts)}分，第{int(rank)}名" if pts is not None and rank else '积分名次暂缺'
        if row.get('gamesPlayed') is not None:
            text += f"，已赛{int(row['gamesPlayed'])}场"
        if pts is not None and rows:
            leader = max((r.get('points') or 0 for r in rows))
            text += f"，距本组榜首{int(leader - pts)}分"
        result.append(text + '。')
    return result


def secondary_fetch(url, binary=False):
    # BBC's all-competition scoreboard is much larger than its individual match pages.
    scoreboard = url.startswith(broadcast_sources.BBC + '/sport/football/scores-fixtures/')
    return fetch(url, binary=binary, attempts=1, timeout=25 if scoreboard else 8)


def optional_source(lookup, *args):
    try:
        return lookup(*args)
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, IndexError, AttributeError, ET.ParseError) as error:
        print(f"{getattr(lookup, '__name__', type(lookup).__name__)} unavailable: {type(error).__name__}")
        return None


def daily_photos(pictures, slug, home, away, kickoff, score, finished, previous_failed, timeline=()):
    primary = next((p for p in pictures if match_photos.prepare(p, fetch)), None)
    if not score or (primary and not previous_failed):
        return [primary] if primary else []
    tried = {primary['url']} if primary else set()
    deferred = []
    args = (slug, home, away, kickoff, score, secondary_fetch)
    club = optional_source(official_recap_photo, slug, home, away, score, finished, secondary_fetch) or []

    def alternatives():
        yield from club
        recap = optional_source(fixture_recap.match_recap, *args)
        if recap and recap.get('photo'):
            yield recap['photo']
        scorers = [p['player']['name'] for p in timeline if p.get('scoring') and (p.get('player') or {}).get('name')]
        def usable(photo):
            return photo['url'] not in tried and match_photos.prepare(photo, secondary_fetch)
        photo = optional_source(report_photos.find, *args, scorers, usable)
        if photo:
            yield photo
        photo = optional_source(broadcast_sources.laliga_photo, *args, usable)
        if photo:
            yield photo
        for lookup in (broadcast_sources.ard_photo, broadcast_sources.bbc_photo):
            photo = optional_source(lookup, *args)
            if photo:
                yield photo

    for photo in alternatives():
        url = photo['url']
        if url in tried:
            continue
        tried.add(url)
        if url in previous_failed:
            deferred.append(photo)
        elif match_photos.prepare(photo, secondary_fetch):
            return [photo]
    # Recheck old links only after giving new sources a chance.
    for photo in deferred:
        if match_photos.prepare(photo, secondary_fetch):
            return [photo]
    return [primary] if primary else []


def discover_media(summary, event, slug, home, away, finished, rules, photo_limit=2, focus=None, score=None,
                   previous_failed=frozenset(), timeline=()):
    from media import UEFA_BASE, uefa_fixture, uefa_photos, uefa_highlights, first_side, league_highlights
    pictures = optional_source(photos, summary, event['id'], photo_limit) or []
    if focus:
        pictures = [p for p in pictures if first_side(p.get('caption', ''), *focus) != 'other']
    fixture = None
    if slug == 'uefa.champions':
        fixture = optional_source(uefa_fixture, home, away, instant(event['date']), score, fetch) if score else None
        reviewed = json.loads(Path(__file__).with_name('reviewed-media.json').read_text()).get(event['id'], {})
        url = (UEFA_BASE + 'match/' + str(fixture['id']) + '/') if fixture else reviewed.get('uefa_url')
        pictures += optional_source(uefa_photos, home, away, instant(event['date']), finished, fetch, url, photo_limit, focus, fixture) or []
    gallery_requested = photo_limit > 2
    reviewed_images, reviewed_videos = optional_source(curated_assets, event['id'], home, away, gallery_requested) or ([], [])
    pictures = pictures + [p for p in reviewed_images if p['url'] not in {x['url'] for x in pictures}]
    if not gallery_requested:
        return daily_photos(pictures, slug, home, away, instant(event['date']), score, finished, previous_failed, timeline), []
    clips = reviewed_videos
    if not clips:
        reviewed = json.loads(Path(__file__).with_name('reviewed-media.json').read_text()).get(event['id'], {})
        from media import LEAGUE_CHANNELS
        channels = {channel_id for values in LEAGUE_CHANNELS.values() for _, channel_id, _ in values}
        clips = [v for v in reviewed.get('verified_highlights', [])
                 if instant(event['date']) <= instant(v['published']) <= instant(event['date']) + dt.timedelta(days=2)
                 and v.get('channel_id') in channels]
    if not clips and fixture:
        clips = optional_source(uefa_highlights, fixture, finished, score, fetch) or []
    if not clips:
        clips = optional_source(league_highlights, home, away, instant(event['date']), fetch, slug) or []
    if not clips:
        clips = optional_source(official_highlights, home, away, instant(event['date']).astimezone(LA).date(), rules, slug) or []
    return pictures, clips


def refresh_media(report, rules, already_checked=()):
    """Only change missing media, never recalculate the historical match set."""
    from daily_delivery import missing_media
    pending = missing_media(report)
    def refresh(match):
        try:
            summary = get_json(BASE + match['slug'] + '/summary?event=' + match['id'])
        except Exception as exc:
            print(f"ESPN summary unavailable for {match['id']}: {exc}; checking independent media sources")
            summary = {}
        try:
            event = {'id': match['id'], 'date': match['kickoff']}
            failed = {p['url'] for p in match.get('photos', [])} if not match.get('poster', {}).get('image_embedded') else set()
            pictures, _ = discover_media(summary, event, match['slug'], match['home'],
                                              match['away'], instant(match['finished']), rules, score=match['score'], previous_failed=failed, timeline=match.get('timeline', []))
            if pictures:
                match['photos'] = pictures[:1]
        except Exception as exc:
            print(f"Media retry {match['id']}: {type(exc).__name__}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(refresh, [m for m in report['matches'] if str(m['id']) in pending
                                and str(m['id']) not in already_checked]))
    return report


def saved_completion(event_id, kickoff, score, root=None):
    """Completion proof an earlier run already accepted for this exact fixture, kickoff and score."""
    root = REPORT_ROOT if root is None else Path(root)
    if not root.exists():
        return None, {}
    for path in sorted(root.glob('*.json')):
        try:
            saved = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        for match in saved.get('matches', []):
            evidence = match.get('completion_evidence') or {}
            if (str(match.get('id')) == str(event_id) and match.get('score') == score
                    and match.get('kickoff') and instant(match['kickoff']) == kickoff
                    and evidence.get('at') and evidence.get('source', '').startswith('https://')):
                return instant(evidence['at']), evidence
    return None, {}


def recover_completion(slug, event, summary, start, end):
    """Use an exact reviewed whistle or a timestamped final result wholly inside the window."""
    from media import league_highlights, LEAGUE_CHANNELS
    kickoff = instant(event['date'])
    record = json.loads(Path(__file__).with_name('reviewed-media.json').read_text()).get(str(event['id']), {})
    sources = []
    sides = sorted(event['competitions'][0]['competitors'], key=lambda s: s['homeAway'] != 'home')
    scores = [str(side['score']) for side in sides]
    for report_day in {start.astimezone(LA).date(), end.astimezone(LA).date()}:
        observed_file = domestic_cups.CUTOFF_ROOT / (report_day.isoformat() + '.json')
        observed = json.loads(observed_file.read_text()).get(str(event['id']), {}) if observed_file.exists() else {}
        if (observed.get('slug') == slug and observed.get('score') == scores
                and observed.get('kickoff') and instant(observed['kickoff']) == kickoff):
            sources.append((instant(observed['at']), observed['source']))
    evidence = record.get('completion', {})
    if evidence.get('at') and evidence.get('source', '').startswith('https://'):
        when = instant(evidence['at'])
        if when >= kickoff:
            if evidence.get('kind') == 'whistle':
                return when, evidence
            sources.append((when, evidence['source']))
    # Retries rebuild the window from scratch; keep proof that an earlier run already verified.
    saved_at, saved = saved_completion(event['id'], kickoff, '–'.join(scores))
    if saved_at and saved_at >= kickoff:
        if saved.get('kind') == 'whistle':
            return saved_at, saved
        sources.append((saved_at, saved['source']))
    article = summary.get('article') or {}
    if str(article.get('gameId')) == str(event['id']) and article.get('type') == 'Recap' and article.get('published'):
        sources.append((instant(article['published']), source_url(event)))
    channels = {cid for _, cid, _ in LEAGUE_CHANNELS.get(slug, [])}
    clips = [v for v in record.get('verified_highlights', []) if v.get('channel_id') in channels]
    for clip in clips:
        if clip.get('published') and clip.get('url'):
            sources.append((instant(clip['published']), clip['url']))
    sources.append((dt.datetime.now(UTC), source_url(event)))
    last_live = max([kickoff] + [instant(p['wallclock']) for p in summary.get('keyEvents', [])
                                if p.get('wallclock') and p.get('type', {}).get('type') not in ('end-match', 'end-shootout')])
    for when, url in sorted(sources):
        if when < last_live:
            continue
        if when < start or last_live >= end or (last_live >= start and when < end):
            return when, {'kind': 'confirmed_by', 'at': when.isoformat(), 'source': url}
    home, away = (side['team']['displayName'] for side in sides)
    result = '–'.join(scores)
    args = (slug, home, away, kickoff, result, secondary_fetch)
    for lookup in (broadcast_sources.ard_fixture, broadcast_sources.bbc_fixture):
        proof = optional_source(lookup, *args)
        if proof:
            return proof['at'], {'kind': 'whistle', 'at': proof['at'].isoformat(), 'source': proof['url']}
    recap = optional_source(fixture_recap.match_recap, *args)
    if recap and last_live <= recap['at'] < end and (recap['at'] < start or last_live >= start):
        when = recap['at']
        return when, {'kind': 'confirmed_by', 'at': when.isoformat(), 'source': recap['url']}
    discovered = optional_source(league_highlights, home, away, kickoff, secondary_fetch, slug) or []
    for clip in discovered:
        if clip.get('published') and clip.get('url'):
            when = instant(clip['published'])
            if last_live <= when < end and (when < start or last_live >= start):
                return when, {'kind': 'confirmed_by', 'at': when.isoformat(), 'source': clip['url']}
    return None, {}


def make_match(slug, event, start, end, rules, photo_limit=2, focus_team_id=None):
    """photo_limit > 2 also returns a verified per-match photo `gallery` (Real Madrid job).

    focus_team_id keeps only gallery photos whose caption/post is about that team."""
    competition = event['competitions'][0]
    if not competition.get('status', {}).get('type', {}).get('completed'):
        return None
    summary = get_json(BASE + slug + '/summary?event=' + event['id'])
    evidence = {}
    if slug in domestic_cups.NAMES or competition['status']['type'].get('name') in ('STATUS_FINAL_PEN', 'STATUS_FINAL_AET'):
        finished = domestic_cups.terminal_time(summary, competition)
    else:
        finished = final_time(summary)
    if finished is None:
        finished, evidence = recover_completion(slug, event, summary, start, end)
    if finished is None:
        if instant(event['date']) + MAX_MATCH_SPAN < start.astimezone(UTC):
            # It cannot have ended inside this window: the edition it belongs to reports the gap.
            return None
        # Do not substitute kickoff or guessed end time for confirmed completion.
        raise ValueError('FT但缺少终场时间，无法核实所属窗口：' + event['name'])
    if not (start.astimezone(UTC) <= finished < end.astimezone(UTC)):
        return None
    sides = sorted(competition['competitors'], key=lambda x: x['homeAway'] != 'home')
    home, away = [x['team']['displayName'] for x in sides]
    scores = [str(x['score']) for x in sides]
    from players import timeline as player_timeline
    timeline = player_timeline(summary)
    win_points = [1, 1] if scores[0] == scores[1] else ([3, 0] if int(scores[0]) > int(scores[1]) else [0, 3])
    impact = (f'{home}本场获得{win_points[0]}分，{away}获得{win_points[1]}分。'
              if slug in ('eng.1', 'esp.1', 'ita.1', 'ger.1', 'fra.1') else '杯赛晋级影响需按当轮赛制核实，不能套用联赛积分。')
    focus = None
    if focus_team_id:
        from media import focus_terms
        own, other = [], []
        for roster in summary.get('rosters', []):
            team = roster.get('team', {})
            names = [team.get('displayName', ''), team.get('shortDisplayName', '')]
            for player in roster.get('roster', []):
                athlete = player.get('athlete', {})
                names += [athlete.get('displayName', ''), athlete.get('lastName', '')]
            (own if str(team.get('id')) == str(focus_team_id) else other).extend(names)
        if own:
            if str(focus_team_id) == '86':
                own += ['Real Madrid', 'Madrid', 'Los Blancos', 'Merengues']
            focus = (focus_terms(own), focus_terms(other))
    try:
        pictures, clips = discover_media(summary, event, slug, home, away, finished, rules, photo_limit, focus, score='–'.join(scores), timeline=timeline)
    except Exception as exc:
        print(f"Media discovery {event['id']}: {type(exc).__name__}")
        if focus_team_id:
            raise
        pictures, clips = [], []
    match = {'id': event['id'], 'league': LEAGUES[slug], 'slug': slug, 'home': home, 'away': away,
            'score': '–'.join(scores), 'kickoff': instant(event['date']).astimezone(LA).isoformat(),
            'finished': finished.astimezone(LA).isoformat(), 'source': source_url(event),
            'timeline': timeline, 'photos': pictures[:2],
            'team_aliases': {side['homeAway']: [side['team'][field] for field in ('shortDisplayName', 'abbreviation')
                                              if side['team'].get(field)] for side in sides},
            'team_logos': {s['team']['displayName']: s['team'].get('logo') or next((l['href'] for l in s['team'].get('logos', []) if l.get('href', '').startswith('https://')), '') for s in sides},
            'highlights': clips,
            'standings': standings(summary, sides), 'impact': impact}
    if slug in domestic_cups.NAMES:
        extra_logos = domestic_cups.CREST_FALLBACKS
        for team, logo in match['team_logos'].items():
            if not logo and team in extra_logos:
                match['team_logos'][team] = extra_logos[team]
        match.update(domestic_cups.outcome(slug, event, competition, sides))
    if evidence:
        match['completion_evidence'] = evidence
    if photo_limit > 2:
        match['gallery'] = pictures[:photo_limit]
    return match


def esc(value):
    return html.escape(str(value), quote=True)


def render(report):
    matches = report['matches']
    photo_count = sum(bool(m['photos']) for m in matches)
    parts = [f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>男足日报 · {esc(report['day'])}</title><style>
body{{margin:0;background:#101715;color:#edf5ed;font:17px/1.7 system-ui,sans-serif}}main{{max-width:1000px;margin:auto;padding:36px 24px}}a{{color:#a8e5ba}}h1{{font-size:42px;line-height:1.2}}h2{{font-size:30px}}.eyebrow{{color:#a4cc70;letter-spacing:3px}}.muted,figcaption{{color:#a8b8ac;font-size:14px}}article{{border-top:1px solid #405046;padding:36px 0}}figure{{margin:24px 0}}img{{display:block;width:100%;height:auto;border-radius:12px}}.score{{font-size:52px;font-weight:800;color:#d8f59b}}.missing{{padding:12px 16px;background:#302b20;border-radius:8px;color:#edd9aa}}table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:10px;border-bottom:1px solid #405046}}nav{{display:flex;gap:12px;flex-wrap:wrap}}.error{{color:#ffc4ae}}li{{margin:8px 0}}
</style><main><p class="eyebrow">FULL TIME / 男足图文日报</p><h1>{esc(report['day'])} 比赛特辑</h1>
<p>{esc(report['start'])} 至 {esc(report['end'])} · 洛杉矶时间 · 按终场时间归档</p>
<p>{len(matches)} 场已核实完赛 · {photo_count} 场有现场照</p>
<p class="muted">自动模板生成，无付费AI。球队名保留数据源原文，避免误译。积分表是抓取时快照，非历史截稿复原；未核实名次升降不作推断。</p>''']
    if report['errors']:
        parts.append('<div class="missing"><b>本期资料不完整，不能声称零漏报。</b><ul>' + ''.join('<li>' + esc(e) + '</li>' for e in report['errors']) + '</ul></div>')
    if report.get('partial_day'):
        parts.append('<p class="missing">这是下午4点前的手动试跑，仅覆盖截至上述实际截稿时间已完场的比赛；每日16:00正式任务保持不变。</p>')
    for cover in report.get('covers', []):
        parts.append('<a download href="' + esc(cover['url']) + '"><img alt="本期比赛封面" src="' + esc(cover['url']) + '"></a>')
    if report.get('poster_bundle'):
        parts.append('<p><a download href="' + esc(report['poster_bundle']) + '">下载本期全部社媒图片（ZIP）</a></p>')
    for chart in report.get('standings_charts', []):
        parts.append('<h2>' + esc(chart['league']) + '积分榜</h2><a download href="' + esc(chart['url']) + '"><img alt="积分榜" src="' + esc(chart['url']) + '"></a>')
    parts.append('<h2>本期比赛清单</h2><table><tr><th>赛事</th><th>比赛</th><th>比分</th></tr>')
    for m in matches:
        parts.append(f'<tr><td>{esc(m["league"])}</td><td><a href="#{esc(m["id"])}">{esc(m["home"])} — {esc(m["away"])}</a></td><td>{esc(m["score"])}</td></tr>')
    parts.append('</table>')
    if not matches:
        parts.append('<p>此窗口未取得已核实完赛记录。若上方存在数据源错误，这不代表休赛。</p>')
    for m in matches:
        clock_label = '已确认完场，最迟' if m.get('completion_evidence', {}).get('kind') == 'confirmed_by' else '终场'
        parts.append(f'<article id="{esc(m["id"])}"><p class="eyebrow">{esc(m["league"])}</p><h2>{esc(m["home"])} vs {esc(m["away"])}</h2><div class="score">{esc(m["score"])} {esc(m.get("decision", ""))}</div><p class="muted">开球 {esc(m["kickoff"])} · {clock_label} {esc(m["finished"])}</p>')
        if m.get('poster'):
            parts.append(f'<p><a download href="{esc(m["poster"]["url"])}">下载本场图文 · PNG · 1080×1312</a> · <a href="{esc(m["poster"]["url"])}" target="_blank" rel="noopener">打开图片 / 手机长按保存</a></p>')
        for page in m.get('poster_pages', [])[1:]:
            parts.append('<p><a download href="' + esc(page['url']) + '">下载本场下一张竖版图片</a></p>')
        for p in m['photos']:
            parts.append(f'<figure><img src="{esc(p["url"])}" alt="{esc(p["caption"])}" referrerpolicy="no-referrer" onerror="this.hidden=true;this.nextElementSibling.textContent=\'照片加载失败，请打开来源查看\'"><figcaption>{esc(p["caption"])} · {esc(p["credit"])} · <a href="{esc(p["source"])}">战报照片来源</a></figcaption></figure>')
        if m.get('media_missing'):
            parts.append('<p class="missing">媒体缺项 / Media pending: ' + esc('；'.join(m['media_missing'])) + '</p>')
        if not m['photos']:
            parts.append('<p class="missing">本场暂缺可核实照片；未使用队徽或其他比赛照片替代。</p>')
        parts.append('<h3>关键时刻</h3><ul>')
        for e in m['timeline']:
            parts.append(f'<li><b>{esc(e["minute"])}</b> {esc(e["type"])} · {esc(__import__("players").label(e["player"]) if e.get("player") else e["players"])}</li>')
            if __import__('players').show_assist(e):
                parts.append('<li>助攻：' + esc(__import__('players').label(e['assist']) if e.get('assist') else '数据源未记录') + '</li>')
        parts.append('</ul><h3>' + ('杯赛晋级 · ' + esc(m.get('cup_stage', '')) if m['slug'] in domestic_cups.NAMES else '积分与排名影响') + '</h3><p>' + esc(m['impact']) + '</p>')
        parts.extend('<p>' + esc(s) + '</p>' for s in m['standings'])
        if not m['standings'] and m['slug'] not in domestic_cups.NAMES:
            parts.append('<p class="missing">积分表数据暂缺。</p>')
        parts.append('<nav><a href="' + esc(m['source']) + '">赛果及事件来源</a>')
        if m.get('gallery_url'):
            parts.append(f'<a href="{esc(m["gallery_url"])}">比赛图集 · {len(m.get("gallery", []))}张</a>')
        for v in m['highlights']:
            parts.append(f'<a href="{esc(v["url"])}">官方集锦 · {esc(v["publisher"])}</a>')
        parts.append('</nav>')
        parts.append('</article>')
    parts.append('<footer class="muted">照片版权归原作者，仅嵌入原站公开图片；能加载不代表取得再分发许可。数据源可能缺项或更改接口，详见本期缺项。生成时间 ' + esc(report['generated']) + '</footer></main></html>')
    return ''.join(parts)


def collect_matches(day, start, end, rules, leagues):
    events, errors, scans = collect(day, leagues)
    matches = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(make_match, slug, event, start, end, rules): event
                   for (slug, _), event in events.items()}
        for future in concurrent.futures.as_completed(futures):
            try:
                match = future.result()
                if match:
                    matches.append(match)
            except Exception as e:
                errors.append(f'{futures[future]["name"]}: {type(e).__name__}: {e}')
    matches.sort(key=lambda m: (m['kickoff'], m['slug'], m['id']))
    ids = [m['id'] for m in matches]
    if len(ids) != len(set(ids)):
        raise RuntimeError('Duplicate event IDs across competitions; publication stopped')
    return matches, errors, scans


TABLE_ERRORS = ('：积分表抓取失败', '：缺少中文队名：', '：队标加载失败：')
AUDIT_UNAVAILABLE = '独立赛果源不可用，无法完成交叉核对'


def refresh_data(report, day, start, end, rules, leagues):
    """Recheck the full competition scope, then repair incomplete score data in its original window."""
    previous_findings = set(report.get('audit', {}).get('findings', []))
    errors = [error for error in report['errors'] if error not in previous_findings
              and error != AUDIT_UNAVAILABLE and not any(code in error for code in TABLE_ERRORS)]
    matches = report['matches']
    def audit_scores():
        try:
            return reconcile(day, matches, leagues), []
        except Exception as exc:
            return {'scope': '独立赛果核对失败', 'findings': [str(exc)]}, [AUDIT_UNAVAILABLE]

    audit, unavailable = audit_scores()
    changed = set()
    expanded_scope = 'scans' in report and set(leagues) - {scan['league'] for scan in report['scans']}
    if errors or expanded_scope or (not unavailable and audit['findings']):
        print('Retrying primary score sources for the original report window')
        fresh, errors, scans = collect_matches(day, start, end, rules, leagues)
        previous = {match['id']: match for match in matches}
        recovered = {match['id'] for match in fresh}
        for match in fresh:
            old = previous.get(match['id'])
            if old:
                for field in ('photos', 'highlights'):
                    urls = {item['url'] for item in match[field]}
                    match[field].extend(item for item in old[field] if item['url'] not in urls)
                if old['score'] == match['score']:
                    match['standings'] = old['standings']
                # A full score rescan can restore one fixture without invalidating all
                # previously verified PNGs. Preserve the card only if every input agrees.
                if (old.get('poster', {}).get('image_embedded') and old.get('poster_pages')
                        and all(old.get(key) == value for key, value in match.items())):
                    match['poster'], match['poster_pages'] = old['poster'], old['poster_pages']
                    continue
            changed.add(str(match['id']))
        for match_id in sorted(previous.keys() - recovered):
            fresh.append(previous[match_id])
            errors.append(f'主源尚未重新确认已保存比赛：{match_id}')
        matches = sorted(fresh, key=lambda match: (match['kickoff'], match['slug'], match['id']))
        report['matches'], report['scans'] = matches, sorted(scans, key=lambda row: (row['league'], row['date']))
        audit, unavailable = audit_scores()
    report['audit'], report['coverage'] = audit, audit['scope']
    report['errors'] = errors + (unavailable or audit['findings'])
    return changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', help='LA planned reporting day YYYY-MM-DD')
    parser.add_argument('--out', default='docs')
    parser.add_argument('--leagues', help='Comma-separated subset for diagnostics')
    parser.add_argument('--partial-day', action='store_true', help='Explicit manual preview before 16:00; cutoff at actual run time')
    parser.add_argument('--refresh-media', action='store_true', help='Refresh media of an existing fixed-window report only')
    args = parser.parse_args()
    now = dt.datetime.now(LA)
    day = dt.date.fromisoformat(args.date) if args.date else now.date()
    if not args.date and now.hour < 16:
        day -= dt.timedelta(days=1)
    start, end = window(day)
    partial_day = args.partial_day and start < now < end
    if partial_day:
        end = now
    if end > now:
        parser.error('Cannot generate a future cutoff before 16:00 LA; use a completed reporting day')
    rules = json.loads(Path(__file__).with_name('publishers.json').read_text())
    leagues = args.leagues.split(',') if args.leagues else LEAGUES
    if args.refresh_media:
        report = json.loads((Path(args.out) / 'reports' / f'{day}.json').read_text())
        if report['day'] != str(day) or report.get('partial_day') or report['start'] != start.isoformat() or report['end'] != end.isoformat():
            raise RuntimeError('Refusing to refresh a non-final report or mismatched window')
        from daily_delivery import missing_media
        rebuilt = refresh_data(report, day, start, end, rules, leagues)
        refresh_ids = rebuilt.union(missing_media(report))
        refresh_media(report, rules, already_checked=rebuilt)
        # Pending reports made by older versions can still have a video QR or several photos.
        for match in report['matches']:
            if match.get('highlights') or len(match.get('photos', [])) > 1:
                match['highlights'] = []
                photo = next((p for p in match['photos'] if match_photos.prepare(p, fetch)), None)
                match['photos'] = [photo] if photo else []
                refresh_ids.add(str(match['id']))
        report['generated'] = now.isoformat()
        matches = report['matches']
    else:
        matches, errors, scans = collect_matches(day, start, end, rules, leagues)
        try:
            audit = reconcile(day, matches, leagues)
            errors.extend(audit['findings'])
        except Exception as e:
            audit = {'findings': [str(e)], 'scope': '独立赛果核对失败'}
            errors.append('独立赛果源不可用，无法完成交叉核对')
        report = {'day': str(day), 'start': start.isoformat(), 'end': end.isoformat(), 'partial_day': partial_day,
                  'generated': now.isoformat(), 'matches': matches, 'errors': errors,
                  'scans': sorted(scans, key=lambda x: (x['league'], x['date'])),
                  'audit': audit, 'coverage': audit['scope']}
    from player_name_lookup import enrich_report
    renamed = enrich_report(report)
    from player_name_lookup import queue_missing
    queue_missing(report)
    if args.refresh_media:
        refresh_ids.update(renamed)
    out = Path(args.out)
    (out / 'reports').mkdir(parents=True, exist_ok=True)
    from poster import export
    if args.refresh_media:
        export(report, out, match_photos.for_export(fetch), refresh_ids=refresh_ids)
    else:
        export(report, out, match_photos.for_export(fetch))
    from daily_delivery import annotate
    annotate(report)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    (out / 'reports' / f'{day}.json').write_text(payload)
    page = render(report)
    (out / 'reports' / f'{day}.html').write_text(page)
    index = out / 'index.html'
    if not any(p.stem > str(day) for p in (out / 'reports').glob('*.json')):
        index.write_text(page)
    (out / '.nojekyll').touch()
    print(json.dumps({'date': str(day), 'matches': len(matches),
                      'photos': sum(len(m['photos']) for m in matches),
                      'official_highlights': sum(bool(m['highlights']) for m in matches),
                      'errors': report['errors']}, ensure_ascii=False))
    # A generated report with explicit missing data stays queued; it is not a job crash.
    # Unexpected exceptions still fail CI normally.
    if report['errors']:
        print('::warning::Report awaiting data verification; complete email held')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
