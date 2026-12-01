import datetime as dt
import json
import unittest
from media import key, uefa_photos, official_video_pages


class OfficialMediaTests(unittest.TestCase):
    def test_norwegian_and_short_team_names_normalize(self):
        self.assertEqual(key('Bodø/Glimt'), key('Bodo Glimt'))

    def test_only_in_match_editorial_photos_are_selected(self):
        posts = [
            {'image': 'https://img.uefa.com/imgml/TP/players/head.jpg', 'datePublished': '2026-11-24T20:30Z'},
            {'image': 'https://editorial.uefa.com/resources/prior-match.jpeg', 'datePublished': '2026-11-24T18:00Z'},
            {'image': 'https://editorial.uefa.com/resources/current-match.jpeg', 'datePublished': '2026-11-24T20:30Z'}]
        body = '<script type="application/ld+json">' + json.dumps({'@type': 'LiveBlogPosting', 'liveBlogUpdate': posts}) + '</script>'
        def fetch(url, binary=False):
            return (b'photo', 'image/jpeg') if binary else body
        result = uefa_photos('A', 'B', dt.datetime(2026,11,24,20,tzinfo=dt.timezone.utc),
                             dt.datetime(2026,11,24,22,tzinfo=dt.timezone.utc), fetch,
                             'https://www.uefa.com/uefachampionsleague/match/real-match/')
        self.assertEqual(len(result), 1)
        self.assertIn('current-match', result[0]['url'])


class OfficialRecapTests(unittest.TestCase):
    def test_news_index_selects_exact_scored_first_team_report_after_full_time(self):
        from agent import official_recap_photo
        finished = dt.datetime(2026, 11, 30, 19, 33, tzinfo=dt.timezone.utc)
        url = 'https://www.legaseriea.it/serie-a/news/lecce-atalanta-report'
        image = 'https://images.legaseriea.it/image/private/prd/photo'
        def lookup(title, date):
            def fetch(link, binary=False):
                if link == image and binary:
                    return b'image', 'image/jpeg'
                if link == url:
                    return (f'<meta property="og:title" content="{title}"><meta property="og:type" content="article">'
                            f'<meta property="article:published_time" content="{date}"><meta property="og:image" content="{image}">')
                return f'<a href="{url}">Report</a>'
            return official_recap_photo('ita.1', 'Lecce', 'Atalanta', '1–2', finished, fetch)
        self.assertEqual(lookup('Lecce-Atalanta 1-2', '2026-11-30T21:05:00Z')[0]['url'], image)
        self.assertEqual(lookup('Lecce-Atalanta 1-2', '2026-11-29T21:05:00Z'), [])
        self.assertEqual(lookup('Lecce-Atalanta 2-1', '2026-11-30T21:05:00Z'), [])
        self.assertEqual(lookup('Primavera: Lecce-Atalanta 1-2', '2026-11-30T21:05:00Z'), [])

    def test_espanyol_photo_must_come_from_same_post_match_gallery(self):
        from agent import official_recap_photo
        finished = dt.datetime(2026, 11, 30, 21, 55, tzinfo=dt.timezone.utc)
        base = 'https://www.rcdespanyol.com'
        page = '/es/noticia/poco-premio-ante-el-getafe/21114'
        def lookup(image_id, time):
            image = base + '/uploads/_images/news/' + image_id + '/resized/158647_socialmedia.jpg'
            def fetch(link, binary=False):
                if link == image and binary:
                    return b'image', 'image/jpeg'
                if link.endswith(page):
                    return (f'<span class="dia">30/11/2026</span><span class="hora">{time}</span>'
                            f'<meta property="og:title" content="0-0: Poco premio ante el Getafe">'
                            f'<meta property="og:image" content="{image}"><img src="158647_backendGallery.jpg">')
                return f'<a href="{page}">Report</a>'
            return official_recap_photo('esp.1', 'Espanyol', 'Getafe', '0–0', finished, fetch)
        self.assertEqual(len(lookup('21114', '23:00:00')), 1)
        self.assertEqual(lookup('21108', '23:00:00'), [])
        self.assertEqual(lookup('21114', '20:00:00'), [])


class OfficialVideoPageTests(unittest.TestCase):
    def test_video_metadata_required_and_exact_title_checked(self):
        page = {'url': 'https://sport.sky.it/calcio/video/2026/11/28/highlights',
                'title': 'Mainz-Union 2-1', 'publisher': 'Sky Sport'}
        entry = {'@type': 'VideoObject', 'name': page['title'],
                 'embedUrl': 'https://player.sky.it/player/external.html?id=123',
                 'uploadDate': '2026-11-28T19:19:47+01:00'}
        def fetch(url):
            return '<script type="application/ld+json">' + json.dumps([entry]) + '</script>'
        self.assertEqual(len(official_video_pages([page], fetch)), 1)
        entry['@type'] = 'NewsArticle'
        self.assertEqual(official_video_pages([page], fetch), [])
        entry['@type'] = 'VideoObject'
        entry['name'] = 'A different match'
        self.assertEqual(official_video_pages([page], fetch), [])
        entry['name'] = page['title']
        entry['uploadDate'] = '2025-11-28T19:19:47+01:00'
        self.assertEqual(official_video_pages([page], fetch), [])

    def test_milan_club_highlights_require_official_page_date_and_video_embed(self):
        page = {'url': 'https://www.acmilan.com/it/news/videos/highlights/2026-11-30/cagliari-milan',
                'title': 'Cagliari-Milan, Serie A 2026/27: gli highlights', 'publisher': 'AC Milan'}
        entry = {'@type': 'VideoObject', 'name': page['title'], 'uploadDate': '2026-11-30T21:00:00Z',
                 'embedUrl': 'https://www.dailymotion.com/embed/video/xc1b5na'}
        def fetch(url):
            return '<script type="application/ld+json">' + json.dumps(entry) + '</script>'
        self.assertEqual(len(official_video_pages([page], fetch)), 1)
        entry['embedUrl'] = 'https://www.dailymotion.com/playlist/unrelated'
        self.assertEqual(official_video_pages([page], fetch), [])
        entry['embedUrl'] = 'https://unrelated.example/embed/video/xc1b5na'
        self.assertEqual(official_video_pages([page], fetch), [])


class HighlightDiscoveryTests(unittest.TestCase):
    def test_short_milan_name_does_not_accept_an_inter_milan_highlight(self):
        from media import league_highlights
        from unittest.mock import patch
        kickoff = dt.datetime(2026, 11, 30, 19, 45, tzinfo=dt.timezone.utc)
        def check(channel_id, handle, publisher, kickoff, matches_title, fetch):
            self.assertTrue(matches_title('CAGLIARI-MILAN | HIGHLIGHTS'))
            self.assertFalse(matches_title('Cagliari vs Inter Milan | Highlights'))
            return [{'url': 'checked'}]
        with patch('media.feed_highlight', side_effect=check):
            self.assertEqual(league_highlights('Cagliari', 'AC Milan', kickoff, None, 'ita.1'), [{'url':'checked'}])

    def test_verified_channel_and_date_gate_rejects_older_match(self):
        from media import league_highlights, channel_highlight_catalog
        from unittest.mock import patch
        kickoff = dt.datetime(2026, 11, 28, 14, tzinfo=dt.timezone.utc)
        player = {'videoDetails': {'channelId':'UCBJeMCIeLQos7wacox4hmLQ','title':'FROSINONE-PARMA | HIGHLIGHTS'},
                  'playabilityStatus':{'status':'OK'}, 'microformat':{'playerMicroformatRenderer':{'publishDate':'2026-11-28T18:00:00Z'}}}
        def fetch(url):return 'var ytInitialPlayerResponse = ' + json.dumps(player) + ';'
        with patch('media.channel_highlight_catalog', return_value=[{'id':'example0001','title':'FROSINONE-PARMA | HIGHLIGHTS'}]):
            self.assertEqual(len(league_highlights('Frosinone','Parma',kickoff,fetch,'ita.1')),1)
            player['microformat']['playerMicroformatRenderer']['publishDate']='2025-11-28T18:00:00Z'
            self.assertEqual(league_highlights('Frosinone','Parma',kickoff,fetch,'ita.1'),[])

    def test_ucl_uses_channel_search_after_stale_upload_and_skips_unverifiable_candidate(self):
        from media import league_highlights
        from unittest.mock import patch
        kickoff = dt.datetime(2026, 11, 25, 18, tzinfo=dt.timezone.utc)
        title = 'PSG vs Roma | UCL Highlights'
        def catalog(handle, fetch, query):
            self.assertEqual(handle, 'cbssportsgolazo')
            ids = ['stale'] if query is None else ['broken', 'new']
            return [{'id': i, 'title': title} for i in ids]
        def fetch(url):
            if url.endswith('broken'):
                raise TimeoutError()
            date = '2025-11-25' if url.endswith('stale') else '2026-11-25'
            player = {'videoDetails': {'channelId': 'UCET00YnetHT7tOpu12v8jxg', 'title': title},
                      'playabilityStatus': {'status': 'OK'},
                      'microformat': {'playerMicroformatRenderer': {'publishDate': date + 'T22:00:00Z'}}}
            return 'var ytInitialPlayerResponse = ' + json.dumps(player) + ';'
        with patch('media.channel_highlight_catalog', side_effect=catalog):
            clips = league_highlights('Paris Saint-Germain', 'AS Roma', kickoff, fetch, 'uefa.champions')
        self.assertTrue(clips[0]['url'].endswith('new'))

    def test_feed_and_public_embed_verify_without_watch_metadata(self):
        from media import feed_highlight
        from unittest.mock import patch
        kickoff = dt.datetime(2026, 11, 27, 19, tzinfo=dt.timezone.utc)
        title = 'Bremen vs Gladbach | Highlights'
        item = ('fixture001x', title, '2026-11-27T21:50:00Z')
        meta = {'title': title, 'type': 'video', 'author_url': 'https://www.youtube.com/@bundesliga'}
        def check(items):
            with patch('media.channel_feed', return_value=items):
                return feed_highlight('UCofficial', 'bundesliga', 'Bundesliga', kickoff,
                                      lambda t: 'Bremen' in t and 'Gladbach' in t, lambda url: json.dumps(meta))
        self.assertEqual(check([item])[0]['channel_id'], 'UCofficial')
        self.assertEqual(check([(item[0], title, '2025-11-27T21:50:00Z')]), [])
        self.assertEqual(check([(item[0], 'Bremen vs Gladbach interviews', item[2])]), [])
        meta['author_url'] = 'https://www.youtube.com/@unrelated'
        self.assertEqual(check([item]), [])


class UefaArchiveTests(unittest.TestCase):
    def test_fixture_requires_both_opponents_date_and_score(self):
        from media import uefa_fixture
        kickoff = dt.datetime(2026, 11, 25, 20, tzinfo=dt.timezone.utc)
        game = {'id': '2049635', 'competition': {'id': '1'}, 'status': 'FINISHED',
                'homeTeam': {'internationalName': 'Inter'}, 'awayTeam': {'internationalName': 'Stuttgart'},
                'kickOffTime': {'dateTime': kickoff.isoformat()}, 'score': {'total': {'home': 2, 'away': 0}}}
        def fetch(url):
            self.assertIn('fromDate=2026-11-25', url)
            return json.dumps([game])
        self.assertEqual(uefa_fixture('Internazionale', 'VfB Stuttgart', kickoff, '2–0', fetch), game)
        self.assertIsNone(uefa_fixture('Internazionale', 'VfB Stuttgart', kickoff, '1–0', fetch))
        self.assertIsNone(uefa_fixture('AC Milan', 'VfB Stuttgart', kickoff, '2–0', fetch))

    def test_video_requires_edition_date_and_matching_uefa_player(self):
        from media import uefa_highlights, UEFA_BASE
        finished = dt.datetime(2026, 11, 25, 22, tzinfo=dt.timezone.utc)
        fixture = {'homeTeam': {'internationalName': 'Lille'}, 'awayTeam': {'internationalName': 'Bayern München'}}
        path = '/uefachampionsleague/video/highlights/a-b-c--champions-league-highlights-lille-2-1-bayern-munchen/'
        def check(stamp, selected):
            def fetch(url):
                if url == 'https://www.uefa.com' + path:
                    meta = {'videoID': 'a-b-c', 'videoLength': '120', 'videoTitle': r'Champions League highlights: Lille 2-1 Bayern M\u00FCnchen'}
                    return 'var trackVars = ' + json.dumps(meta) + '; ' + json.dumps({'selectedVideoId': selected}, separators=(',', ':'))
                self.assertTrue(url.startswith(UEFA_BASE))
                return '<a href="' + path + '"><span data-options="{&quot;targetDate&quot;:&quot;' + stamp + '&quot;}"></span></a>'
            return uefa_highlights(fixture, finished, '2–1', fetch)
        self.assertTrue(check('2026-11-25T23:00:00Z', 'a-b-c--champions-league-highlights'))
        self.assertFalse(check('2025-11-25T23:00:00Z', 'a-b-c--champions-league-highlights'))
        self.assertFalse(check('2026-11-25T23:00:00Z', 'different'))
