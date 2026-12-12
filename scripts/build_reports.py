#!/usr/bin/env python3
"""Генератор отчётов NASRAL 2026.

Собирает из data/raw/action-logs/player-*.json:
  data/derived/reports/index.html    — сводное сравнение игроков
  data/derived/reports/player-N.html — дашборд игрока: эффекты, кто кидал, очки

Новый игрок: положить player-<id>.json в data/raw/action-logs/ и перезапустить.
"""
import glob
import json
import os
import re
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, 'data')
API = 'https://api.nasral.pro/api'
MSK = timezone(timedelta(hours=3))
PALETTES = [
    ['#efaee6', '#c084fc'], ['#a78bfa', '#818cf8'], ['#f5a97f', '#fb923c'],
    ['#6fd39a', '#34d399'], ['#93c5fd', '#60a5fa'], ['#f9a8d4', '#f472b6'],
]


def get(url):
    req = urllib.request.Request(url, headers={'accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)['data']


def to_msk(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone(MSK)


def analyze(logs, effects, players):
    logs = sorted(logs, key=lambda l: l['id'])      # хронология для атрибуции очков
    impact_of = lambda n: effects.get(n, {}).get('impact', 'neutral')

    en = [l for l in logs if l['actionType'] == 'effect-notification']
    rolled = [l for l in en if l['actionData'].get('kind') == 'rolled']
    rec = [l for l in en if l['actionData'].get('kind') == 'received']
    obt = rolled + rec

    c_all = Counter(impact_of((l['actionData'].get('effect') or {}).get('effectName')) for l in obt)
    totals = {'obtained': len(obt), 'rolled': len(rolled), 'received': len(rec),
              'positive': c_all['positive'], 'negative': c_all['negative'], 'neutral': c_all['neutral']}

    # кто прислал (только received)
    src = defaultdict(Counter)
    for l in rec:
        d = l['actionData']
        key = ('Судья', 'judge') if d.get('sourceKind') == 'judge' \
            else (players.get(d.get('fromPlayerId'), str(d.get('fromPlayerId'))), 'player')
        src[key][impact_of((d.get('effect') or {}).get('effectName'))] += 1

    # структура эффектов по источникам: свои броски / игроки / судья
    src_imp = defaultdict(Counter)
    for l in rolled:
        src_imp['own'][impact_of((l['actionData'].get('effect') or {}).get('effectName'))] += 1
    for l in rec:
        k = 'judge' if l['actionData'].get('sourceKind') == 'judge' else 'players'
        src_imp[k][impact_of((l['actionData'].get('effect') or {}).get('effectName'))] += 1

    # атрибуция ggp: строка ggp.lines относится к последнему полученному эффекту с тем же именем
    last = {}                # effectName -> (бакет 'own'/'players'/'judge', имя отправителя)
    pts = defaultdict(int)   # (бакет, 'plus' | 'minus') -> сумма delta
    snd_p, snd_m = Counter(), Counter()
    plus = minus = unattr = 0
    for l in logs:
        ad = l.get('actionData') or {}
        if l['actionType'] == 'effect-notification' and ad.get('kind') in ('rolled', 'received'):
            eff = (ad.get('effect') or {}).get('effectName')
            if eff:
                if ad['kind'] == 'rolled':
                    last[eff] = ('own', None)
                else:
                    judge = ad.get('sourceKind') == 'judge'
                    last[eff] = ('judge' if judge else 'players',
                                 'Судья' if judge else players.get(ad.get('fromPlayerId'), '—'))
        for ln in (l.get('ggp') or {}).get('lines') or []:
            if not ln.get('effectName'):
                continue
            d = int(ln.get('delta', 0))
            plus += d if d > 0 else 0
            minus += d if d < 0 else 0
            origin = last.get(ln['effectName'])
            if origin is None:
                unattr += d
                continue
            bucket, snd = origin
            pts[(bucket, 'plus' if d > 0 else 'minus')] += d
            if snd:
                (snd_p if d > 0 else snd_m)[snd] += d

    def pm(bucket):
        p, m = pts[(bucket, 'plus')], pts[(bucket, 'minus')]
        return {'plus': p, 'minus': m, 'net': p + m}

    own, pl, jud = pm('own'), pm('players'), pm('judge')
    dates = sorted(to_msk(l['createdAt']).date() for l in logs)

    def mx(name, color, cnt, imp, p):
        return {'name': name, 'color': color, 'count': cnt, **imp,
                'plus': p['plus'], 'minus': p['minus']}

    matrix = [
        mx('Свои броски', '#a78bfa', len(rolled), src_imp['own'], own),
        mx('От игроков', '#efaee6', sum(src_imp['players'].values()), src_imp['players'], pl),
        mx('От судьи', '#f5a97f', sum(src_imp['judge'].values()), src_imp['judge'], jud),
    ]
    total_row = mx('Итого', None, len(obt), c_all, {'plus': plus, 'minus': minus})
    total_row['is_total'] = True
    matrix.append(total_row)

    senders = [{'name': k[0], 'kind': k[1], 'count': sum(c.values()), **c,
                'plus': snd_p[k[0]], 'minus': snd_m[k[0]]}
               for k, c in src.items()]
    senders.sort(key=lambda s: (-s['count'], s['plus'] + s['minus']))

    return {
        'period': {'from': dates[0].strftime('%d.%m.%Y'), 'to': dates[-1].strftime('%d.%m.%Y')},
        'totals': totals,
        'matrix': matrix,
        'senders': senders,
        'points': {'plus': plus, 'minus': minus, 'net': plus + minus,
                   'own': own, 'players': pl, 'judge': jud, 'unattributed': unattr},
        'ggp': {'plus': plus, 'minus': minus, 'net': plus + minus},
    }

    dates = sorted(to_msk(l['createdAt']).date() for l in logs)
    senders = [{'name': k[0], 'kind': k[1], 'total': sum(c.values()),
                'positive': c['positive'], 'negative': c['negative'], 'neutral': c['neutral'],
                'ggp': sender_g.get(k[0], 0)}
               for k, c in src.items()]
    senders.sort(key=lambda s: (-s['total'], s['ggp']))

    return {
        'period': {'from': dates[0].strftime('%d.%m.%Y'), 'to': dates[-1].strftime('%d.%m.%Y')},
        'totals': totals,
        'src_counts': {'own': len(rolled),
                       'players': sum(1 for l in rec if l['actionData'].get('sourceKind') != 'judge'),
                       'judge': sum(1 for l in rec if l['actionData'].get('sourceKind') == 'judge')},
        'senders': senders,
        'points': {'plus': plus, 'minus': minus, 'net': plus + minus,
                   'own': {'plus': own_p, 'minus': own_m, 'net': own_p + own_m},
                   'others': {'plus': oth_p, 'minus': oth_m, 'net': oth_p + oth_m},
                   'unattributed': unattr},
        'ggp': {'plus': plus, 'minus': minus, 'net': plus + minus},
    }


REPORT_CSS = r''':root{
  --bg:#1b1b1e; --card:#242428; --card2:#2a2a2f; --inner:#1e1e22;
  --border:rgba(255,255,255,.06); --border2:rgba(255,255,255,.12);
  --text:#f4f3f6; --muted:#a5a3ad; --faint:#74727c;
  --pink:#efaee6; --violet:#a78bfa; --purple:#8b5cf6; --orange:#f5a97f;
  --pos:#6fd39a; --neg:#f77c6e; --neu:#9aa3b5;
  --pos-bg:rgba(111,211,154,.13); --neg-bg:rgba(247,124,110,.13); --neu-bg:rgba(154,163,181,.13);
  --pink-bg:rgba(239,174,230,.13); --violet-bg:rgba(167,139,250,.14); --orange-bg:rgba(245,169,127,.14);
  --r:20px;
}
*{box-sizing:border-box;margin:0;padding:0}
html{scroll-behavior:smooth}
body{
  background:
    radial-gradient(1000px 480px at 15% -120px, rgba(139,92,246,.14), transparent 60%),
    radial-gradient(900px 420px at 100% 0%, rgba(239,174,230,.08), transparent 55%),
    var(--bg);
  color:var(--text); font-size:14.5px; line-height:1.5; min-height:100vh;
  font-family:"Inter",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  -webkit-font-smoothing:antialiased;
}
::selection{background:rgba(167,139,250,.35)}
.layout{display:flex;min-height:100vh}
.sidebar{
  width:78px; position:fixed; top:0; bottom:0; left:0; z-index:10;
  display:flex; flex-direction:column; align-items:center; gap:12px; padding:20px 0;
  border-right:1px solid var(--border); background:rgba(255,255,255,.015);
}
.logo{
  width:42px;height:42px;border-radius:14px;
  background:linear-gradient(135deg,var(--pink),var(--purple));
  display:flex;align-items:center;justify-content:center;
  font-weight:800;font-size:19px;color:#17171a; margin-bottom:8px;
  box-shadow:0 6px 18px rgba(139,92,246,.35);
}
.side-link{
  width:44px;height:44px;border-radius:14px;text-decoration:none;
  display:flex;align-items:center;justify-content:center;
  color:var(--faint);font-size:17px;transition:.15s;
}
.side-link:hover{background:var(--card2);color:var(--text)}
.side-link.active{background:var(--violet-bg);color:var(--violet)}
.side-spacer{flex:1}
.avatar{
  width:44px;height:44px;border-radius:50%;flex:none;
  display:flex;align-items:center;justify-content:center;
  font-weight:700;font-size:16px;color:#17171a;
  box-shadow:0 4px 14px rgba(0,0,0,.35);
}
.main{flex:1;margin-left:78px;padding:26px 32px 56px;width:100%;max-width:1240px}
@media(max-width:860px){.sidebar{display:none}.main{margin-left:0;padding:18px 14px 40px}}
h1{font-size:25px;font-weight:700;letter-spacing:-.02em}
h2{font-size:16px;font-weight:600;letter-spacing:-.01em;margin-bottom:14px}
.header{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:18px}
.sub{color:var(--muted);font-size:13.5px;margin-top:3px}
.back{display:inline-flex;align-items:center;gap:6px;color:var(--muted);text-decoration:none;font-size:13px;margin-bottom:10px}
.back:hover{color:var(--text)}
.pills{display:flex;gap:8px;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;gap:7px;border:1px solid var(--border);background:var(--card);border-radius:999px;padding:7px 14px;font-size:13px;color:var(--muted)}
.pill b{color:var(--text);font-variant-numeric:tabular-nums}
.pill.pos b{color:var(--pos)} .pill.neg b{color:var(--neg)}
.grid{display:grid;gap:14px}
.two{grid-template-columns:1fr 1fr}
@media(max-width:900px){.two{grid-template-columns:1fr}}
.cmp{margin-bottom:14px}
.sub-hint{font-size:12px;color:var(--muted);margin:-4px 0 12px}
.rt-cols{display:grid;grid-template-columns:1fr 1fr;gap:0 28px}
@media(max-width:900px){.rt-cols{grid-template-columns:1fr}}
.gl-cols{display:grid;grid-template-columns:1fr 1fr;gap:0 28px}
@media(max-width:900px){.gl-cols{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--r);padding:20px;box-shadow:0 10px 28px rgba(0,0,0,.22)}
.card.flat{box-shadow:none}
.rt-row{display:grid;grid-template-columns:minmax(110px,1fr) 1.1fr 48px 50px;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--border);font-size:13px}
.rt-row:last-child{border-bottom:none}
.rt-track{position:relative;height:13px;border-radius:6px;background:var(--inner);overflow:hidden}
.rt-bar{position:absolute;left:0;top:0;height:100%;border-radius:6px}
.rt-mark{position:absolute;top:-1px;bottom:-1px;width:2px;background:rgba(255,255,255,.5)}
.rt-val{text-align:right;font-variant-numeric:tabular-nums;font-weight:700}
.rt-cnt{font-size:11.5px;color:var(--muted);text-align:right;font-variant-numeric:tabular-nums}
.gl-title{font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px}
.gl-row{display:grid;grid-template-columns:18px 1fr auto;gap:10px;align-items:center;padding:8px 0;border-bottom:1px solid var(--border);font-size:13px;cursor:pointer}
.gl-row:hover .nm2{color:var(--violet)}
.gl-row:last-child{border-bottom:none}
.gl-rank{color:var(--faint);font-size:12px;font-variant-numeric:tabular-nums}
.gl-track{height:7px;border-radius:4px;background:var(--inner);overflow:hidden;margin-top:5px}
.gl-track i{display:block;height:100%;border-radius:4px}
.av-s{width:22px;height:22px;font-size:11px;flex:none}
.nm2{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12.5px;color:var(--muted);margin-top:12px}
.legend b{color:var(--text);font-variant-numeric:tabular-nums}
.dot{width:8px;height:8px;border-radius:3px;display:inline-block;margin-right:6px}
.bar-track{background:var(--inner);border-radius:8px;height:24px;overflow:hidden;display:flex}
.bar-seg{height:100%;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:600;color:#17171a;transition:width .5s ease}
.split-row{margin-bottom:16px}
.split-row:last-child{margin-bottom:0}
.split-head{display:flex;justify-content:space-between;font-size:13px;color:var(--muted);margin-bottom:6px}
.split-head b{color:var(--text);font-variant-numeric:tabular-nums}
.src-row{display:grid;grid-template-columns:130px 1fr 34px;align-items:center;gap:10px;margin-bottom:9px;font-size:13px}
.src-row:last-child{margin-bottom:0}
.src-name{color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:7px}
.src-ic{width:22px;height:22px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;font-size:11px;background:var(--violet-bg)}
.src-ic.judge{background:var(--orange-bg)}
.src-bar{height:16px;border-radius:6px;background:var(--inner);overflow:hidden}
.src-fill{display:flex;height:100%;transition:width .5s ease}
.src-fill i{height:100%}
.src-cnt{text-align:right;font-variant-numeric:tabular-nums;color:var(--muted)}
.ggp-sum{display:flex;gap:18px;margin-bottom:16px;font-size:12.5px;color:var(--muted);flex-wrap:wrap}
.ggp-sum b{font-variant-numeric:tabular-nums;font-size:15px;color:var(--text)}
.ggp-sum .p{color:var(--pos)} .ggp-sum .n{color:var(--neg)}
.ggp-row{display:grid;grid-template-columns:minmax(140px,210px) 1fr 58px;align-items:center;gap:10px;margin-bottom:8px;font-size:12.5px}
.ggp-row:last-child{margin-bottom:0}
.ggp-name{color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ggp-track{position:relative;height:15px;border-radius:6px;background:var(--inner)}
.ggp-fill{position:absolute;top:0;bottom:0;border-radius:6px;transition:width .5s ease;opacity:.9}
.ggp-fill.neg{left:0;background:var(--neg)} .ggp-fill.pos{right:0;background:var(--pos)}
.ggp-val{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
.ggp-val.neg{color:var(--neg)} .ggp-val.pos{color:var(--pos)}
.tl-wrap{max-height:400px;overflow-y:auto;padding-right:6px}
.tl-wrap::-webkit-scrollbar{width:8px}
.tl-wrap::-webkit-scrollbar-thumb{background:#3a3a41;border-radius:99px}
.tl-row{display:grid;grid-template-columns:92px 130px 1fr 88px;gap:10px;align-items:center;padding:9px 0;border-bottom:1px solid var(--border);font-size:13px}
.tl-row:last-child{border-bottom:none}
.tl-date{color:var(--faint);font-variant-numeric:tabular-nums;font-size:12px}
.tl-src{color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tl-eff{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chip{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:600;text-align:center}
.chip.pos{background:var(--pos-bg);color:var(--pos)}
.chip.neg{background:var(--neg-bg);color:var(--neg)}
.chip.neu{background:var(--neu-bg);color:var(--neu)}
.method{font-size:12.5px;color:var(--muted)}
.method li{margin-left:16px;margin-bottom:4px}
.method code{background:var(--inner);border-radius:5px;padding:1px 5px;font-size:11.5px}
details summary{cursor:pointer;color:var(--violet);font-size:13px;font-weight:600;list-style:none}
details summary::-webkit-details-marker{display:none}
details[open] summary{margin-bottom:10px}
.footer{color:var(--faint);font-size:12px;margin-top:16px}
.chart-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:6px}
.chart-head .legend{margin-top:0}
.search{display:flex;align-items:center;gap:10px;background:var(--card);border:1px solid var(--border);border-radius:999px;padding:10px 18px;min-width:250px;color:var(--faint)}
.search input{background:none;border:none;outline:none;color:var(--text);font-size:13.5px;width:100%}
.search input::placeholder{color:var(--faint)}
.tbl-wrap{overflow-x:auto}
.tbl{min-width:920px}
.thead{display:grid;grid-template-columns:230px 90px 190px 60px 60px 64px 64px 84px 84px 36px;gap:12px;align-items:center;padding:0 18px 10px;color:var(--faint);font-size:11.5px;text-transform:uppercase;letter-spacing:.07em;border-bottom:1px solid var(--border)}
.th{cursor:pointer;user-select:none;display:flex;align-items:center;gap:4px}
.th:hover{color:var(--muted)}
.th.on{color:var(--violet)}
.trow{display:grid;grid-template-columns:230px 90px 190px 60px 60px 64px 64px 84px 84px 36px;gap:12px;align-items:center;padding:14px 18px;border-bottom:1px solid var(--border);cursor:pointer;transition:.15s}
.trow:hover{background:var(--card2)}
.trow:last-child{border-bottom:none}
.tname{display:flex;align-items:center;gap:12px;min-width:0}
.tname .avatar{width:40px;height:40px;font-size:14px}
.tname .nm{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tname .meta{font-size:11.5px;color:var(--faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tnum{font-variant-numeric:tabular-nums;font-weight:600}
.tnum.pos{color:var(--pos)} .tnum.neg{color:var(--neg)} .tnum.neu{color:var(--neu)}
.mini{height:8px;border-radius:99px;background:var(--inner);overflow:hidden;display:flex}
.mini i{display:block;height:100%}
.chev{color:var(--faint);text-align:right;transition:.15s;font-size:16px}
.trow:hover .chev{color:var(--violet);transform:translateX(2px)}
.strip{display:flex;align-items:center;gap:22px;flex-wrap:wrap;margin-bottom:18px}
.strip .n{font-size:34px;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums;line-height:1.1}
.strip .lbl{font-size:12px;color:var(--muted);margin-top:2px;white-space:nowrap}
.strip .bar{flex:1;min-width:140px;height:12px}
.stat{font-size:13px;color:var(--muted);white-space:nowrap}
.stat b{font-size:17px;font-weight:700;margin-right:6px;font-variant-numeric:tabular-nums}
.mx-scroll{overflow-x:auto}
.mx-head,.mx-row{display:grid;grid-template-columns:minmax(150px,1.4fr) 60px 110px 64px 64px 84px;gap:12px;align-items:center;min-width:580px;padding:10px 0;border-bottom:1px solid var(--border);font-size:13.5px}
.mx-head{color:var(--faint);font-size:11.5px;text-transform:uppercase;letter-spacing:.06em}
.mx-row .nm{display:flex;align-items:center;gap:10px;font-weight:600;min-width:0}
.mx-row .nm span:last-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mdot{width:9px;height:9px;border-radius:50%;flex:none}
.mx-row .tnum{font-variant-numeric:tabular-nums;font-weight:600;text-align:right}
.mx-row.total{border-bottom:none;padding-top:12px;font-weight:700}
'''

INDEX_HTML = r'''<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Сравнение игроков · NASRAL 2026</title>
<style>
__CSS__
</style>
</head>
<body>
<div class="layout">
  <aside class="sidebar">
    <div class="logo">N</div>
    <a class="side-link active" href="index.html" title="Сравнение игроков">⌂</a>
    <a class="side-link" id="sideDash" title="Дашборд игрока">◔</a>
    <div class="side-spacer"></div>
    <div class="avatar" style="background:linear-gradient(135deg,var(--violet),var(--purple))">★</div>
  </aside>
  <main class="main">
    <div class="header">
      <div>
        <h1>Сравнение игроков</h1>
        <div class="sub" id="subTitle">—</div>
      </div>
      <label class="search">⌕ <input id="q" placeholder="Поиск игрока или id…"></label>
    </div>

    <div class="card cmp">
      <h2>Коэффициент позитив / негатив</h2>
      <div class="sub-hint">K = позитивных ÷ негативных. Метка на полосе — паритет 1.0: столбик правее метки — позитивных больше</div>
      <div class="rt-cols" id="ratioList"></div>
    </div>

    <div class="card cmp">
      <h2>Кроны на эффектах</h2>
      <div class="sub-hint">net ggp: кто больше получил и кто больше потерял (клик — дашборд игрока)</div>
      <div class="gl-cols">
        <div><div class="gl-title" style="color:var(--pos)">▲ Получили больше всех</div><div id="topGain"></div></div>
        <div><div class="gl-title" style="color:var(--neg)">▼ Потеряли больше всех</div><div id="topLoss"></div></div>
      </div>
    </div>

    <div class="card">
      <h2>Игроки</h2>
      <div class="tbl-wrap">
        <div class="tbl">
          <div class="thead" id="thead"></div>
          <div id="rows"></div>
        </div>
      </div>
    </div>
    <div class="footer" id="footer"></div>
  </main>
</div>
<script>
__DATA__
const $ = id => document.getElementById(id);
const fmt = n => (n > 0 ? '+' : '') + n;
const pct = (n, d) => d ? Math.round(n / d * 100) : 0;
const color = imp => imp === 'positive' ? '#6fd39a' : imp === 'negative' ? '#f77c6e' : '#9aa3b5';

let sortKey = 'obtained', sortDir = -1, query = '';

const COLS = [
  { k: 'name', t: 'Игрок' },
  { k: 'obtained', t: 'Эффектов' },
  { t: 'Структура' },
  { k: 'positive', t: '+' },
  { k: 'negative', t: '−' },
  { k: 'neutral', t: 'Нейтр' },
  { k: 'ratio', t: 'K +/−' },
  { k: 'received', t: 'Прислано' },
  { k: 'net', t: 'ggp' },
];

const ratio = p => p.totals.negative ? p.totals.positive / p.totals.negative : Infinity;
const ratioTxt = k => k === Infinity ? '∞' : k.toFixed(1) + '×';

const getVal = (p, k) => k === 'name' ? p.name.toLowerCase() : k === 'net' ? p.ggp.net : k === 'ratio' ? ratio(p) : p.totals[k];

function rowsData() {
  let arr = DATA.players.slice();
  if (query) arr = arr.filter(p => (p.name + ' ' + p.id).toLowerCase().includes(query));
  arr.sort((a, b) => {
    const va = getVal(a, sortKey), vb = getVal(b, sortKey);
    return (va < vb ? -1 : va > vb ? 1 : 0) * sortDir;
  });
  return arr;
}

function renderHead() {
  $('thead').innerHTML = COLS.map(c => c.k
    ? `<div class="th ${sortKey === c.k ? 'on' : ''}" data-k="${c.k}">${c.t}${sortKey === c.k ? (sortDir < 0 ? ' ↓' : ' ↑') : ''}</div>`
    : `<div>${c.t}</div>`).join('') + '<div></div>';
}

function renderRows() {
  const arr = rowsData();
  if (!arr.length) {
    $('rows').innerHTML = '<div style="padding:26px;text-align:center;color:var(--faint)">Ничего не найдено</div>';
    return;
  }
  $('rows').innerHTML = arr.map(p => {
    const t = p.totals;
    const seg = (imp, v) => v ? `<i style="width:${pct(v, t.obtained)}%;background:${color(imp)}"></i>` : '';
    return `<div class="trow" data-id="${p.id}">
      <div class="tname">
        <div class="avatar" style="background:linear-gradient(135deg,${p.palette[0]},${p.palette[1]})">${p.initial}</div>
        <div style="min-width:0">
          <div class="nm">${p.name}</div>
          <div class="meta">id ${p.id} · ${p.period.from} — ${p.period.to}</div>
        </div>
      </div>
      <div class="tnum">${t.obtained}</div>
      <div class="mini">${seg('positive', t.positive)}${seg('negative', t.negative)}${seg('neutral', t.neutral)}</div>
      <div class="tnum pos">${t.positive}</div>
      <div class="tnum neg">${t.negative}</div>
      <div class="tnum neu">${t.neutral}</div>
      <div class="tnum ${ratio(p) >= 1 ? 'pos' : 'neg'}">${ratioTxt(ratio(p))}</div>
      <div class="tnum">${t.received}</div>
      <div class="tnum ${p.ggp.net < 0 ? 'neg' : 'pos'}">${fmt(p.ggp.net)}</div>
      <div class="chev">→</div>
    </div>`;
  }).join('');
}

function render() {
  renderHead();
  renderRows();
}

function renderRatio() {
  const arr = DATA.players.slice().sort((a, b) => ratio(b) - ratio(a));
  const maxK = Math.max(2, ...arr.map(ratio).filter(Number.isFinite));
  const half = Math.ceil(arr.length / 2);
  const col = list => list.map(p => {
    const k = ratio(p), w = Math.min(k / maxK * 100, 100), cls = k >= 1 ? 'pos' : 'neg';
    return `<div class="rt-row">
      <div class="src-name"><span class="avatar av-s" style="background:linear-gradient(135deg,${p.palette[0]},${p.palette[1]})">${p.initial}</span><span class="nm2">${p.name}</span></div>
      <div class="rt-track"><i class="rt-bar" style="width:${w}%;background:var(--${cls})"></i><i class="rt-mark" style="left:${Math.min(100 / maxK, 96)}%"></i></div>
      <div class="rt-val ${cls}">${ratioTxt(k)}</div>
      <div class="rt-cnt">${p.totals.positive}/${p.totals.negative}</div>
    </div>`;
  }).join('');
  $('ratioList').innerHTML = `<div>${col(arr.slice(0, half))}</div><div>${col(arr.slice(half))}</div>`;
}

function renderTop() {
  const gains = DATA.players.filter(p => p.ggp.net > 0).sort((a, b) => b.ggp.net - a.ggp.net).slice(0, 5);
  const losses = DATA.players.filter(p => p.ggp.net < 0).sort((a, b) => a.ggp.net - b.ggp.net).slice(0, 5);
  const list = (arr, sign) => {
    const max = Math.max(...arr.map(p => Math.abs(p.ggp.net)), 1);
    return arr.map((p, i) => `<div class="gl-row" data-id="${p.id}">
      <div class="gl-rank">${i + 1}</div>
      <div>
        <div class="nm2">${p.name}</div>
        <div class="gl-track"><i style="width:${Math.round(Math.abs(p.ggp.net) / max * 100)}%;background:var(--${sign})"></i></div>
      </div>
      <div class="tnum ${sign}">${fmt(p.ggp.net)}</div>
    </div>`).join('');
  };
  $('topGain').innerHTML = list(gains, 'pos');
  $('topLoss').innerHTML = list(losses, 'neg');
}

function init() {
  const A = DATA.agg;
  $('subTitle').textContent = `NASRAL 2026 · игроков: ${A.players} · эффектов: ${A.obtained} (${A.rolled} своих + ${A.received} прислали) · net ggp: ${fmt(A.net)} · ${DATA.period.from} — ${DATA.period.to}`;
  if (DATA.players.length) $('sideDash').href = `player-${DATA.players[0].id}.html`;
  $('footer').textContent = DATA.footer;
  renderRatio();
  renderTop();
  render();
}

$('thead').addEventListener('click', e => {
  const th = e.target.closest('.th');
  if (!th) return;
  const k = th.dataset.k;
  if (sortKey === k) sortDir *= -1;
  else { sortKey = k; sortDir = k === 'name' ? 1 : -1; }
  render();
});
$('rows').addEventListener('click', e => {
  const r = e.target.closest('.trow');
  if (r) location.href = `player-${r.dataset.id}.html`;
});
$('q').addEventListener('input', e => {
  query = e.target.value.trim().toLowerCase();
  render();
});
['topGain', 'topLoss'].forEach(id => $(id).addEventListener('click', e => {
  const r = e.target.closest('.gl-row');
  if (r) location.href = `player-${r.dataset.id}.html`;
}));
init();
</script>
</body>
</html>
'''

PLAYER_HTML = r'''<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__ · NASRAL 2026</title>
<style>
__CSS__
</style>
</head>
<body>
<div class="layout">
  <aside class="sidebar">
    <div class="logo">N</div>
    <a class="side-link" href="index.html" title="Сравнение игроков">⌂</a>
    <a class="side-link active" title="Дашборд игрока">◔</a>
    <div class="side-spacer"></div>
    <div class="avatar" id="sideAvatar">?</div>
  </aside>
  <main class="main">
    <a class="back" href="index.html">← Все игроки</a>
    <div class="header">
      <div>
        <h1 id="playerName">—</h1>
        <div class="sub" id="period">—</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:14px">
      <h2>Эффекты и очки</h2>
      <div class="strip">
        <div>
          <div class="n" id="sTotal">—</div>
          <div class="lbl">всего эффектов</div>
        </div>
        <div class="bar-track bar" id="stripBar"></div>
        <span class="stat"><b style="color:var(--pos)" id="sPos">—</b>позитив</span>
        <span class="stat"><b style="color:var(--neg)" id="sNeg">—</b>негатив</span>
        <span class="stat"><b style="color:var(--neu)" id="sNeu">—</b>нейтрал</span>
      </div>
      <div class="mx-scroll">
        <div class="mx-head">
          <div>Источник</div>
          <div style="text-align:right">Штук</div>
          <div>Структура</div>
          <div style="text-align:right">+</div>
          <div style="text-align:right">−</div>
          <div style="text-align:right">Итог ggp</div>
        </div>
        <div id="matrix"></div>
      </div>
    </div>

    <div class="card">
      <h2>Кто кидал</h2>
      <div class="mx-scroll">
        <div class="mx-head">
          <div>Игрок / судья</div>
          <div style="text-align:right">Штук</div>
          <div>Структура</div>
          <div style="text-align:right">+</div>
          <div style="text-align:right">−</div>
          <div style="text-align:right">Итог ggp</div>
        </div>
        <div id="senders"></div>
      </div>
    </div>

    <div class="footer" id="footer"></div>
  </main>
</div>
<script>
__DATA__
const $ = id => document.getElementById(id);
const fmt = n => (n > 0 ? '+' : '') + n;
const pct = (n, d) => d ? Math.round(n / d * 100) : 0;
const color = imp => imp === 'positive' ? '#6fd39a' : imp === 'negative' ? '#f77c6e' : '#9aa3b5';

function palFor(name) {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return DATA.palettes[h % DATA.palettes.length];
}

function miniBar(r) {
  return ['positive', 'negative', 'neutral']
    .map(k => r[k] ? `<i style="width:${pct(r[k], r.count)}%;background:${color(k)}"></i>` : '').join('');
}

function mxRow(r, icon, isTotal) {
  const net = r.plus + r.minus;
  const ncls = net < 0 ? 'neg' : net > 0 ? 'pos' : 'neu';
  return `<div class="mx-row${isTotal ? ' total' : ''}">
    <div class="nm">${icon}<span>${r.name}</span></div>
    <div class="tnum">${r.count}</div>
    <div class="mini">${miniBar(r)}</div>
    <div class="tnum pos">+${r.plus}</div>
    <div class="tnum neg">${r.minus}</div>
    <div class="tnum ${ncls}">${fmt(net)}</div>
  </div>`;
}

function renderStrip() {
  const t = DATA.totals;
  $('sTotal').textContent = t.obtained;
  $('sPos').textContent = t.positive;
  $('sNeg').textContent = t.negative;
  $('sNeu').textContent = t.neutral;
  $('stripBar').innerHTML = ['positive', 'negative', 'neutral']
    .map(k => t[k] ? `<div class="bar-seg" style="width:${pct(t[k], t.obtained)}%;background:${color(k)}"></div>` : '').join('');
}

function renderMatrix() {
  $('matrix').innerHTML = DATA.matrix.map(r =>
    mxRow(r, r.is_total ? '' : `<span class="mdot" style="background:${r.color}"></span>`, !!r.is_total)
  ).join('');
}

function renderSenders() {
  $('senders').innerHTML = DATA.senders.map(s => {
    const icon = s.kind === 'judge'
      ? `<span class="src-ic judge">⚖</span>`
      : (() => { const p = palFor(s.name); return `<span class="src-ic" style="background:linear-gradient(135deg,${p[0]},${p[1]});color:#17171a;font-weight:700">${s.name[0].toUpperCase()}</span>`; })();
    return mxRow(s, icon, false);
  }).join('');
}

function init() {
  const av = $('sideAvatar');
  av.textContent = DATA.initial;
  av.style.background = `linear-gradient(135deg,${DATA.palette[0]},${DATA.palette[1]})`;
  document.title = `${DATA.player.name} — эффекты · NASRAL 2026`;
  $('playerName').textContent = DATA.player.name;
  $('period').textContent = `Игрок #${DATA.player.id} · ${DATA.period.from} — ${DATA.period.to}`;
  $('footer').textContent = DATA.footer;
  renderStrip();
  renderMatrix();
  renderSenders();
}
init();
</script>
</body>
</html>
'''


def render(tpl_name, data, title=''):
    html = {'index.html': INDEX_HTML, 'player.html': PLAYER_HTML}[tpl_name]
    html = html.replace('__CSS__', REPORT_CSS).replace('__TITLE__', title)
    return html.replace('__DATA__', 'const DATA = ' + json.dumps(data, ensure_ascii=False) + ';')


def main():
    effects = {e['name']: e for e in get(f'{API}/public/effect/list')['array']}
    players = {p['player']['id']: p['player']['name']
               for p in get(f'{API}/public/player/list')['array']}

    files = sorted(glob.glob(os.path.join(DATA_DIR, 'raw', 'action-logs', 'player-*.json')),
                   key=lambda f: int(re.search(r'player-(\d+)', f).group(1)))
    if not files:
        raise SystemExit('Нет data/raw/action-logs/player-*.json — сначала выполни python3 scripts/api.py sync')

    stamp = datetime.now(MSK).strftime('%d.%m.%Y %H:%M')
    footer = f'Данные: api.nasral.pro · action-logs · сформировано {stamp} МСК'
    report_dir = os.path.join(DATA_DIR, 'derived', 'reports')
    os.makedirs(report_dir, exist_ok=True)
    index_players = []

    for path in files:
        pid = int(re.search(r'player-(\d+)', path).group(1))
        name = players.get(pid, f'player {pid}')
        logs = json.load(open(path, encoding='utf-8'))['logs']
        if not logs:
            print(f'⚠ {name}: пустой лог, пропущен')
            continue
        a = analyze(logs, effects, players)
        pal = PALETTES[pid % len(PALETTES)]
        page = {'player': {'id': pid, 'name': name}, 'initial': name[0].upper(),
                'palette': pal, 'palettes': PALETTES, 'footer': footer, **a}
        out = os.path.join(report_dir, f'player-{pid}.html')
        open(out, 'w', encoding='utf-8').write(render('player.html', page, title=name))
        print(f'✓ {out} | эффектов {a["totals"]["obtained"]}, ggp {a["ggp"]["net"]:+d} '
              f'(свои {a["points"]["own"]["net"]:+d}, игроки {a["points"]["players"]["net"]:+d}, '
              f'судья {a["points"]["judge"]["net"]:+d}, не атрибутировано {a["points"]["unattributed"]:+d})')
        index_players.append({'id': pid, 'name': name, 'initial': name[0].upper(),
                              'palette': pal, **{k: a[k] for k in ('period', 'totals', 'ggp')}})

    agg = {
        'players': len(index_players),
        **{k: sum(p['totals'][k] for p in index_players)
           for k in ('obtained', 'rolled', 'received', 'positive', 'negative', 'neutral')},
        'net': sum(p['ggp']['net'] for p in index_players),
    }
    period = {
        'from': min(datetime.strptime(p['period']['from'], '%d.%m.%Y') for p in index_players).strftime('%d.%m.%Y'),
        'to': max(datetime.strptime(p['period']['to'], '%d.%m.%Y') for p in index_players).strftime('%d.%m.%Y'),
    }
    out = os.path.join(report_dir, 'index.html')
    open(out, 'w', encoding='utf-8').write(
        render('index.html', {'players': index_players, 'agg': agg, 'period': period, 'footer': footer}))
    print(f'✓ {out}')
    print(f'Итого: игроков {agg["players"]}, эффектов {agg["obtained"]}, net ggp {agg["net"]:+d}')


if __name__ == '__main__':
    main()
