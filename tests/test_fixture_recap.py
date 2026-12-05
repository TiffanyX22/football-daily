import datetime as dt
import unittest

from fixture_recap import match_recap


class FixtureRecapTests(unittest.TestCase):
    def test_match_date_sides_score_and_publication_are_verified(self):
        kickoff = dt.datetime.fromisoformat('2026-12-02T20:00:00+00:00')
        article = 'https://as.com/futbol/copa_del_rey/cronica/'
        photo = 'https://img.asmedia.epimg.net/resizer/v2/MATCH.jpg'
        board = (f'<div class="scb is-pos is-ftb" data-team-home-name="Rayo Majadahonda" data-team-away-name="Mallorca" '
                 f'data-datetime="2026-12-02T20:00:00Z" data-sport="football" data-competition="copa_del_rey">'
                 f'<a class="scb_lk" href="{article}"></a><span>Finalizado</span>'
                 '<span class="scb_tm_sc">1<sub>4</sub></span><span class="scb_tm_sc">1<sub>3</sub></span></div>')
        page = (f'<meta property="og:url" content="{article}"><meta property="og:type" content="article">'
                '<meta name="description" content="El Mallorca cayó en la tanda de penaltis">'
                '<meta property="article:published_time" content="2026-12-02T23:10:00Z">'
                '<meta property="article:modified_time" content="2026-12-02T23:17:00Z">'
                f'<meta property="og:image" content="{photo}?width=1200"><figure class="a_m">'
                f'<img src="{photo}?width=360" alt="02/12/26 Rayo Majadahonda - Mallorca, tanda de penaltis"></figure>')

        def recover(index, story):
            def fetch(url):
                return index if 'resultados/?date=' in url else {article: story}[url]
            return match_recap('esp.copa_del_rey', 'Rayo Majadahonda', 'Mallorca', kickoff, '1–1', fetch)

        result = recover(board, page)
        self.assertEqual(result['at'].isoformat(), '2026-12-02T23:17:00+00:00')
        self.assertEqual(result['photo']['source'], article)
        for old, new in [('Mallorca', 'Real Madrid'), ('20:00', '21:00'), ('>1<sub>4', '>2<sub>4'),
                         ('Finalizado', 'En juego'), ('copa_del_rey', 'primera')]:
            self.assertIsNone(recover(board.replace(old, new), page))
        self.assertIsNone(recover(board, page.replace('23:10', '18:10')))
        self.assertIsNone(recover(board, page.replace('02/12/26', '12/01/26'))['photo'])
