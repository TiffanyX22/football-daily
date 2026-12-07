"""Match-specific full-time and photograph evidence from ARD and BBC Sport."""
import datetime as dt
import functools
import html
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fixture_recap import team_names
from media import key_spaced

ARD = 'https://www.sportschau.de'
BBC = 'https://www.bbc.com'
ARD_LEAGUES = {'ger.dfb_pokal': 'deutschland-dfb-pokal', 'ger.1': 'deutschland-bundesliga',
               'ger.super_cup': 'deutschland-supercup', 'eng.fa': 'england-fa-cup',
               'eng.1': 'england-premier-league', 'esp.1': 'spanien-primera-division',
               'esp.copa_del_rey': 'spanien-copa-del-rey', 'ita.1': 'italien-serie-a',
               'fra.1': 'frankreich-ligue-1', 'uefa.champions': 'uefa-champions-league'}
ALIASES = {'Bayer Leverkusen': ['Bayer 04 Leverkusen'], 'Milton Keynes Dons': ['MK Dons'], 'Wimborne Town': ['Wimborne'], 'Kaiserslautern': ['1. FC Kaiserslautern'],
           'Bayern Munich': ['Bayern München', 'FC Bayern München'], 'Eintracht Frankfurt': ['E. Frankfurt']}
BBC_COMPETITIONS = {
    'eng.1': ['Premier League'], 'eng.fa': ['FA Cup'], 'eng.league_cup': ['League Cup', 'EFL Cup', 'Carabao Cup'],
    'eng.charity': ['Community Shield', 'FA Community Shield'], 'esp.1': ['La Liga', 'Spanish La Liga'],
    'ger.1': ['Bundesliga', 'German Bundesliga'], 'ita.1': ['Serie A', 'Italian Serie A'],
    'fra.1': ['Ligue 1', 'French Ligue 1'], 'uefa.champions': ['UEFA Champions League', 'Champions League'],
    'esp.copa_del_rey': ['Copa del Rey', 'Spanish Copa del Rey'], 'ger.dfb_pokal': ['German Cup', 'DFB Pokal'],
    'fra.coupe_de_france': ['French Cup', 'Coupe de France'], 'ita.coppa_italia': ['Coppa Italia'],
    'esp.super_cup': ['Spanish Super Cup'], 'fra.super_cup': ['French Super Cup'], 'ita.super_cup': ['Italian Super Cup'],
    'ger.super_cup': ['German Super Cup'], 'fifa.world': ['FIFA World Cup'], 'uefa.euro': ['UEFA European Championship'],
    'fifa.friendly': ['International Friendlies', 'International Friendly', 'Friendlies'],
    'uefa.nations': ['UEFA Nations League'], 'conmebol.america': ['Copa America'], 'concacaf.gold': ['Gold Cup'],
    'caf.nations': ['Africa Cup of Nations'], 'afc.asian.cup': ['Asian Cup'], 'concacaf.nations.league': ['CONCACAF Nations League'],
    'fifa.confederations': ['FIFA Confederations Cup'],
}
for region, name in [('uefa', 'European'), ('afc', 'Asian'), ('caf', 'African'), ('conmebol', 'South American'),
                     ('concacaf', 'CONCACAF'), ('ofc', 'Oceanian')]:
    BBC_COMPETITIONS['fifa.worldq.' + region] = [name + ' World Cup Qualifying', 'World Cup Qualifying - ' + name]


def names(team):
    return (team_names(team) | {key_spaced(n) for n in ALIASES.get(team, [])}) - {''}


def timestamp(value):
    parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not parsed.tzinfo:
        raise ValueError('Missing timezone')
    return parsed


def schemas(page):
    for script in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(script)
        except ValueError:
            continue
        items = data.get('@graph', [data]) if isinstance(data, dict) else data
        if isinstance(items, list):
            yield from (obj for obj in items if isinstance(obj, dict))


@functools.lru_cache(maxsize=24)
def ard_index(slug, fetch):
    return fetch(f'{ARD}/live-und-ergebnisse/fussball/{ARD_LEAGUES[slug]}/spiele-und-ergebnisse/')


@functools.lru_cache(maxsize=192)
def ard_fixture(slug, home, away, kickoff, score, fetch):
    if slug not in ARD_LEAGUES:
        return None
    page = ard_index(slug, fetch)
    for row in re.findall(r'<li\b[^>]*data-match_id=[^>]*>.*?</li>', page, re.S):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', row.split('>', 1)[0]))
        if attrs.get('data-gender') != 'male' or 'finished' not in attrs.get('class', '').split():
            continue
        if not attrs.get('data-datetime') or not attrs.get('data-datetime_end') or timestamp(attrs['data-datetime']) != kickoff:
            continue
        result = re.findall(r'class="match-result match-result-0">(\d+)</div>', row)
        if '–'.join(result) != score:
            continue
        labels = [re.findall(r'class="team-(?:short)?name team-(?:short)?name-' + side + r'[^"]*">([^<]+)', row)
                  for side in ['home', 'away']]
        if not all(names(team).intersection(key_spaced(html.unescape(label)) for label in group)
                   for team, group in zip([home, away], labels)):
            continue
        link = re.search(r'href="(/live-und-ergebnisse/[^"]*/ma\d+/[^"]+/liveticker)"', row)
        end = timestamp(attrs['data-datetime_end'])
        if link and kickoff < end and end <= dt.datetime.now(dt.timezone.utc):
            return {'kind': 'whistle', 'at': end, 'url': ARD + link[1], 'labels': labels}
    return None


@functools.lru_cache(maxsize=192)
def ard_photo(slug, home, away, kickoff, score, fetch):
    game = ard_fixture(slug, home, away, kickoff, score, fetch)
    if not game:
        return None
    page = ard_index(slug, fetch)
    team_labels = [names(team) | {key_spaced(v) for v in group} for team, group in zip([home, away], game['labels'])]
    links = dict.fromkeys(re.findall(r'https://www\.sportschau\.de/fussball/[^"<>\s]+?\.html', page))
    for url in links:
        words = ' ' + key_spaced(urlsplit(url).path) + ' '
        if not all(any(f' {n} ' in words for n in group) for group in team_labels):
            continue
        for article in schemas(fetch(url)):
            if article.get('@type') != 'NewsArticle' or article.get('mainEntityOfPage') != url:
                continue
            clubs = {key_spaced(tag.get('name', '')) for tag in article.get('about', []) if '/vereine/' in tag.get('sameAs', '')}
            if not all(group & clubs for group in team_labels):
                continue
            if not game['at'] <= timestamp(article['datePublished']) <= game['at'] + dt.timedelta(days=2):
                continue
            for img in article.get('image', []):
                caption, src = img.get('description', ''), img.get('url', '')
                # Require an editorial match-action caption, not a generic player portrait.
                if (src.startswith('https://images.sportschau.de/image/') and img.get('author')
                        and not re.search(r'archiv|training|symbolbild', caption, re.I)
                        and re.search(r'torjubel|torschuss|zweikampf|torschütze|kopfball|elfmeter|parade|jubelt|grätsche', caption, re.I)):
                    return dict(url=src, caption=caption, source=url, credit=img['author'] + ' / ARD', kind='match_photo')
    return None


@functools.lru_cache(maxsize=8)
def bbc_scores(day, fetch):
    page = fetch(f'{BBC}/sport/football/scores-fixtures/{day}')
    games = []
    for path, body in re.findall(r'<a\b[^>]*href="(/sport/football/live/[a-z0-9]+)"[^>]*>(.*?)</a>', page, re.S):
        scoreline = re.search(r'>([^<>]+?) (\d+)\s*,\s*([^<>]+?) (\d+) (?:at )?(?:Full time|After Extra Time|Full time after extra time)<', body, re.I)
        if scoreline:
            h, a, v, b = [html.unescape(t).strip() for t in scoreline.groups()]
            games.append((key_spaced(h), key_spaced(v), a + '–' + b, BBC + path))
    return games


@functools.lru_cache(maxsize=32)
def bbc_fixture(slug, home, away, kickoff, score, fetch):
    if slug not in BBC_COMPETITIONS:
        return None
    board = bbc_scores(kickoff.astimezone(ZoneInfo('Europe/London')).date(), fetch)
    for h, a, result, url in board:
        if result != score or h not in names(home) or a not in names(away):
            continue
        page = fetch(url)
        for article in schemas(page):
            event = article.get('about') or {}
            if article.get('@type') != 'NewsArticle' or not isinstance(event, dict) or event.get('@type') != 'SportsEvent':
                continue
            competitors = [key_spaced(t['name']) for t in event.get('competitor', [])]
            league = event.get('name', '').rsplit(' | ', 1)[-1]
            if (competitors != [h, a] or key_spaced(league) not in {key_spaced(n) for n in BBC_COMPETITIONS[slug]}
                    or timestamp(event['startDate']) != kickoff or not event.get('endDate')):
                continue
            end = timestamp(event['endDate'])
            if kickoff < end <= dt.datetime.now(dt.timezone.utc):
                return {'kind': 'whistle', 'at': end, 'url': url, 'page': page}
    return None


def model_blocks(tree, kind):
    for block in tree.get('blocks', []):
        model = block.get('model', {})
        if block.get('type') == kind:
            yield model
        else:
            yield from model_blocks(model, kind)


def bbc_stream(page):
    marker = 'window.__INITIAL_DATA__='
    if marker not in page:
        return {}, {}, {}
    encoded, _ = json.JSONDecoder().raw_decode(page.split(marker, 1)[1])
    data = json.loads(encoded)['data']
    header = next((v['data']['sportDataEvent'] for k, v in data.items()
                   if k.startswith('live-header?') and v['data'].get('sportDataEvent')), {})
    stream = next((v['data'] for k, v in data.items() if k.startswith('stream?')), {})
    article = next((v['data'].get('metadata', {}) for k, v in data.items() if k.startswith('article?')), {})
    return header, stream, article


def live_post_photo(posts, aliases, kickoff, finished, url):
    for post in posts:
        when = timestamp(post['dates']['firstPublished'])
        if not kickoff <= when <= finished + dt.timedelta(hours=1):
            continue
        heading = ' ' + key_spaced(' '.join(p.get('text', '') for p in model_blocks(post['header']['model'], 'paragraph'))) + ' '
        # A live blog may cover several fixtures. Only use an image inside a post labelled for both teams.
        if not all(any(n and f' {n} ' in heading for n in group) for group in aliases):
            continue
        for img in model_blocks(post['content']['model'], 'image'):
            src, caption = img.get('imageSrc', ''), img.get('altText', '')
            if (src.startswith('https://ichef.bbci.co.uk/') and img.get('copyright')
                    and re.search(r'match action|scor(?:es|ing)|shot|tackl|celebrat|header|in action|shoots|save|goalkeeper|challenge', caption, re.I)
                    and not re.search(r'archive|file photo|scoreboard|match stats|half-time stats|preview|training|graphic|last season', caption, re.I)):
                return dict(url=src, source=url, credit=img['copyright'] + ' / BBC Sport', caption=caption, kind='match_photo')
    return None


def bbc_report_photo(article, page, aliases, game, kickoff):
    image = article.get('indexImage') or {}
    alt = image.get('alt', '')
    published = article.get('lastPublished') or article.get('firstPublished')
    if not image.get('isEditorialImage') or not isinstance(published, (int, float)):
        return None
    if not kickoff.timestamp() <= published / 1000 <= (game['at'] + dt.timedelta(days=1)).timestamp():
        return None
    words = ' ' + key_spaced(alt) + ' '
    if not all(any(n and f' {n} ' in words for n in group) for group in aliases):
        return None
    if not re.search(r'match action|scor(?:ed|es|ing)|tackl|celebrat|shoots|header|saves|challenge', alt, re.I):
        return None
    if re.search(r'archive|file photo|last season|training|preview|graphic|previous meeting', alt, re.I):
        return None
    from bs4 import BeautifulSoup
    for raw in model_blocks(image, 'rawImage'):
        if not raw.get('copyrightHolder') or not raw.get('locator'):
            continue
        for el in BeautifulSoup(page, 'html.parser').find_all('img', alt=alt):
            src = el.get('src', '')
            if src.startswith('https://ichef.bbci.co.uk/') and raw['locator'] in urlsplit(src).path:
                return dict(url=src, caption=alt, credit=raw['copyrightHolder'] + ' / BBC Sport',
                            source=game['url'], kind='match_photo')
    return None


@functools.lru_cache(maxsize=192)
def bbc_photo(slug, home, away, kickoff, score, fetch):
    game = bbc_fixture(slug, home, away, kickoff, score, fetch)
    if not game:
        return None
    header, stream, article = bbc_stream(game['page'])
    aliases = []
    for side, team in [('home', home), ('away', away)]:
        entry = header.get(side, {})
        if key_spaced(entry.get('fullName', '')) not in names(team):
            return None
        aliases.append(names(team) | {key_spaced(entry.get('shortName', ''))})

    report = bbc_report_photo(article, game['page'], aliases, game, kickoff)
    if report:
        return report
    # Earlier pages contain in-game shots after post-match interviews fill page one.
    for number in range(1, min(stream.get('page', {}).get('total', 1), 6) + 1):
        url = game['url'] if number == 1 else game['url'] + '?page=' + str(number)
        if number > 1:
            _, stream, _ = bbc_stream(fetch(url))
            if stream.get('page', {}).get('index') != number:
                break
        posts = stream.get('results', [])
        photo = live_post_photo(posts, aliases, kickoff, game['at'], url)
        if photo:
            return photo
        if not posts or all(timestamp(p['dates']['firstPublished']) < kickoff for p in posts):
            break
    return None


def laliga_page(page):
    script = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    return json.loads(script[1])['props']['pageProps'] if script else {}


@functools.lru_cache(maxsize=4)
def laliga_results(fetch):
    page = fetch('https://www.laliga.com/en-GB/laliga-easports/results')
    props = laliga_page(page)
    links = set(re.findall(r'href="(/en-GB/match/[^"?#]+)"', page))
    return props.get('matches', []), links


def laliga_photo(slug, home, away, kickoff, score, fetch, usable=None):
    if slug != 'esp.1':
        return None
    matches, links = laliga_results(fetch)
    aliases = {'Racing Santander': ['R. Racing Club'], 'Deportivo': ['RC Deportivo'],
               'Villarreal': ['Villarreal CF'], 'Levante': ['Levante UD'], 'Celta Vigo': ['Celta']}
    def club_label(label):
        # League feeds vary in their use of Spanish legal and sporting suffixes.
        name = key_spaced(label)
        name = re.sub(r'^(?:(?:ca|cd|rcd|rc|cf|ud|club atletico) )+', '', name)
        name = re.sub(r' (?:(?:club de futbol|cf|fc|ud|sad) ?)+$', '', name)
        return name.replace('atletico de madrid', 'atletico madrid')

    def team_matches(team, side):
        official = {key_spaced(side.get(k) or '') for k in ('nickname', 'boundname', 'name')}
        expected = names(team) | {key_spaced(n) for n in aliases.get(team, [])}
        return bool(({club_label(n) for n in official} & {club_label(n) for n in expected}) - {''})
    for match in matches:
        if match.get('status') != 'FullTime' or timestamp(match['date']) != kickoff:
            continue
        if not team_matches(home, match['home_team']) or not team_matches(away, match['away_team']):
            continue
        if f"{match['home_score']}–{match['away_score']}" != score:
            continue
        path = '/en-GB/match/' + match['slug']
        if path not in links:
            continue
        url = 'https://www.laliga.com' + path
        detail = laliga_page(fetch(url))
        fixture = detail.get('match', {})
        if fixture.get('id') != match['id'] or fixture.get('status') != 'FullTime':
            continue
        day = kickoff.astimezone(ZoneInfo('Europe/Madrid')).strftime('%Y/%m/%d')
        attempted = set()
        for photo in detail.get('data', {}).get('images', []):
            src = (photo.get('resizes') or {}).get('xlarge', '')
            if (src.startswith(f'https://assets.laliga.com/assets/{day}/xlarge/')
                    and re.search(r'\.jpe?g$', photo.get('name', ''), re.I)):
                if src in attempted:
                    continue
                attempted.add(src)
                item = dict(url=src, source=url, credit='LALIGA', kind='match_photo',
                            caption=f'{home} {score} {away} · LALIGA 官方现场照')
                if usable is None or usable(item):
                    return item
                if len(attempted) >= 4:
                    break  # Leave time for independent sources if the league's image server is down.
    return None
