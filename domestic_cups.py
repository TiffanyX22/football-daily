"""Senior men's domestic knockout competitions covered alongside the five leagues."""
import datetime as dt
from pathlib import Path

CUTOFF_ROOT = Path('data/cup-cutoffs')


NAMES = {
    'eng.fa': ('英格兰足总杯', 'FA Cup'),
    'eng.league_cup': ('英格兰联赛杯', 'League Cup'),
    'eng.charity': ('英格兰社区盾', 'FA Community Shield'),
    'esp.copa_del_rey': ('西班牙国王杯', 'Copa del Rey'),
    'esp.super_cup': ('西班牙超级杯', 'Supercopa de España'),
    'ita.coppa_italia': ('意大利杯', 'Coppa Italia'),
    'ita.super_cup': ('意大利超级杯', 'Supercoppa Italiana'),
    'ger.dfb_pokal': ('德国杯', 'DFB-Pokal'),
    'ger.super_cup': ('德国超级杯', 'German Supercup'),
    'fra.coupe_de_france': ('法国杯', 'Coupe de France'),
    'fra.super_cup': ('法国超级杯', 'Trophée des Champions'),
}
DOMAINS = {
    'eng': ['thefa.com', 'englandfootball.com'], 'esp': ['rfef.es'], 'ita': ['legaseriea.it'],
    'ger': ['dfb.de', 'sportschau.de'], 'fra': ['fff.fr', 'lfp.fr'],
}
CREST_FALLBACKS = {
    "Reus FC Reddis": "https://static.prisa.com/aside/resizer/resize/img/sports/football/teams/68832506cd3df64.png?width=44&height=44",
    "Antequera CF": "https://static.prisa.com/aside/resizer/resize/img/sports/football/teams/735.png?width=44&height=44",
    "CE Europa": "https://static.prisa.com/aside/resizer/resize/img/sports/football/teams/654.png?width=44&height=44",
    "CD Extremadura": "https://static.prisa.com/aside/resizer/resize/img/sports/football/teams/6193.png?width=44&height=44",
    "Gimnástica Torrelavega": "https://static.prisa.com/aside/resizer/resize/img/sports/football/teams/493.png?width=44&height=44"
}
STAGES = {
    'round-of-64': ('六十四强', 'Round of 64'), 'round-of-32': ('三十二强', 'Round of 32'),
    'round-of-16': ('十六强', 'Round of 16'), 'quarterfinals': ('四分之一决赛', 'Quarter-finals'),
    'semifinals': ('半决赛', 'Semi-finals'), 'final': ('决赛', 'Final'),
    'first-round': ('第一轮', 'First round'), 'second-round': ('第二轮', 'Second round'),
    'third-round': ('第三轮', 'Third round'), 'fourth-round': ('第四轮', 'Fourth round'),
    'fifth-round': ('第五轮', 'Fifth round'),
}


def terminal_time(summary, competition):
    status = competition['status']['type'].get('name')
    terminal = {'end-match', 'end-shootout'}
    if status != 'STATUS_FINAL_PEN':
        terminal.add('end-extra-time')
        if status != 'STATUS_FINAL_AET':
            terminal.add('end-regular-time')
    return max((dt.datetime.fromisoformat(p['wallclock'].replace('Z', '+00:00')) for p in summary.get('keyEvents', [])
                if p.get('type', {}).get('type') in terminal and p.get('wallclock')), default=None)


def outcome(slug, event, competition, sides):
    stage = event.get('season', {}).get('slug', '')
    stage = {'finals': 'final', 'quarter-finals': 'quarterfinals', 'semi-finals': 'semifinals'}.get(stage, stage)
    details = competition.get('altGameNote', '')
    stage_zh, stage_en = STAGES.get(stage, ('', details or stage.replace('-', ' ')))
    stage_label = ' / '.join(x for x in (stage_zh, stage_en) if x)
    status = competition.get('status', {}).get('type', {}).get('name')
    pens = [s.get('shootoutScore') for s in sides]
    decision = ''
    if status == 'STATUS_FINAL_PEN' and all(v is not None for v in pens):
        decision = '点球 / Pens ' + '–'.join(str(int(float(v))) for v in pens)
    elif status == 'STATUS_FINAL_AET':
        decision = '加时 / AET'

    notes = ' · '.join(n['headline'] for n in competition.get('notes', []) if n.get('headline'))
    context = (details + ' ' + notes + ' ' + stage).lower()
    semifinal = 'semi' in context
    two_legged = (semifinal and slug in ('eng.league_cup', 'esp.copa_del_rey', 'ita.coppa_italia')
                  or any(word in context for word in (' leg', '-leg', 'aggregate')))
    winner = next((s['team']['displayName'] for s in sides if s.get('winner') is True), '')
    is_final = (stage == 'final' or details.lower().rsplit(' - ', 1)[-1].strip() == 'final'
                or slug in ('eng.charity', 'ger.super_cup', 'fra.super_cup'))
    if two_legged:
        impact = notes or '两回合按总比分决定晋级 / Decided on aggregate'
    elif winner and is_final:
        impact = f'{winner} 夺冠 / Winners'
    elif winner:
        impact = f'{winner} 晋级 / Advance'
    else:
        impact = notes or '晋级结果待确认 / Qualification pending'
    return {'cup_stage': stage_label, 'decision': decision, 'impact': impact, 'standings': []}
