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
