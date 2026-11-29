"""Public official match photos and licensed broadcaster highlight discovery."""
import datetime as dt
import functools
import html
import json
import re
import unicodedata
from urllib.parse import urlencode


def key(value):
    value = value.lower().replace('ø', 'o').replace('ł', 'l')
    value = ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c))
    return re.sub('[^a-z0-9]', '', value)


ALIASES = {'Bodo/Glimt': 'Bodø/Glimt', 'LASK Linz': 'LASK', 'Feyenoord Rotterdam': 'Feyenoord',
           'FC Porto': 'Porto', 'PSV Eindhoven': 'PSV', 'Borussia Dortmund': 'B. Dortmund',
           'Slovan Bratislava': 'S. Bratislava', 'RB Leipzig': 'Leipzig'}


def json_script(body, variable):
    found = re.search(r'(?:var\s+)?' + variable + r'\s*=\s*({.*?});', body, re.S)
    return json.loads(found.group(1)) if found else {}


@functools.lru_cache(maxsize=2)
def cbs_catalog(fetch):
    body = fetch('https://www.youtube.com/@cbssportsgolazo/videos')
    data = json_script(body, 'ytInitialData')
    videos = []

    def walk(obj):
        if isinstance(obj, dict):
            if 'lockupViewModel' in obj:
                v = obj['lockupViewModel']
                title = v.get('metadata', {}).get('lockupMetadataViewModel', {}).get('title', {}).get('content', '')
                if 'Highlights' in title:
                    videos.append({'id': v.get('contentId'), 'title': title})
            if 'videoRenderer' in obj:
                v = obj['videoRenderer']
                title = ''.join(r.get('text', '') for r in v.get('title', {}).get('runs', []))
                if 'Highlights' in title:
                    videos.append({'id': v.get('videoId'), 'title': title})
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)
    walk(data)
    return videos


def broadcast_highlights(home, away, kickoff, fetch):
    # These are licensed broadcaster highlights, not a UEFA-issued video.
    # Verify exact channel ID and publication date using the public watch page.
    aliases = dict(ALIASES, **{'Borussia Dortmund': 'Borussia Dortmund',
                             'Slovan Bratislava': 'Slovan Bratislava', 'RB Leipzig': 'RB Leipzig'})
    names = [key(aliases.get(n, n)) for n in (home, away)]
    try:
        candidates = cbs_catalog(fetch)
        for item in candidates:
            if not all(n in key(item['title']) for n in names):
                continue
            url = 'https://www.youtube.com/watch?v=' + item['id']
            player = json_script(fetch(url), 'ytInitialPlayerResponse')
            details = player.get('videoDetails', {})
            meta = player.get('microformat', {}).get('playerMicroformatRenderer', {})
            if details.get('channelId') != 'UCET00YnetHT7tOpu12v8jxg':
                continue
            published = dt.datetime.fromisoformat(meta.get('publishDate', '').replace('Z', '+00:00'))
            if not (kickoff <= published <= kickoff + dt.timedelta(days=2)):
                continue
            if player.get('playabilityStatus', {}).get('status') != 'OK':
                continue
            if not all(n in key(details.get('title', '')) for n in names):
                continue
            return [{'url': url, 'title': details['title'], 'publisher': 'CBS Sports Golazo（官方转播方，美国可看）',
                     'channel_id': details['channelId'], 'published': published.isoformat()}]
    except Exception:
        pass
    return []


@functools.lru_cache(maxsize=2)
def uefa_match_urls(fetch):
    body = fetch('https://www.uefa.com/uefachampionsleague/')
    return list(dict.fromkeys('https://www.uefa.com' + path for path in
                             re.findall(r'(/uefachampionsleague/match/\d+--[a-z0-9-]+/)', body)))


POST_MATCH = dt.timedelta(hours=3)


def first_side(text, own, other):
    """Which side a caption/post is about: the side whose name or player is mentioned first."""
    text = ' ' + key_spaced(html.unescape(text or '')) + ' '
    def first(terms):
        hits = [text.find(' ' + t + ' ') for t in terms if t]
        hits = [h for h in hits if h >= 0]
        return min(hits) if hits else None
    a, b = first(own), first(other)
    if a is None and b is None:
        return None
    if b is None or (a is not None and a < b):
        return 'own'
    return 'other'


def post_text(post):
    """Minute-by-minute headlines ("...: Real Madrid-PSV 87'") always list the home side
    first, so judge those posts by their body only."""
    headline = html.unescape(post.get('headline', '')).strip()
    body = post.get('articleBody', '')
    return body if re.search(r"\d+'(?:\+\d+)?$", headline) else headline + ' ' + body


def key_spaced(value):
    value = value.lower().replace('ø', 'o').replace('ł', 'l')
    value = ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c))
    return ' '.join(re.findall('[a-z0-9]+', value))


def focus_terms(names):
    return sorted({key_spaced(n) for n in names if n and len(key_spaced(n)) > 2}, key=len, reverse=True)


def shows_match(image, home, away):
    """Gallery mode: the match live blog also carries other fixtures, promos and
    player cutouts. Keep only files whose agency filename names both teams
    (e.g. real_madrid_c.f._v_psv_eindhoven..., fbl-eur-c1-real_madrid-psv...)."""
    name = key(image.rsplit('/', 1)[-1])
    return all(any(k and k in name for k in {key(team), key(ALIASES.get(team, team))}) for team in (home, away))


def image_urls(value):
    """liveBlogUpdate.image may be a URL, an ImageObject, or a list of either."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [u for u in (value.get('url') or value.get('contentUrl'),) if isinstance(u, str)]
    if isinstance(value, list):
        return [u for item in value for u in image_urls(item)]
    return []


def uefa_photos(home, away, kickoff, finished, fetch, reviewed_url=None, limit=2, focus=None):
    try:
        names = [key(ALIASES.get(n, n)) for n in (home, away)]
        url = reviewed_url or next((u for u in uefa_match_urls(fetch) if all(n in key(u.split('--')[-1]) for n in names)), None)
        if not url:
            return []
        body = fetch(url)
        photos = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', body, re.S):
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if data.get('@type') != 'LiveBlogPosting':
                continue
            for post in data.get('liveBlogUpdate', []):
                for image in image_urls(post.get('image')):
                    if not image.startswith('https://editorial.uefa.com/resources/'):
                        continue
                    # Exclude player-card cutouts, training, and prior-match photos.
                    if not image.lower().endswith(('.jpg', '.jpeg')):
                        continue
                    published = dt.datetime.fromisoformat(post['datePublished'].replace('Z', '+00:00'))
                    # Gallery mode (limit > 2) also keeps full-time celebrations posted soon after the whistle.
                    if not kickoff <= published <= finished + (POST_MATCH if limit > 2 else dt.timedelta(0)):
                        continue
                    if limit > 2 and not (shows_match(image, home, away) or (focus and re.search(r'gettyimages-\d+', image))):
                        continue
                    # focus = (own_terms, other_terms): keep only posts about the focus team.
                    if focus and first_side(post_text(post), *focus) != 'own':
                        continue
                    if image in {p['url'] for p in photos}:
                        continue
                    _, mime = fetch(image, binary=True)
                    if not mime.startswith('image/'):
                        continue
                    photos.append({'url': image, 'caption': f'{home} vs {away} · ' + ('本场赛中照片' if published <= finished else '终场后照片'),
                               'credit': 'UEFA 官方比赛中心 / 原摄影机构', 'source': post.get('url', url),
                                   'kind': 'match-photo', 'published': published.isoformat()})
                    if len(photos) >= limit:
                        return photos
        return photos
    except Exception:
        return []

# Official club/league and licensed Spanish league broadcaster accounts.
LEAGUE_CHANNELS = {
    'ger.1': [('bundesliga', 'UC6UL29enLNe4mqwTfAyeNuw', 'Bundesliga 官方频道')],
    'ita.1': [('seriea', 'UCBJeMCIeLQos7wacox4hmLQ', 'Serie A 官方频道')],
    'fra.1': [('beINSPORTSUSA', 'UC0YatYmg5JRYzXJPxIdRd8g', 'beIN SPORTS USA（官方转播方）'), ('Ligue1', 'UCQsH5XtIc9hONE1BQjucM0g', 'Ligue 1 官方频道')],
    'eng.1': [('NBCSports', 'UCqZQlzSHbVJrwrn5XvzrzcA', 'NBC Sports（官方转播方）'),
              ('BrentfordFC', 'UCAalMUm3LIf504ItA3rqfug', 'Brentford 官方频道'),
              ('LeedsUnited', 'UCyQcJHDN4uYfPa1DHzKVSnw', 'Leeds United 官方频道'),
              ('avfcofficial', 'UCICNP0mvtr0prFwGUQIABfQ', 'Aston Villa 官方频道')],
    'esp.1': [('realmadrid', 'UCWV3obpZVGgJ3j9FVhEjF2Q', 'Real Madrid 官方频道'),
              ('LALIGA', 'UCTv-XvfzLX3i4IGWAm4sbmA', 'LALIGA 官方频道'),
              ('ESPNFC', 'UC6c1z7bA__85CIWZ_jpCK-Q', 'ESPN FC（官方转播方）')],
}


@functools.lru_cache(maxsize=128)
def channel_highlight_catalog(handle, fetch, query=None):
    suffix = '/search?' + urlencode({'query': query}) if query else '/videos'
    data = json_script(fetch('https://www.youtube.com/@' + handle + suffix), 'ytInitialData')
    result = []
    def walk(obj):
        if isinstance(obj, dict):
            item = obj.get('lockupViewModel')
            if item:
                title = item.get('metadata', {}).get('lockupMetadataViewModel', {}).get('title', {}).get('content', '')
                if re.search(r'highlights|resumen|résumé|zusammenfassung|sintesi|özet|Week \d+ - Ligue 1', title, re.I):
                    result.append({'id': item.get('contentId'), 'title': title})
            item = obj.get('videoRenderer')
            if item:
                title = ''.join(r.get('text', '') for r in item.get('title', {}).get('runs', []))
                if re.search(r'highlights|resumen|résumé|zusammenfassung|sintesi|özet|Week \d+ - Ligue 1', title, re.I):
                    result.append({'id': item.get('videoId'), 'title': title})
            for child in obj.values(): walk(child)
        elif isinstance(obj, list):
            for child in obj: walk(child)
    walk(data)
    return result


def league_highlights(home, away, kickoff, fetch, slug):
    aliases = dict(ALIASES, **{'Internazionale': 'Inter', 'SC Paderborn 07': 'Paderborn',
        'Hamburg SV': 'Hamburger SV', 'Bayern Munich': 'FC Bayern', 'FC Cologne': 'Köln',
        '1. FC Union Berlin': 'Union Berlin', 'Paris Saint-Germain': 'Paris Saint-Germain',
        'Le Havre AC': 'Le Havre', 'Troyes': 'Troyes'})
    names = [key(aliases.get(team, team)) for team in (home, away)]
    for handle, channel_id, publisher in LEAGUE_CHANNELS.get(slug, []):
        if handle == 'realmadrid' and 'Real Madrid' not in (home, away):
            continue
        try:
            candidates = channel_highlight_catalog(handle, fetch)
            if not any(all(name in key(video['title']) for name in names) for video in candidates):
                candidates = channel_highlight_catalog(handle, fetch, home + ' ' + away)
            for video in candidates:
                if re.search(r'women|u-?19|youth|féminin|frauen', video['title'], re.I):
                    continue
                if not video['id'] or not all(name in key(video['title']) for name in names):
                    continue
                url = 'https://www.youtube.com/watch?v=' + video['id']
                player = json_script(fetch(url), 'ytInitialPlayerResponse')
                details = player.get('videoDetails', {})
                meta = player.get('microformat', {}).get('playerMicroformatRenderer', {})
                published = dt.datetime.fromisoformat(meta.get('publishDate', '').replace('Z', '+00:00'))
                if details.get('channelId') != channel_id or player.get('playabilityStatus', {}).get('status') != 'OK':
                    continue
                if not (kickoff <= published <= kickoff + dt.timedelta(days=2)):
                    continue
                if not all(name in key(details.get('title', '')) for name in names):
                    continue
                return [{'url': url, 'title': details['title'], 'publisher': publisher,
                         'channel_id': channel_id, 'published': published.isoformat()}]
        except Exception:
            continue
    return []


def official_video_pages(pages, fetch):
    """Accept reviewed official video pages only while their VideoObject remains valid.

    A news article, a thumbnail, or a bare player link cannot satisfy this gate.
    """
    from urllib.parse import urlsplit
    clips = []
    for page in pages:
        if urlsplit(page['url']).hostname != 'sport.sky.it':
            continue
        try:
            body = fetch(page['url'])
            for script in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', body, re.S):
                data = json.loads(script)
                entries = data if isinstance(data, list) else [data]
                for entry in entries:
                    if entry.get('@type') != 'VideoObject' or entry.get('name') != page['title']:
                        continue
                    if urlsplit(entry.get('embedUrl', '')).hostname != 'player.sky.it':
                        continue
                    published = dt.datetime.fromisoformat(entry['uploadDate'])
                    if published.strftime('/%Y/%m/%d/') not in page['url']:
                        continue
                    clips.append(dict(page, published=published.isoformat(), embed_url=entry['embedUrl']))
        except Exception:
            continue
    return clips
