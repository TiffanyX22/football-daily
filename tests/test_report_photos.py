import datetime as dt
import json
import unittest
from unittest.mock import Mock

from daily_delivery import retry_interval
from report_photos import candidates, club_story, labels, report_photo


DAY = dt.date(2026, 12, 5)


class PublishedReports(unittest.TestCase):
    def test_official_article_checks_opponent_signed_score_and_edition(self):
        url = 'https://www.shrewsburytown.com/news/2026/december/05/fa-cup-match-report'
        def check(title, published='2026-12-05'):
            page = (f'<meta property="article:published_time" content="{published}T18:00:00Z">'
                    '<meta property="og:image" content="https://www.shrewsburytown.com/api/r2-upload?key=photo">'
                    f'<article><h1>FA Cup Match Report | {title}</h1></article>')
            return report_photo(url, 'Shrewsbury Town', 'Shrewsbury Town', 'Burton Albion', '3–2', DAY, lambda _: page)
        self.assertIsNotNone(check('Shrewsbury 3-2 Burton'))
        self.assertIsNone(check('Shrewsbury 2-3 Burton'))
        self.assertIsNone(check('Shrewsbury 3-2 Mansfield'))
        self.assertIsNone(check('Shrewsbury 3-2 Burton', '2025-12-05'))
        self.assertIsNone(check('Shrewsbury Women 3-2 Burton'))

    def test_narrative_needs_independent_goal_scorer_and_decodable_image(self):
        url = 'https://gtfc.co.uk/report/'
        page = ('<meta property="article:published_time" content="2026-12-05"><article class="m-article">'
                '<h1>Mariners progress in FA Cup</h1><p>Andy Cook scored the late winner against Oldham Athletic.</p>'
                '<figure><img src="https://gtfc.co.uk/broken.jpg"><img src="https://gtfc.co.uk/action.jpg"></figure></article>')
        args = (url, 'Grimsby Town', 'Grimsby Town', 'Oldham Athletic', '3–2', DAY, lambda _: page)
        self.assertIsNone(report_photo(*args, scorers=['Different Player']))
        photo = report_photo(*args, scorers=['Andy Cook'], usable=lambda p: p['url'].endswith('/action.jpg'))
        self.assertEqual(photo['url'], 'https://gtfc.co.uk/action.jpg')

    def test_published_club_cms_checks_slug_date_and_photo_timestamp(self):
        path = '/news/2026/december/05/match-report/'
        article = dict(postStatus='Published', postSlug=path, publishedDateTime='2026-12-05T17:00:00Z',
                       postTitle='FA Cup report', imageData=dict(status='ACTIVE', savedTimestamp='2025-12-05',
                                                                key='a12.jpg'))
        url = 'https://www.readingfc.co.uk' + path
        fetch = Mock(side_effect=lambda u: json.dumps({'body': [article]}))
        self.assertNotIn('<figure>', club_story('Reading', url, DAY, fetch))
        article['imageData']['savedTimestamp'] = '2026-12-05'
        self.assertIn('images.gc.readingfcservices.co.uk', club_story('Reading', url, DAY, fetch))
        article['postSlug'] = '/another-match/'
        self.assertEqual(club_story('Reading', url, DAY, fetch), '')

    def test_bundesliga_report_with_highlights_is_distinct_from_video_page(self):
        index = 'https://www.bundesliga.com/de/bundesliga/news'
        report = index + '/freiburg-hoffenheim-spielbericht-highlights-123'
        video = index + '/freiburg-hoffenheim-highlights-124'
        html = f'<a href="{report}">Spielbericht</a><a href="{video}">Highlights</a>'
        self.assertEqual(candidates(index, [labels('SC Freiburg'), labels('TSG Hoffenheim')], DAY, lambda _: html), [report])

    def test_early_evening_retries_continue_at_quarter_hour_intervals(self):
        self.assertEqual(retry_interval(5), dt.timedelta(minutes=15))
        self.assertEqual(retry_interval(12), dt.timedelta(hours=1))
        self.assertEqual(retry_interval(192), dt.timedelta(days=1))
