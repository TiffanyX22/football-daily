"""Recover missing full-time evidence and action photos from AS's dated result cards."""
import datetime as dt
import functools
import html
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from media import key_spaced, VIDEO_NAMES


COMPETITIONS = {'eng.1': 'inglaterra', 'esp.1': 'primera', 'ger.1': 'alemania', 'ita.1': 'italia',
                'fra.1': 'francia', 'esp.copa_del_rey': 'copa_del_rey', 'ger.dfb_pokal': 'copa_alemania',
                'ita.coppa_italia': 'copa_italia', 'eng.fa': 'fa_cup_inglaterra'}
ALIASES = {'Cultural Leonesa': 'Cultural', 'Sporting Gijón': 'Sporting', 'Bayer Leverkusen': 'Leverkusen',
           'Eintracht Frankfurt': 'Eintracht', 'Borussia Dortmund': 'B. Dortmund', 'Real Sociedad': 'R. Sociedad',
           'Atlético Madrid': 'Atlético', 'Real Jaen CF': 'Real Jaén', 'Real Valladolid': 'Valladolid',
           'Ceuta': 'A. D. Ceuta', 'CD Sabadell': 'Sabadell', 'Zamora CF': 'Zamora'}
MADRID = ZoneInfo('Europe/Madrid')


def team_names(team):
    return {key_spaced(x) for x in (team, ALIASES.get(team, team), *VIDEO_NAMES.get(team, []))}


@functools.lru_cache(maxsize=8)
def final_cards(day, fetch):
    page = fetch('https://as.com/resultados/?date=' + day.strftime('%d-%m-%Y'))
    cards = []
    for block in re.split(r'(?=<div class="scb is-)', page)[1:]:
        block = block.split('<div class="e2-b"', 1)[0]
        attrs = dict(re.findall(r'data-([\w-]+)="([^"]*)"', block.split('>', 1)[0]))
        link = re.match(r'<div [^>]+><a class="scb_lk" href="(https://as\.com/futbol/[^"?#]+/)"', block)
        scores = re.findall(r'<span class="scb_tm_sc(?: [^"]*)?">\s*(\d+)(?:<sub[^>]*>\d+</sub>)?\s*</span>', block)
        if link and attrs.get('sport') == 'football' and '>Finalizado<' in block and len(scores) == 2:
            cards.append((attrs, '–'.join(scores), html.unescape(link[1])))
    return cards


def report_url(slug, home, away, kickoff, score, fetch):
    for attrs, result, url in final_cards(kickoff.astimezone(MADRID).date(), fetch):
        if result != score or attrs.get('competition') != COMPETITIONS[slug]:
            continue
        if dt.datetime.fromisoformat(attrs['datetime'].replace('Z', '+00:00')) != kickoff:
            continue
        if (key_spaced(attrs['team-home-name']) in team_names(home)
                and key_spaced(attrs['team-away-name']) in team_names(away)):
            return url
    return ''


@functools.lru_cache(maxsize=256)
def match_recap(slug, home, away, kickoff, score, fetch):
    """The last revision of an identified post-match report is an upper bound on the final whistle."""
    if slug not in COMPETITIONS:
        return None
    from agent import MetaParser
    try:
        url = report_url(slug, home, away, kickoff, score, fetch)
        if not url:
            return None
        page = fetch(url)
        parser = MetaParser()
        parser.feed(page)
        meta = parser.meta
        if meta.get('og:url') != url or meta.get('og:type') != 'article' or 'LiveBlogPosting' in page:
            return None
        story = meta.get('description', '')
        for script in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S):
            payload = json.loads(script)
            for item in payload if isinstance(payload, list) else [payload]:
                if isinstance(item, dict) and item.get('url') == url:
                    story += ' ' + item.get('articleBody', '')
        wording = key_spaced(story)
        if not re.search(r'\b(vencio|derroto|gano|empato|eliminado|elimino|clasificacion|se clasifico|'
                         r'lograr el pase|victoria|triunfo|tanda de penaltis|goleada|se impuso)\b', wording):
            return None
        published = dt.datetime.fromisoformat(meta['article:published_time'])
        revised = max(published, dt.datetime.fromisoformat(meta.get('article:modified_time') or published.isoformat()))
        if not kickoff < published <= revised < kickoff + dt.timedelta(days=2):
            return None
        photo = None
        figure = re.search(r'<figure class="a_m">.*?<img ([^>]+)>', page, re.S)
        attrs = dict(re.findall(r'(src|alt)="([^"]*)"', figure[1])) if figure else {}
        caption = html.unescape(attrs.get('alt', ''))
        image = urlsplit(meta.get('og:image', ''))
        day = kickoff.astimezone(MADRID).date()
        date_pattern = r'\b0?%s[./-]0?%s[./-](?:%s|%s)\b' % (day.day, day.month, day.year, day.year % 100)
        names = team_names(home) | team_names(away)
        if (image.scheme == 'https' and image.hostname == 'img.asmedia.epimg.net'
                and image.path == urlsplit(html.unescape(attrs.get('src', ''))).path
                and re.search(date_pattern, caption) and any(' ' + name + ' ' in ' ' + key_spaced(caption) + ' ' for name in names)
                and not re.search(r'archivo|entrenamiento|previa|recurso|fotomontaje', caption, re.I)):
            photo = dict(url=image.geturl(), source=url, caption=caption, credit='Diario AS', kind='match_photo')
        return {'at': revised, 'url': url, 'photo': photo}
    except (OSError, ValueError, KeyError, TypeError):
        return None
