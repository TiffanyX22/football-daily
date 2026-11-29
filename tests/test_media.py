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
