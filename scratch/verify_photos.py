"""Scratch check: which candidate article pages give the pipeline a usable og:image."""
import io, json, sys, re
from pathlib import Path
sys.path.insert(0, '.')
from agent import fetch, MetaParser
from PIL import Image, ImageDraw

FORMATS = {'2026-12-02', '2026-12-03', '2026/12/02', '2026/12/03', '02/12/2026', '03/12/2026',
           '2 de diciembre de 2026', '3 de diciembre de 2026', '2 dicembre 2026', '3 dicembre 2026',
           '02.12.2026', '03.12.2026', '20261202', '20261203', 'december/02', 'december/03',
           '2 December 2026', '3 December 2026', 'December 2, 2026', 'December 3, 2026', '2026-12-04'}
out = Path('out'); out.mkdir(exist_ok=True)
cands = json.load(open(sys.argv[1]))
report = {}
for eid, urls in cands.items():
    thumbs = []
    for i, url in enumerate(urls):
        row = {'url': url}
        try:
            body = fetch(url)
            meta = MetaParser(); meta.feed(body)
            m = meta.meta
            row['og_image'] = m.get('og:image', '')
            row['og_image_alt'] = m.get('og:image:alt', '') or m.get('twitter:image:alt', '')
            row['og_title'] = m.get('og:title', '')
            row['published'] = m.get('article:published_time', '')
            row['dates_found'] = sorted(f for f in FORMATS if f in body)
            if row['og_image'].startswith('https://'):
                data, mime = fetch(row['og_image'], binary=True)
                row['mime'] = mime
                if mime.startswith('image/'):
                    im = Image.open(io.BytesIO(data)).convert('RGB')
                    row['size'] = im.size
                    im.thumbnail((640, 360))
                    canvas = Image.new('RGB', (640, 390), 'white'); canvas.paste(im, (0, 30))
                    ImageDraw.Draw(canvas).text((5, 5), f'{eid} #{i}', fill='black')
                    thumbs.append(canvas)
                    row['thumb'] = len(thumbs) - 1
        except Exception as e:
            row['error'] = f'{type(e).__name__}: {e}'[:200]
        report.setdefault(eid, []).append(row)
    if thumbs:
        sheet = Image.new('RGB', (640 * len(thumbs), 390), 'white')
        for j, t in enumerate(thumbs):
            sheet.paste(t, (640 * j, 0))
        sheet.save(out / f'{eid}.jpg', quality=80)
json.dump(report, open(out / 'report.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(report, ensure_ascii=False, indent=1))
