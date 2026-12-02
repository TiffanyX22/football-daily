"""Public official match photos and licensed broadcaster highlight discovery."""
import datetime as dt
import functools
import html
import json
import re
import unicodedata
from urllib.parse import urlencode
from xml.etree import ElementTree
from zoneinfo import ZoneInfo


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
def uefa_match_urls(fetch):
    body = fetch('https://www.uefa.com/uefachampionsleague/')
    return list(dict.fromkeys('https://www.uefa.com' + path for path in
                             re.findall(r'(/uefachampionsleague/match/\d+--[a-z0-9-]+/)', body)))


UEFA_BASE = 'https://www.uefa.com/uefachampionsleague/'


@functools.lru_cache(maxsize=8)
def uefa_fixture_list(day, fetch):
    params = {'competitionId': 1, 'seasonYear': day.year + (day.month >= 7),
              'fromDate': day.isoformat(), 'toDate': day.isoformat(), 'limit': 100, 'offset': 0}
    return json.loads(fetch('https://match.uefa.com/v5/matches?' + urlencode(params)))


def uefa_fixture(home, away, kickoff, score, fetch):
    """Join the official men's UCL fixture to the saved opponents, kickoff and score."""
    def same_team(name, team):
        translations = team.get('translations', {})
        official = [team.get('internationalName', '')]
        official.extend(translations.get(k, {}).get('EN', '') for k in ('displayName', 'displayOfficialName'))
        known = [name, ALIASES.get(name, name), *VIDEO_NAMES.get(name, [])]
        return bool({key(n) for n in known} & {key(n) for n in official if n})

    try:
        day = kickoff.astimezone(dt.timezone.utc).date()
        for match in uefa_fixture_list(day, fetch):
            if match.get('status') != 'FINISHED' or str(match['competition']['id']) != '1':
                continue
            start = dt.datetime.fromisoformat(match['kickOffTime']['dateTime'].replace('Z', '+00:00'))
            goals = match['score']['total']
            if start != kickoff or f"{goals['home']}–{goals['away']}" != score or not str(match['id']).isdigit():
                continue
            if same_team(home, match['homeTeam']) and same_team(away, match['awayTeam']):
                return match
    except (KeyError, ValueError, TypeError, OSError):
        pass
    return None


@functools.lru_cache(maxsize=6)
def uefa_video_cards(index, fetch):
    cards = []
    for path, card in re.findall(r'<a\b[^>]*\bhref="(/uefachampionsleague/video/(?:highlights/)?[a-z0-9-]+/)"[^>]*>(.*?)</a>',
                                 fetch(index), re.S | re.I):
        stamp = re.search(r'"targetDate"\s*:\s*"([^"]+)"', html.unescape(card))
        if stamp and '--champions-league-highlights-' in path:
            cards.append((path, stamp[1]))
    return cards


def uefa_highlights(fixture, finished, score, fetch):
    sides = [fixture[side]['internationalName'] for side in ('homeTeam', 'awayTeam')]
    expected = key('Champions League highlights ' + score.join(sides))
    for index in (UEFA_BASE, UEFA_BASE + 'video/highlights/'):
        try:
            cards = uefa_video_cards(index, fetch)
        except (OSError, ValueError):
            continue
        for path, stamp in cards:
            video_id, slug = path.rstrip('/').rsplit('/', 1)[-1].split('--', 1)
            if key(slug) != expected:
                continue
            try:
                published = dt.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                if not finished <= published <= finished + dt.timedelta(days=3):
                    continue
                url = 'https://www.uefa.com' + path
                page = fetch(url)
                for raw in re.findall(r'\btrackVars\s*=\s*({[^;]+?});', page):
                    video = json.loads(raw)
                    title = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m[1], 16)), video.get('videoTitle', ''))
                    if video.get('videoID') != video_id or key(title) != expected:
                        continue
                    if int(video.get('videoLength', 0)) > 0 and f'"selectedVideoId":"{video_id}--' in html.unescape(page):
                        return [{'url': url, 'title': title, 'publisher': 'UEFA 官方集锦',
                                 'published': published.isoformat()}]
            except (OSError, ValueError, TypeError):
                continue
    return []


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


def uefa_photos(home, away, kickoff, finished, fetch, reviewed_url=None, limit=2, focus=None, fixture=None):
    try:
        names = [key(ALIASES.get(n, n)) for n in (home, away)]
        url = reviewed_url or next((u for u in uefa_match_urls(fetch) if all(n in key(u.split('--')[-1]) for n in names)), None)
        if not url:
            return []
        body = fetch(url)
        official_sides = [fixture[side]['internationalName'] for side in ('homeTeam', 'awayTeam')] if fixture else []
        photos = []
        for raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', body, re.S):
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if data.get('@type') != 'LiveBlogPosting':
                continue
            if fixture and not re.search(r'/match/' + str(fixture['id']) + r'(?:/|--)', data.get('mainEntity', {}).get('url', '')):
                continue
            posts = data.get('liveBlogUpdate', [])
            if fixture and not focus:
                # Prefer agency photographs explicitly naming the current season and matchday.
                md = fixture.get('matchday', {}).get('name', '').lower()
                season = int(fixture['seasonYear'])
                season_tag = f'{season - 1}_{str(season)[-2:]}'
                def current_fixture_photo(post):
                    return any(shows_match(image, *official_sides) and season_tag in image and md in image.lower()
                               for image in image_urls(post.get('image')))
                posts = sorted(posts, key=current_fixture_photo, reverse=True)
            for post in posts:
                for image in image_urls(post.get('image')):
                    if not image.startswith('https://editorial.uefa.com/resources/'):
                        continue
                    # Exclude player-card cutouts, training, and prior-match photos.
                    if not image.lower().endswith(('.jpg', '.jpeg')):
                        continue
                    published = dt.datetime.fromisoformat(post['datePublished'].replace('Z', '+00:00'))
                    # Gallery mode (limit > 2) also keeps full-time celebrations posted soon after the whistle.
                    exact_file = bool(fixture and shows_match(image, *official_sides))
                    if fixture and not focus and not exact_file:
                        caption = ' ' + key_spaced(html.unescape(post_text(post))) + ' '
                        if not re.search(r'/gettyimages-\d+', image, re.I) or not any(
                                ' ' + key_spaced(n) + ' ' in caption for n in official_sides + [home, away]):
                            continue
                    if not kickoff <= published <= finished + (POST_MATCH if limit > 2 or exact_file else dt.timedelta(0)):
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
    'uefa.champions': [('cbssportsgolazo', 'UCET00YnetHT7tOpu12v8jxg', 'CBS Sports Golazo（官方转播方）')],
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


RFEF = ('RFEFutbol', 'UCQBxzdEPXjy05MtpfbdtMxQ', '西班牙足协 RFEF')
DFB = ('GermanFootball', 'UC7am34-1rGU_ky1vWYnoOJQ', '德国足协 German Football')
FA = ('TheFACup', 'UCChcWqwYXCEs657MQ00qVWA', 'The Emirates FA Cup')
FFF = ('FFF', 'UCeJlXGyEl7kBgQJKADAHM3A', '法国足协 FFF')
LEAGUE_CHANNELS.update({
    'eng.fa': [FA], 'eng.charity': [FA],
    'eng.league_cup': [('theEFL', 'UCCmo_NIuQR5eU4AvBa6sEQQ', 'English Football League')],
    'ger.dfb_pokal': [DFB, ('fcbayern', 'UCZkcxFIsqW5htimoUQKA0iA', 'FC Bayern 官方频道')],
    'ger.super_cup': LEAGUE_CHANNELS['ger.1'],
    'ita.coppa_italia': LEAGUE_CHANNELS['ita.1'], 'ita.super_cup': LEAGUE_CHANNELS['ita.1'],
    'esp.copa_del_rey': [RFEF], 'esp.super_cup': [RFEF],
    'fra.coupe_de_france': [FFF], 'fra.super_cup': LEAGUE_CHANNELS['fra.1'],
})
CUP_VIDEO_TITLES = {
    'eng.fa': ('facup',), 'eng.charity': ('communityshield',), 'eng.league_cup': ('carabaocup', 'leaguecup'),
    'ger.dfb_pokal': ('dfbpokal', 'germancup'), 'ger.super_cup': ('supercup', 'superpokal'),
    'ita.coppa_italia': ('coppaitalia',), 'ita.super_cup': ('supercoppa',),
    'esp.copa_del_rey': ('copadelrey',), 'esp.super_cup': ('supercopa',),
    'fra.coupe_de_france': ('coupedefrance',), 'fra.super_cup': ('tropheedeschampions',),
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


VIDEO_NAMES = {
    'Atlético Madrid': ['Atleti'], 'Paris Saint-Germain': ['PSG', 'Paris'],
    'Hertha Berlin': ['Hertha BSC'], 'Gimnástica Torrelavega': ['RS Gimnástica'],
    'AC Milan': ['Milan'], 'Internazionale': ['Inter', 'Inter Milan'], 'SC Paderborn 07': ['Paderborn'],
    'Hamburg SV': ['Hamburger SV'], 'Bayern Munich': ['Bayern', 'FC Bayern', 'Bayern München'],
    'FC Cologne': ['Köln'], '1. FC Union Berlin': ['Union Berlin'],
    'Le Havre AC': ['Le Havre'], 'Borussia Mönchengladbach': ["M'gladbach", 'Gladbach'],
    'AS Roma': ['Roma'], 'Manchester United': ['Man United', 'Man Utd'],
    'Manchester City': ['Man City'], 'Sporting CP': ['Sporting Lisbon', 'Sporting CP'],
    'Slavia Prague': ['Slavia Praha'], 'Shakhtar Donetsk': ['Shakhtar'],
    'AFC Bournemouth': ['Bournemouth'], 'Brighton & Hove Albion': ['Brighton'],
    'Tottenham Hotspur': ['Tottenham'], 'Newcastle United': ['Newcastle'],
    'Racing Santander': ['Racing Club', 'Racing de Santander'], 'Celta Vigo': ['Celta'],
    'VfB Stuttgart': ['Stuttgart'], 'Viking FK': ['Viking'], 'Sabah FK': ['Sabah'],
}


@functools.lru_cache(maxsize=32)
def channel_feed(channel_id, fetch):
    root = ElementTree.fromstring(fetch('https://www.youtube.com/feeds/videos.xml?channel_id=' + channel_id))
    if root.findtext('{*}channelId') not in (channel_id, channel_id.removeprefix('UC')):
        return []
    return [(item.findtext('{*}videoId'), item.findtext('{*}title', ''), item.findtext('{*}published', ''))
            for item in root.findall('{*}entry') if item.findtext('{*}channelId') == channel_id]


def feed_highlight(channel_id, handle, publisher, kickoff, matches_title, fetch):
    """Cross-check a timestamped official channel entry against YouTube's public video embed."""
    try:
        entries = channel_feed(channel_id, fetch)
    except (OSError, ValueError, ElementTree.ParseError):
        return []
    for video_id, title, timestamp in entries:
        if not matches_title(title) or not re.search(r'highlights|resumen|résumé|zusammenfassung|sintesi|özet|Week \d+ - Ligue 1', title, re.I):
            continue
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id or ''):
            continue
        try:
            published = dt.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            if not kickoff <= published <= kickoff + dt.timedelta(days=2):
                continue
            url = 'https://www.youtube.com/watch?v=' + video_id
            metadata = json.loads(fetch('https://www.youtube.com/oembed?' + urlencode({'url': url, 'format': 'json'})))
            authors = {f'https://www.youtube.com/@{handle}'.casefold(), f'https://www.youtube.com/channel/{channel_id}'.casefold()}
            if metadata.get('type') != 'video' or metadata.get('author_url', '').rstrip('/').casefold() not in authors:
                continue
            if html.unescape(metadata.get('title', '')) != html.unescape(title):
                continue
            return [{'url': url, 'title': title, 'publisher': publisher,
                     'channel_id': channel_id, 'published': published.isoformat()}]
        except (OSError, ValueError, TypeError):
            continue
    return []


@functools.lru_cache(maxsize=16)
def rfef_round_tables(day, fetch):
    base = 'https://rfef.es'
    index = fetch(base + '/es/noticias/competiciones-masculinas/copa-del-rey')
    links = dict.fromkeys(re.findall(r'href="(/es/noticias/[a-z0-9-]+)"', index))
    tables = []
    for path in [p for p in links if any(w in p for w in ('resumen', 'eliminatoria', 'copa-'))][:12]:
        page = fetch(base + path)
        stamp = re.search(r'\b(\d\d/\d\d/\d{4})\s*-\s*\d\d:\d\d', page)
        if not stamp or abs((dt.datetime.strptime(stamp[1], '%d/%m/%Y').date() - day).days) > 3:
            continue
        tables.extend((base + path, row) for row in re.findall(r'<tr\b[^>]*>.*?</tr>', page, re.I | re.S))
    return tables


def rfef_highlight(kickoff, matches_title, fetch):
    day = kickoff.astimezone(ZoneInfo('Europe/Madrid')).date()
    months = 'enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split()
    day_text = rf'\b0?{day.day} de {months[day.month - 1]}\b'
    for article, row in rfef_round_tables(day, fetch):
        cells = re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.I | re.S)
        if len(cells) != 3:
            continue
        date, game = [html.unescape(re.sub('<[^>]+>', ' ', cell)) for cell in cells[:2]]
        if not re.search(day_text, date, re.I) or not matches_title('Copa del Rey ' + game):
            continue
        video = re.search(r'href="https://(?:youtu\.be/|www\.youtube\.com/watch\?v=)([\w-]{11})[?&"]', cells[2])
        if not video:
            continue
        url = 'https://www.youtube.com/watch?v=' + video[1]
        meta = json.loads(fetch('https://www.youtube.com/oembed?' + urlencode({'url': url, 'format': 'json'})))
        title = html.unescape(meta.get('title', ''))
        author = meta.get('author_url', '').rstrip('/').lower()
        if (meta.get('type') == 'video' and author in {f'https://www.youtube.com/@{RFEF[0]}'.lower(),
                f'https://www.youtube.com/channel/{RFEF[1]}'.lower()} and 'resumen' in title.lower() and matches_title(title)):
            return [{'url': url, 'title': title, 'publisher': RFEF[2], 'channel_id': RFEF[1], 'source': article}]
    return []


def league_highlights(home, away, kickoff, fetch, slug):
    terms = [{key_spaced(name) for name in [team, ALIASES.get(team, team), *VIDEO_NAMES.get(team, [])]}
             for team in (home, away)]

    def matches_title(title):
        cup = CUP_VIDEO_TITLES.get(slug)
        if cup and not any(term in key(title) for term in cup):
            return False
        if re.search(r"women|u[- ]?(?:17|19|21|23)\b|youth|féminin|frauen|classic|throwback", title, re.I):
            return False
        words = ' ' + key_spaced(title) + ' '
        for team, names in zip((home, away), terms):
            team_words = words.replace(' inter milan ', ' ') if team == 'AC Milan' else words
            if not any(f' {name} ' in team_words for name in names):
                return False
        return True

    for handle, channel_id, publisher in LEAGUE_CHANNELS.get(slug, []):
        if handle == 'realmadrid' and 'Real Madrid' not in (home, away):
            continue
        clip = feed_highlight(channel_id, handle, publisher, kickoff, matches_title, fetch)
        if clip:
            return clip
        seen = set()
        # A stale or unplayable front-page candidate must not suppress the match search.
        for query in (None, home + ' ' + away):
            try:
                candidates = channel_highlight_catalog(handle, fetch, query)
            except Exception as exc:
                print(f'Highlight catalog {handle}: {type(exc).__name__}')
                continue
            for video in candidates:
                video_id = video['id']
                if not video_id or video_id in seen or not matches_title(video['title']):
                    continue
                seen.add(video_id)
                url = 'https://www.youtube.com/watch?v=' + video_id
                try:
                    player = json_script(fetch(url), 'ytInitialPlayerResponse')
                    details = player.get('videoDetails', {})
                    meta = player.get('microformat', {}).get('playerMicroformatRenderer', {})
                    published = dt.datetime.fromisoformat(meta.get('publishDate', '').replace('Z', '+00:00'))
                    if details.get('channelId') != channel_id or player.get('playabilityStatus', {}).get('status') != 'OK':
                        continue
                    if not (kickoff <= published <= kickoff + dt.timedelta(days=2)) or not matches_title(details.get('title', '')):
                        continue
                    return [{'url': url, 'title': details['title'], 'publisher': publisher,
                             'channel_id': channel_id, 'published': published.isoformat()}]
                except (OSError, ValueError, TypeError) as exc:
                    print(f'Highlight verification {handle}/{video_id}: {type(exc).__name__}')
    if slug == 'esp.copa_del_rey':
        try:
            return rfef_highlight(kickoff, matches_title, fetch)
        except (OSError, ValueError, TypeError) as exc:
            print(f'RFEF official highlights: {type(exc).__name__}')
    return []


def official_video_pages(pages, fetch):
    """Accept reviewed official video pages only while their VideoObject remains valid.

    A news article, a thumbnail, or a bare player link cannot satisfy this gate.
    """
    from urllib.parse import urlsplit
    clips = []
    publishers = {
        'sport.sky.it': ('player.sky.it', '/%Y/%m/%d/'),
        'www.acmilan.com': ('www.dailymotion.com', '/%Y-%m-%d/'),
    }
    for page in pages:
        publisher = urlsplit(page['url'])
        if publisher.scheme != 'https' or publisher.hostname not in publishers:
            continue
        try:
            body = fetch(page['url'])
            for script in re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', body, re.S):
                data = json.loads(script)
                entries = data if isinstance(data, list) else [data]
                for entry in entries:
                    if entry.get('@type') != 'VideoObject' or entry.get('name') != page['title']:
                        continue
                    host, date_format = publishers[publisher.hostname]
                    embed = urlsplit(entry.get('embedUrl', ''))
                    if embed.scheme != 'https' or embed.hostname != host:
                        continue
                    if publisher.hostname == 'www.acmilan.com' and not re.fullmatch(r'/embed/video/[A-Za-z0-9]+', embed.path):
                        continue
                    published = dt.datetime.fromisoformat(entry['uploadDate'])
                    if published.strftime(date_format) not in publisher.path:
                        continue
                    clips.append(dict(page, published=published.isoformat(), embed_url=entry['embedUrl']))
        except Exception:
            continue
    return clips
