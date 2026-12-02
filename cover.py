"""Compact bilingual score covers at a fixed social portrait size."""
import io
import math
from PIL import Image, ImageDraw, ImageOps
from poster import WIDTH, font, TEAM_NAMES

HEIGHT = 1312


def draw_covers(report, folder, fetch, prefix):
    matches = report['matches']
    if len(matches) > 9:
        return draw_compact_cover(report, folder, fetch, prefix)
    chunks = [matches[i:i + 9] for i in range(0, len(matches), 9)] or [[]]
    assets = []
    for page, batch in enumerate(chunks, 1):
        image = Image.new('RGB', (WIDTH, HEIGHT))
        draw = ImageDraw.Draw(image)
        for y in range(HEIGHT):
            t = y / HEIGHT
            draw.line((0, y, WIDTH, y), fill=(16, 27, 24))
        for k in range(11):
            x = -140 + k * 25
            color = ['#d5f48f', '#b0c1b4', '#3c5145'][k % 3]
            draw.line((x, HEIGHT, 0, HEIGHT - 230 - k * 14), fill=color, width=3)
            draw.line((WIDTH - x, HEIGHT, WIDTH, HEIGHT - 230 - k * 14), fill=color, width=3)
        title = next(iter({m['league'] for m in matches})) + '赛果' if len({m['league'] for m in matches}) == 1 else '今日男足赛果'
        draw.text((70, 42), title, font=font(68), fill='white')
        draw.text((74, 132), 'DAILY FOOTBALL / FULL-TIME RESULTS', font=font(23), fill='#b0c1b4')
        draw.text((74, 180), report['day'] + ' · 洛杉矶 / Los Angeles', font=font(28), fill='white')
        draw.rounded_rectangle((46, 248, WIDTH - 46, 1208), radius=16, fill='#16251e')
        row_h = 104
        y = 270
        loaded = 0
        for match in batch:
            draw.line((100, y + 95, WIDTH - 100, y + 95), fill='#3c5145', width=1)
            for side, left, right, crest_x in [('home', 80, 389, 406), ('away', 693, 1000, 610)]:
                name = match[side]
                zh = TEAM_NAMES.get(name, name)
                def label(value, top, size, color):
                    while font(size).getlength(value) > right - left and size > 13:
                        size -= 1
                    x = right - font(size).getlength(value) if side == 'home' else left
                    draw.text((x, top), value, font=font(size), fill=color)
                label(zh, y + 11, 31, 'white')
                label(name, y + 55, 17, '#b0c1b4')
                url = match.get('team_logos', {}).get(name, '')
                if url:
                    try:
                        data, _ = fetch(url, binary=True)
                        crest = ImageOps.contain(Image.open(io.BytesIO(data)).convert('RGBA'), (62, 62))
                        image.paste(crest, (crest_x + (62 - crest.width)//2, y + 13 + (62 - crest.height)//2), crest)
                        loaded += 1
                    except Exception:
                        pass
            score = match['score'].replace('–', '-')
            draw.text(((WIDTH - font(36).getlength(score))/2, y + 22), score, font=font(36), fill='#d5f48f')
            if match.get('decision'):
                detail = match['decision']
                draw.text(((WIDTH - font(16).getlength(detail))/2, y + 57), detail, font=font(16), fill='#d5f48f')
            if len({m['league'] for m in matches}) > 1:
                draw.text(((WIDTH - font(15).getlength(match['league']))/2, y + 70), match['league'], font=font(15), fill='#b0c1b4')
            y += row_h
        if not batch:
            draw.text((180, 500), '本期无已核实完赛 / No completed matches', font=font(26), fill='white')
        caption = f"{len(matches)}场 / matches · {page}/{len(chunks)} · LA " + report['end'][11:16]
        draw.text((74, 1240), caption, font=font(23), fill='#b0c1b4')
        path = folder / f"cover-{report['day']}-social-{page}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, 'PNG', optimize=True)
        assets.append({'filename': path.name, 'url': prefix + '/' + path.name, 'matches': len(batch), 'team_crests_embedded': loaded})
    return assets


def draw_compact_cover(report, folder, fetch, prefix):
    """One daily cover, using two columns when the full slate exceeds nine games."""
    matches = report['matches']
    columns = 2 if len(matches) <= 32 else 3
    rows = math.ceil(len(matches) / columns)
    row_h = min(92, 944 // rows)
    image = Image.new('RGB', (WIDTH, HEIGHT), '#101b18')
    draw = ImageDraw.Draw(image)
    draw.text((52, 42), '今日男足赛果', font=font(64), fill='white')
    draw.text((56, 134), 'DAILY FOOTBALL / FULL-TIME RESULTS', font=font(23), fill='#b0c1b4')
    draw.text((56, 181), report['day'] + ' · 洛杉矶 / Los Angeles', font=font(27), fill='white')
    loaded = 0
    cell_w = 976 // columns
    for index, match in enumerate(matches):
        column, row = divmod(index, rows)
        x, y = 52 + column * cell_w, 266 + row * row_h
        w = cell_w - 16
        draw.rounded_rectangle((x, y, x+w, y+row_h-6), radius=6, fill='#16251e')
        def text(value, x0, top, size, width, color, align='left'):
            while font(size).getlength(value) > width and size > 9:
                size -= 1
            if align == 'right':
                x0 += width-font(size).getlength(value)
            draw.text((x0, top), value, font=font(size), fill=color)
        for side in ('home', 'away'):
            home = side == 'home'
            name = match[side]
            label_x = x+7 if home else x+w*0.67
            label_w = w*0.30
            crest_x = int(x+w*(0.33 if home else 0.59))
            try:
                data,_ = fetch(match['team_logos'][name], binary=True)
                crest = ImageOps.contain(Image.open(io.BytesIO(data)).convert('RGBA'),(30,30))
                image.paste(crest,(crest_x,y+16),crest)
                loaded += 1
            except Exception:
                pass
            text(TEAM_NAMES.get(name,name),label_x,y+10,21,label_w,'white','right' if home else 'left')
            text(name,label_x,y+40,13,label_w,'#b0c1b4','right' if home else 'left')
        score=match['score'].replace('–','-')
        text(score,x+w*0.445,y+13,27,w*0.145,'#d5f48f')
        text(match.get('decision') or match['league'],x+w*0.40,y+52,13,w*0.24,'#b0c1b4')
    draw.text((56,1242),f"{len(matches)}场 / matches · LA {report['end'][11:16]} · 单张全览 / All results",font=font(22),fill='#b0c1b4')
    path=folder/f"cover-{report['day']}-social-1.png"
    path.parent.mkdir(parents=True,exist_ok=True)
    image.save(path,'PNG',optimize=True)
    return [{'filename':path.name,'url':prefix+'/'+path.name,'matches':len(matches),'team_crests_embedded':loaded}]
