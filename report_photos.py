"""Discover a photograph in an official, dated first-team match report."""
import datetime as dt
import functools
import http.client
import json
from html import escape, unescape
import re
from urllib.parse import unquote, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from fixture_recap import team_names
from media import key_spaced

# Entries are publication indexes, independent of the date or fixture.
CLUB_NEWS = {
    'Port Vale': 'https://www.port-vale.co.uk/', 'Carlisle United': 'https://www.carlisleunited.co.uk/',
    'Exeter City': 'https://www.exetercityfc.co.uk/', 'Bristol Rovers': 'https://www.bristolrovers.co.uk/',
    'Grimsby Town': 'https://gtfc.co.uk/', 'Rochdale': 'https://rochdaleafc.co.uk/',
    'Colchester United': 'https://www.cu-fc.com/', 'Shrewsbury Town': 'https://www.shrewsburytown.com/',
    'Kidderminster Harriers': 'https://harriers.co.uk/news/',
    'Barnsley': 'https://www.barnsleyfc.co.uk/sitemap.xml', 'Reading': 'https://www.readingfc.co.uk/sitemap.xml',
    'Cheltenham Town': 'https://www.ctfc.com/sitemap.xml', 'Stevenage': 'https://www.stevenagefc.com/sitemap.xml',
    'Rotherham United': 'https://www.themillers.co.uk/sitemap.xml',
    'Leyton Orient': 'https://www.leytonorient.com/sitemap.xml',
    'York City': 'https://www.yorkcityfootballclub.co.uk/news/',
    'Lille': 'https://www.losc.fr/', 'Lens': 'https://www.rclens.fr/fr', 'AS Monaco': 'https://www.asmonaco.com/fr',
    'Paris FC': 'https://parisfc.fr/', 'Troyes': 'https://www.estac.fr/',
    'Stade Rennais': 'https://www.staderennais.com/', 'Nice': 'https://www.ogcnice.com/fr/',
    'Blackpool': 'https://www.blackpoolfc.co.uk/news/', 'Crewe Alexandra': 'https://www.crewealex.net/news/',
    'Luton Town': 'https://www.lutontown.co.uk/news/', 'AFC Fylde': 'https://www.afcfylde.co.uk/news/',
    'Plymouth Argyle': 'https://www.pafc.co.uk/',
}
# Other clubs using distinct names on the same verified publications.
ALIASES = {'FC Cologne': ['Köln', 'Koeln'], 'Borussia Mönchengladbach': ['Moenchengladbach'],
           'SC Freiburg': ['Sport-Club Freiburg'], 'Le Havre AC': ['Havre AC'], 'Lille': ['LOSC'], 'Troyes': ['ESTAC'], 'Lyon': ['Olympique Lyonnais'],
           'Stade Rennais': ['SRFC', 'Rennes'], 'Brest': ['Stade Brestois', 'Stade Brestois 29'],
           'Marseille': ['OM', 'Olympique de Marseille'],
           'Kidderminster Harriers': ['Harriers'], 'Grimsby Town': ['Mariners'], 'Rochdale': ['Dale'],
           'Barrow': ['Barrow AFC'], 'Ipswich Town': ['Ipswich'], 'Paris Saint-Germain': ['PSG']}
EXCLUDE = re.compile(r'\b(women|feminin|frauen|u ?(?:1[6789]|2[013])|academy|youth|'
                     r'preview|training|ticket|tickets|interview|highlights|presser|matchday guide|team news)\b')
REPORT = re.compile(r'\b(report|recap|defeat|win|progression|progress|fa cup|crashes out|eliminated|'
                    r'compte rendu|spielbericht|premier league match report)\b')


def labels(team):
    aliases = {*team_names(team), *(key_spaced(n) for n in ALIASES.get(team, []))}
    # Avoid generic suffixes that could match unrelated opponents.
    for name in tuple(aliases):
        short = re.sub(r'^(?:afc|fc|rc|sc|aj) | (?:afc|fc|town|united|county|athletic|albion)$', '', name)
        if len(short) >= 4 and short not in {'city', 'united', 'town', 'county', 'racing'}:
            aliases.add(short)
    return aliases - {''}


def mentions(text, choices):
    return any(' ' + value + ' ' in ' ' + text + ' ' for value in choices)


@functools.lru_cache(maxsize=64)
def index_links(index, fetch, cms=None):
    from bs4 import BeautifulSoup
    club = next((t for t in CLUB_CMS if CLUB_NEWS[t] == index), None)
    cms = cms or CLUB_CMS.get(club)
    if cms and not index.endswith('.xml'):
        api = f'https://news.cms.web.gc.{cms}/v2/search?sort=publishedDateTime%3Adesc&page.size=30'
        rows = [row.get('attributes', {}) for row in json.loads(fetch(api)).get('data', [])]
        return [(urljoin(index, row['postSlug']), row.get('postTitle', '')) for row in rows
                if row.get('postStatus') == 'Published' and row.get('postSlug', '').startswith('/news/')]
    page = fetch(index)
    if index.endswith('.xml'):
        return [(u, '') for u in dict.fromkeys(re.findall(r'<loc>(https://[^<]+)</loc>', page))]
    links = {}
    for a in BeautifulSoup(page, 'html.parser').select('a[href]'):
        parsed = urlsplit(urljoin(index, a['href']))
        if parsed.scheme != 'https' or parsed.hostname != urlsplit(index).hostname:
            continue
        url = parsed._replace(query='', fragment='').geturl()
        text = a.get_text(' ', strip=True)
        if len(text) >= len(links.get(url, '')):
            links[url] = text
    return list(links.items())


def candidates(index, teams, day, fetch, cms=None):
    ranked = []
    dates = [(day + dt.timedelta(days=i)) for i in (0, 1)]
    for url, title in index_links(index, fetch, cms):
        path = urlsplit(url).path
        if urlsplit(index).hostname == 'www.ogcnice.com' and '/fr/resume/' not in path:
            continue
        if not path.strip('/') or url.rstrip('/') == index.rstrip('/'):
            continue
        if urlsplit(url).hostname.removeprefix('www.') != urlsplit(index).hostname.removeprefix('www.'):
            continue
        dated = any(d.strftime('/%Y/%B/%d/').lower() in path.lower() or d.strftime('/%Y/%m/%d/') in path or str(d) in path for d in dates)
        if index.endswith('.xml') and not dated:
            continue
        words = key_spaced(unquote(path) + ' ' + title)
        if urlsplit(index).hostname == 'www.bundesliga.com' and 'spielbericht' in path:
            words = words.replace('spielbericht highlights', 'spielbericht')
        if EXCLUDE.search(words) or re.search(r'/(?:category|tags|fixtures|shop|videos?|club|tickets)/', path):
            continue
        named = sum(mentions(words, names) for names in teams)
        is_report = bool(REPORT.search(words) or re.search(r'(?<!\d)\d{1,2}[-–:]\d{1,2}(?!\d)', path + ' ' + title))
        if not (named == 2 or (is_report and (named or dated))):
            continue
        ranked.append((-(named * 3 + 2 * is_report + dated), url))
    return [url for _, url in sorted(ranked, key=lambda pair: pair[0])[:4]]


CLUB_CMS = {'Barnsley': 'barnsleyfcservices.co.uk', 'Reading': 'readingfcservices.co.uk',
            'Cheltenham Town': 'cheltenhamfcservices.co.uk', 'Stevenage': 'stevenagefcservices.co.uk',
            'Rotherham United': 'rotherhamunitedfcservices.co.uk', 'Leyton Orient': 'leytonorientfcservices.co.uk',
            'York City': 'yorkcityfcservices.co.uk', 'Blackpool': 'blackpoolfcservices.co.uk',
            'Crewe Alexandra': 'crewealexandrafcservices.co.uk', 'Luton Town': 'lutontownfcservices.co.uk',
            'AFC Fylde': 'afcfyldeservices.co.uk'}


def club_story(club, url, day, fetch, cms=None):
    """Read the published story and media records used by the club's public news page."""
    domain = cms or CLUB_CMS[club]
    path = urlsplit(url).path
    api = 'https://news.cms.web.gc.' + domain + '/v1/byslug?' + urlencode({'postSlug': path})
    for item in json.loads(fetch(api)).get('body') or []:
        if item.get('postStatus') != 'Published' or item.get('postSlug') != path:
            continue
        dates = {(day + dt.timedelta(days=i)).isoformat() for i in (0, 1)}
        if item.get('publishedDateTime', '')[:10] not in dates:
            continue
        widgets = [r.get('rowData', {}).get('widgetData', {}) for r in item.get('content', [])]
        story = ''.join(w['content'] for w in widgets if isinstance(w.get('content'), str))
        photos = [w['image'] for w in widgets if isinstance(w.get('image'), dict)]
        photos.append(item.get('imageData') or {})
        figures = []
        for image in photos:
            key = image.get('key', '')
            if (image.get('status') != 'ACTIVE' or image.get('savedTimestamp', '')[:10] not in dates
                    or not re.fullmatch(r'[a-zA-Z0-9-]+\.jpe?g', key)):
                continue
            src = f'https://images.gc.{domain}/fit-in/1440x1440/{key}'
            caption = image.get('altTag') or image.get('name') or ''
            figures.append(f'<figure><img src="{escape(src)}" alt="{escape(caption)}"></figure>')
        return ('<article class="m-article"><h1>' + escape(item['postTitle']) + '</h1>' + story
                + ''.join(figures) + '</article>')
    return ''


def date_matches(soup, url, day):
    # Use the article publication date. Next-day writeups must still identify the fixture.
    french_date = soup.select_one('.title_footer_date')
    if french_date:
        months = ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet',
                  'août', 'septembre', 'octobre', 'novembre', 'décembre')
        dates = [day, day + dt.timedelta(days=1)]
        return any(re.match(rf'^0?{d.day} {months[d.month - 1]} {d.year}\b',
                            french_date.get_text(' ', strip=True).lower()) for d in dates)
    stamp = soup.select_one('.m-article__date [data-timestamp]')
    if stamp and re.fullmatch(r'\d{10}', stamp['data-timestamp']):
        publication = dt.datetime.fromtimestamp(int(stamp['data-timestamp']), ZoneInfo('Europe/London')).date()
        return publication in (day, day + dt.timedelta(days=1))
    published = soup.select_one('meta[property="article:published_time"]')
    if published and re.match(r'\d{4}-\d\d-\d\d', published.get('content', '')):
        return published['content'][:10] in {str(day), str(day + dt.timedelta(days=1))}
    for offset in (0, 1):
        d = day + dt.timedelta(days=offset)
        if str(d) in url or d.strftime('/%Y/%m/%d/') in url or d.strftime('/%Y/%B/%d/').lower() in url.lower() or d.strftime('%Y%m%d') in url:
            return True
        for el in soup.select('meta[property="article:published_time"], time, .m-article__date, .Article'):
            value = el.get('content') or el.get('datetime') or el.get_text(' ', strip=True)[:90]
            if any(stamp in value for stamp in (str(d), d.strftime('%d/%m/%Y'), d.strftime('%d.%m.%Y'))):
                return True
            pattern = rf'\b0?{d.day}(?:st|nd|rd|th)?\s+{d:%B}(?:\s+{d.year}\b|\s*$)'
            if re.search(pattern, value, re.I):
                # A day/month-only label needs the matching year/month on this article's images.
                if str(d.year) in value or soup.select_one(f'img[src*="/{d:%Y-%m}/"]'):
                    return True
    return False


def picture(soup, article, url, club, home, away, usable):
    meta = soup.select_one('meta[property="og:image"]')
    # The editorial body precedes social sharing images, which are often score graphics.
    selector = {
        'Nice': '.article_content img[src*="ogcnice-assets.com/images/"], .article-body img[src*="ogcnice-assets.com/images/"]',
        'Troyes': 'article.post > header img[src*="/wp-content/uploads/"]',
        'Stade Rennais': 'article picture img[src*="/private/"], article img[src*="/styles/"][src*="/private/"]',
        'DNA': 'article img[alt][src*="cdn-s-www.dna.fr/images/"][src*="/NW_detail/"]',
        'Paris FC': 'article img[data-src][alt], main article img[alt][src*="/wp-content/uploads/"]',
        'Bundesliga': 'article.bl-article img[alt][src*="assets.bundesliga.com/contender/"]',
        'The Guardian': 'article figure img[alt][src*="i.guim.co.uk"]',
        'AS Monaco': 'main img[src*="/media/"][src*="_asm_"], main img[src*="/media/"][src*="asm_"]',
        'Lens': 'main img[src*="/media/"][src*="compte_rendu"]',
        'Lille': 'article img[src*="/inline-images/"]',
        'Kidderminster Harriers': 'article img[src*="touchline-uploads/kidderminsterharriers/"]',
    }.get(club, '.m-article figure img, .m-article img, main img[src*="/fit-in/1440x1440/"], main picture img[srcset]')
    options = []
    for img in soup.select(selector):
        if club == 'Paris FC' and img.get('alt') != article:
            continue
        src = img.get('data-src') or img.get('src') or (img.get('srcset') or '').split(' ')[0]
        options.append((src, img.get('alt', '')))
    if meta and club not in {'DNA', 'Bundesliga', 'The Guardian', 'Lille', 'Lens', 'AS Monaco', 'Kidderminster Harriers'}:
        options.append((meta.get('content'), ''))
    for src, alt in options:
        if not src:
            continue
        src = urljoin(url, src)
        path = unquote(urlsplit(src).path).lower()
        club_image = (club == 'Shrewsbury Town' and src.startswith('https://www.shrewsburytown.com/api/r2-upload?key=')
                      or club == 'Colchester United' and src.startswith('https://www.cu-fc.com/_resx/imageresource/'))
        if urlsplit(src).scheme != 'https' or not club_image and not re.search(r'\.(jpe?g|webp)(?:$|/)', path):
            continue
        if re.search(r'badge|crest|sponsor|logo|highlights?|promo|ticket|illustrat|graphic|scorecard|supporter|/og-default|archive|placeholder', path + ' ' + alt.lower()):
            continue
        if club == 'The Guardian' and not alt:
            continue
        if club == 'DNA':
            words = key_spaced(alt)
            if not ('photo' in words and 'racing' in words and mentions(words, labels(away if home == 'Strasbourg' else home))):
                continue
            if re.search(r'\b20\d\d\b|archive|saison derni', alt, re.I):
                continue
        photo = {'url': src, 'source': url, 'credit': club, 'caption': alt or article, 'kind': 'match_photo'}
        if usable is None or usable(photo):
            return photo


def report_photo(url, club, home, away, score, day, fetch, scorers=(), usable=None, competition='eng.fa', cms=None):
    from bs4 import BeautifulSoup
    if club == 'Nice' and '/fr/resume/' not in urlsplit(url).path:
        return None
    page = club_story(club, url, day, fetch, cms) if cms or club in CLUB_CMS else fetch(url)
    soup = BeautifulSoup(page, 'html.parser')
    h1 = soup.select_one('h1.article_title') or soup.select_one('h1')
    if not h1 or not date_matches(soup, url, day):
        return
    title = h1.get_text(' ', strip=True)
    if EXCLUDE.search(key_spaced(title)):
        return
    root = soup.select_one('article.bl-article, article.m-article, .elementor-widget-theme-post-content, .Article, .article-body') or h1.find_parent('article') or soup.select_one('main') or soup
    desc = soup.select_one('meta[property="og:description"]')
    main_text = root.get_text(' ', strip=True)
    lead = title + ' ' + (desc.get('content', '') if desc else '') + ' ' + main_text[:3000]
    # A club can describe itself as "we"; the other side must also be in its report.
    named = key_spaced(lead)
    if not all(team == club or mentions(named, labels(team)) for team in (home, away)):
        return
    h, a = score.split('–')
    scoreline = rf'(?<!\d)(?:{h}\s*[-–:]\s*{a}|{a}\s*[-–:]\s*{h})(?!\d)'
    title_score = re.search(r'(?<!\d)(\d+)\s*[-–:]\s*(\d+)(?!\d)', title)
    if title_score:
        before, after = key_spaced(title[:title_score.start()]), key_spaced(title[title_score.end():])
        for first, second, expected in ((home, away, (h, a)), (away, home, (a, h))):
            if mentions(before, labels(first)) and mentions(after, labels(second)) and title_score.groups() != expected:
                return None
    ordered = key_spaced(title)
    named_scores = (any(n + ' ' + h + ' ' in ordered + ' ' for n in labels(home))
                    and any(n + ' ' + a + ' ' in ordered + ' ' for n in labels(away)))
    # Some clubs describe the deciding goal without printing a numerical score.
    # Cross-check their result narrative against the separately recorded goal events.
    players = {key_spaced(name) for name in scorers if name and len(key_spaced(name).split()) >= 2}
    narrative = (club in (home, away) and 'fa cup' in named and
                 re.search(r'\b(defeat|winner|victory|proved the difference|eliminated)\b', named) and
                 mentions(named, players) and not re.search(r'\b\d+\s*[-–:]\s*\d+\b', title))
    if not (re.search(scoreline, lead) or named_scores or narrative):
        return
    if club == 'Bundesliga' and 'spielbericht' not in url:
        return
    if club == 'The Guardian' and 'match-report' not in url:
        return
    if competition == 'eng.fa' and club in (home, away) and 'fa cup' not in named:
        return
    return picture(soup, title, url, club, home, away, usable)


@functools.lru_cache(maxsize=4)
def efl_directory(season, fetch):
    url = ('https://multi-club-matches.webapi.gc.eflservices.co.uk/v2/teams'
           f'?competitionID=10,11,12&seasonID={season}')
    result = {}
    for row in json.loads(fetch(url)).get('data', []):
        club = row.get('attributes', {}).get('teams', {})
        address = urlsplit(club.get('teamURL') or '')
        if address.scheme not in ('http', 'https') or not address.hostname:
            continue
        # Some current league directory entries still list the old HTTP address.
        site = address._replace(scheme='https').geturl()
        for key in ('teamName', 'teamOfficialName', 'teamShortName'):
            label = key_spaced(club.get(key) or '')
            if label:
                result.setdefault(label, set()).add(site)
    return result


@functools.lru_cache(maxsize=128)
def public_club_cms(site, fetch):
    # This is the public image origin advertised by club sites using the EFL news platform.
    domains = set(re.findall(r'https://images\.gc\.([a-z0-9-]+services\.co\.uk)(?=[/"\s])', fetch(site)))
    return domains.pop() if len(domains) == 1 else None


def efl_sources(home, away, day, fetch):
    unknown = [team for team in (home, away) if team not in CLUB_CMS]
    if not unknown:
        return
    try:
        directory = efl_directory(day.year - (day.month < 7), fetch)
    except (ValueError, OSError, http.client.HTTPException):
        return
    for team in unknown:
        sites = set().union(*(directory.get(label, set()) for label in labels(team)))
        if len(sites) != 1:
            continue
        site = sites.pop()
        try:
            cms = public_club_cms(site, fetch)
        except (ValueError, OSError, http.client.HTTPException):
            continue
        if cms:
            yield team, site, cms


ITALY_NEWS = 'https://football-italia.net/wp-json/wp/v2/posts'


@functools.lru_cache(maxsize=8)
def italian_headlines(day, fetch):
    params = {'after': f'{day}T00:00:00', 'before': f'{day + dt.timedelta(days=2)}T00:00:00',
              'per_page': 100, '_fields': 'id,link,title'}
    rows = json.loads(fetch(ITALY_NEWS + '?' + urlencode(params)))
    if len(rows) == 100:
        try:
            rows.extend(json.loads(fetch(ITALY_NEWS + '?' + urlencode({**params, 'page': 2}))))
        except (OSError, ValueError, http.client.HTTPException):
            pass  # Page one still contains verified headlines if the optional second page is unavailable.
    return rows


def italian_press_photo(home, away, score, day, fetch, usable):
    from bs4 import BeautifulSoup
    teams = (labels(home), labels(away))
    home_goals, away_goals = score.split('–')
    title_score = re.compile(rf'^Serie A\s*[|:]\s*(.+?)\s+{home_goals}\s*[-–]\s*{away_goals}\s+([^:|]+)', re.I)
    photo_date = re.compile(rf'\bon {day:%B} 0?{day.day}, {day.year}\b', re.I)
    for row in italian_headlines(day, fetch):
        url = row['link']
        title = title_score.match(unescape(row['title']['rendered']))
        if not url.startswith('https://football-italia.net/') or not title:
            continue
        if any(key_spaced(value) not in group for value, group in zip(title.groups(), teams)):
            continue
        post = json.loads(fetch(f"{ITALY_NEWS}/{int(row['id'])}?_fields=content"))
        soup = BeautifulSoup(post['content']['rendered'], 'html.parser')
        for figure in soup.select('figure:has(figcaption)'):
            cap = figure.figcaption.get_text(' ', strip=True)
            fixture = re.search(r'Serie A match between (.+?) and (.+?) (?:at|on) ', cap, re.I)
            credit = re.search(r'\(Photo by ([^)]+)\)', cap, re.I)
            if not fixture or not credit or not photo_date.search(cap):
                continue
            if not all(mentions(key_spaced(value), group) for value, group in zip(fixture.groups(), teams)):
                continue
            if re.search(r'archive|file photo|training|warm.up|during a previous|looks on|prior to', cap, re.I):
                continue
            img = figure.find('img', src=True)
            if not img:
                continue
            # Use an actual publisher rendition, with the original inline image as a fallback.
            sizes = [(int(w), src) for src, w in re.findall(r'(https://[^,\s]+)\s+(\d+)w', img.get('srcset', ''))
                     if int(w) <= 1600]
            for src in dict.fromkeys([max(sizes)[1], img['src']] if sizes else [img['src']]):
                if not src.startswith('https://icdn.football-italia.net/wp-content/uploads/'):
                    continue
                photo = dict(url=src, source=url, caption=cap, credit=credit[1] + ' / Football Italia', kind='match_photo')
                if usable is None or usable(photo):
                    return photo
    return None


def find(slug, home, away, kickoff, score, fetch, scorers=(), usable=None):
    if slug == 'ita.1':
        day = kickoff.astimezone(ZoneInfo('Europe/Rome')).date()
        return italian_press_photo(home, away, score, day, fetch, usable)
    sources = []
    if slug == 'ger.1':
        sources = [('Bundesliga', 'https://www.bundesliga.com/de/bundesliga/news')]
    elif slug == 'eng.1':
        day = kickoff.astimezone(ZoneInfo('Europe/London'))
        sources = [('The Guardian', day.strftime('https://www.theguardian.com/football/%Y/%b/%d/all').lower())]
    elif slug in ('eng.fa', 'fra.1'):
        sources = [(t, CLUB_NEWS[t]) for t in (home, away) if t in CLUB_NEWS]
        if slug == 'fra.1' and 'Strasbourg' in (home, away):
            sources.append(('DNA', 'https://www.dna.fr/sport/rcsa-racing-club-strasbourg'))
    if not sources and slug != 'eng.fa':
        return
    day = kickoff.astimezone(ZoneInfo('Europe/London' if slug.startswith('eng.') else 'Europe/Paris')).date()
    def publishers():
        for club, index in sources:
            yield club, index, None
        if slug == 'eng.fa':
            yield from efl_sources(home, away, day, fetch)

    for club, index, cms in publishers():
        try:
            urls = candidates(index, [labels(home), labels(away)], day, fetch, cms)
        except (ValueError, OSError, http.client.HTTPException):
            continue
        for url in urls:
            try:
                photo = report_photo(url, club, home, away, score, day, fetch, scorers, usable, competition=slug, cms=cms)
            except (ValueError, OSError, http.client.HTTPException):
                continue
            if photo:
                return photo
