import datetime as dt
import io
import json
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import agent
import broadcast_sources as broadcasters
import match_photos


KICKOFF = agent.instant('2026-12-04T19:45Z')
END = agent.instant('2026-12-04T21:36:22Z')
ARGS = ('eng.fa', 'Wycombe Wanderers', 'Milton Keynes Dons', KICKOFF, '0–2')
TICKER = '/live-und-ergebnisse/fussball/england-fa-cup/ma123/wycombe-mk-dons/liveticker'
ROW = ('<li data-match_id="123" class="match finished" data-gender="male" '
       'data-datetime="2026-12-04T19:45:00Z" data-datetime_end="2026-12-04T21:36:22Z">'
       '<div class="team-name team-name-home">Wycombe Wanderers</div>'
       '<div class="team-name team-name-away">MK Dons</div>'
       '<div class="match-result match-result-0">0</div><div class="match-result match-result-0">2</div>'
       f'<a href="{TICKER}">Live</a></li>')
BBC_GAME = broadcasters.BBC + '/sport/football/live/example'


def stream_page(number, heading):
    image = {'type': 'image', 'model': {'imageSrc': 'https://ichef.bbci.co.uk/photo',
             'copyright': 'Agency', 'altText': 'Sam Parker has a shot'}}
    post = {'dates': {'firstPublished': '2026-12-04T20:30:00Z'},
            'header': {'model': {'blocks': [{'type': 'paragraph', 'model': {'text': heading}}]}},
            'content': {'model': {'blocks': [image]}}}
    header = {'home': {'fullName': 'Wycombe Wanderers', 'shortName': 'Wycombe'},
              'away': {'fullName': 'MK Dons', 'shortName': 'MK Dons'}}
    data = {'live-header?fixture': {'data': {'sportDataEvent': header}},
            'stream?fixture': {'data': {'results': [post], 'page': {'index': number, 'total': 2}}}}
    return 'window.__INITIAL_DATA__=' + json.dumps(json.dumps({'data': data})) + ';'


class SourceRecoveryTests(unittest.TestCase):
    def test_broadcaster_matches_exact_mens_fixture_before_accepting_time(self):
        for row, expected in [(ROW, END), (ROW.replace('male', 'female'), None),
                              (ROW.replace('19:45', '19:46'), None), (ROW.replace('>2</div>', '>1</div>'), None),
                              (ROW.replace('MK Dons', 'Bradford City'), None)]:
            with self.subTest(row=row):
                result = broadcasters.ard_fixture(*ARGS, Mock(return_value=row))
                self.assertEqual(result and result['at'], expected)

    def test_bbc_checks_competition_and_uses_images_from_the_same_fixture_across_pages(self):
        board = '<a href="/sport/football/live/example"><span>Wycombe Wanderers 0, MK Dons 2 at Full time</span></a>'
        game = {'@type': 'SportsEvent', 'name': 'Wycombe Wanderers v MK Dons | FA Cup',
                'competitor': [{'name': 'Wycombe Wanderers'}, {'name': 'MK Dons'}],
                'startDate': KICKOFF.isoformat(), 'endDate': END.isoformat()}
        schema = '<script type="application/ld+json">' + json.dumps({'@type': 'NewsArticle', 'about': game}) + '</script>'
        urls = {broadcasters.BBC + '/sport/football/scores-fixtures/2026-12-04': board,
                BBC_GAME: schema + stream_page(1, 'Wimborne 0-2 Bradford City'),
                BBC_GAME + '?page=2': stream_page(2, 'Wycombe 0-1 MK Dons')}
        fetch = Mock(side_effect=urls.__getitem__)
        self.assertIsNone(broadcasters.bbc_fixture('eng.1', *ARGS[1:], fetch))
        self.assertEqual(broadcasters.bbc_fixture(*ARGS, fetch)['at'], END)
        photo = broadcasters.bbc_photo(*ARGS, fetch)
        self.assertEqual(photo['source'], BBC_GAME + '?page=2')
        self.assertEqual(photo['caption'], 'Sam Parker has a shot')

    def test_bbc_extra_time_board_without_at_or_provisional_status(self):
        url = broadcasters.BBC + '/sport/football/live/abc'
        def board(status):
            return f'<a href="/sport/football/live/abc"><span>Plymouth Parkway 0 , Barnet 1 {status}</span></a>'
        self.assertEqual(broadcasters.bbc_scores(KICKOFF.date(), Mock(return_value=board('After extra time'))),
                         [('plymouth parkway', 'barnet', '0–1', url)])
        self.assertFalse(broadcasters.bbc_scores(KICKOFF.date(), Mock(return_value=board('Extra time'))))

    def test_league_without_espn_whistle_uses_next_source_after_outage(self):
        sides = [{'homeAway': side, 'team': {'displayName': club}, 'score': score}
                 for side, club, score in [('home', ARGS[1], '0'), ('away', ARGS[2], '2')]]
        event = {'id': 'regression', 'name': 'Away at Home', 'date': KICKOFF.isoformat(),
                 'competitions': [{'status': {'type': {'completed': True}}, 'competitors': sides}]}
        with patch('agent.get_json', return_value={}), patch('agent.saved_completion', return_value=(None, {})), \
                patch('broadcast_sources.ard_fixture', side_effect=TimeoutError), \
                patch('broadcast_sources.bbc_fixture', return_value={'at': END, 'url': BBC_GAME}), \
                patch('agent.standings', return_value=[]), patch('agent.discover_media', return_value=([], [])):
            match = agent.make_match('eng.1', event, *agent.window(dt.date(2026, 12, 4)), {})
            self.assertEqual(agent.instant(match['finished']), END)
            self.assertEqual(match['completion_evidence']['source'], BBC_GAME)
            self.assertIsNone(agent.make_match('eng.1', event, *agent.window(dt.date(2026, 12, 5)), {}))

    def test_laliga_match_photos_require_same_fixture_and_dated_photo_asset(self):
        slug = 'racing-deportivo'
        game = dict(id=439, slug=slug, date=KICKOFF.isoformat(), status='FullTime', home_score=1, away_score=2,
                    home_team={'nickname': 'R. Racing Club'}, away_team={'nickname': 'RC Deportivo'})
        image = 'https://assets.laliga.com/assets/2026/12/04/xlarge/match.jpeg'
        def page(data):
            return '<script id="__NEXT_DATA__">' + json.dumps({'props': {'pageProps': data}}) + '</script>'
        board = page({'matches': [game]}) + f'<a href="/en-GB/match/{slug}">report</a>'
        for detail_id, url, expected in [(439, image, True), (440, image, False),
                                          (439, image.replace('/12/04/', '/12/03/'), False)]:
            detail = page({'match': dict(game, id=detail_id),
                           'data': {'images': [{'name': 'match.JPG', 'resizes': {'xlarge': url}}]}})
            fetch = Mock(side_effect=[board, detail])
            photo = broadcasters.laliga_photo('esp.1', 'Racing Santander', 'Deportivo', KICKOFF, '1–2', fetch)
            self.assertEqual(bool(photo), expected)
        self.assertEqual(agent.normalized('Racing de Santander'), agent.normalized('Racing Santander'))

    def test_laliga_club_suffixes_preserve_distinct_teams_and_scores(self):
        game = dict(id=15, slug='getafe-valencia', date=KICKOFF.isoformat(), status='FullTime',
                    home_team={'nickname': 'Getafe CF'}, away_team={'nickname': 'Valencia CF'}, home_score=0, away_score=3)
        image = 'https://assets.laliga.com/assets/2026/12/04/xlarge/game.jpg'
        detail = {'match': game, 'data': {'images': [{'name': 'action.jpg', 'resizes': {'xlarge': image}}]}}
        with patch.object(broadcasters, 'laliga_results', return_value=([game], {'/en-GB/match/getafe-valencia'})), \
                patch.object(broadcasters, 'laliga_page', return_value=detail):
            args = ('esp.1', 'Getafe', 'Valencia', KICKOFF)
            self.assertEqual(broadcasters.laliga_photo(*args, '0–3', Mock())['url'], image)
            backup = image.replace('game.jpg', 'backup.jpg')
            detail['data']['images'].append({'name': 'second.jpg', 'resizes': {'xlarge': backup}})
            self.assertEqual(broadcasters.laliga_photo(*args, '0–3', Mock(),
                                                       usable=lambda photo: photo['url'] == backup)['url'], backup)
            self.assertIsNone(broadcasters.laliga_photo(*args, '3–0', Mock()))
            self.assertIsNone(broadcasters.laliga_photo('esp.1', 'Getafe B', 'Valencia', KICKOFF, '0–3', Mock()))

    def test_club_recap_with_rounded_publication_hour_only_proves_a_photo(self):
        url = 'https://www.rcdespanyol.com/en/new/match-report-alaves/123'
        src = 'https://www.rcdespanyol.com/uploads/_images/news/123/resized/photo.jpg'
        page = (f'<meta property="og:image" content="{src}"><meta property="og:title" '
                'content="Match Report: Espanyol draw 2-2 with Alavés">'
                '<span class="dia">04/12/2026</span><span class="hora">23:00:00</span>backendGallery.jpg')
        finished = agent.instant('2026-12-04T22:05:22Z')
        with patch('agent.recap_links', return_value=[url]):
            for content, expected in [(page, True), (page.replace('23:00', '22:00'), False),
                                      (page.replace('Match Report', 'Preview'), False),
                                      (page.replace('2-2', '2-1'), False)]:
                fetch = Mock(side_effect=lambda target, **kw: (b'photo', 'image/jpeg') if kw else content)
                found = agent.official_recap_photo('esp.1', 'Alavés', 'Espanyol', '2–2', finished, fetch)
                self.assertEqual(bool(found), expected)

    def test_bad_image_and_offline_source_fall_through_and_render_uses_verified_bytes(self):
        corrupt = {'url': 'https://example.invalid/corrupt-image', 'kind': 'match_photo'}
        good = {'url': 'https://example.invalid/recovered-image', 'kind': 'match_photo'}
        photo = io.BytesIO()
        Image.new('RGB', (40, 30)).save(photo, 'JPEG')
        raw = photo.getvalue()
        with patch('agent.fetch', return_value=(b'damaged', 'image/jpeg')), \
                patch('agent.official_recap_photo', side_effect=TimeoutError), \
                patch('fixture_recap.match_recap', return_value={'photo': corrupt}), \
                patch('broadcast_sources.ard_photo', return_value=None), \
                patch('broadcast_sources.bbc_photo', return_value=good), \
                patch('agent.secondary_fetch', side_effect=lambda url, **kw: (raw if url == good['url'] else b'bad', 'image/jpeg')):
            result = agent.daily_photos([corrupt], *ARGS, END, {good['url']})
        self.assertEqual(result, [good])
        no_network = Mock(side_effect=AssertionError('image fetched again during export'))
        self.assertEqual(match_photos.for_export(no_network)(good['url'], binary=True), (raw, 'image/jpeg'))
        no_network.assert_not_called()
