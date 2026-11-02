"""Render TPS and online-player sample history as a PNG.

Each pixel column shows its average TPS and lowest sample. Long gaps break
the line. Pillow is required; a CJK font is used when available on the host.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TZ = timezone(timedelta(hours=8))
FONT_PATHS = (r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf', '/System/Library/Fonts/PingFang.ttc')
WIDTH, HEIGHT = 1280, 720
LEFT, RIGHT, TOP = 78, 28, 92
TPS_H, GAP, PLAYERS_H = 360, 56, 140
GAP_SECONDS = 600


def _font(size):
    for path in FONT_PATHS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _tick_step(span):
    for step in (900, 1800, 3600, 7200, 10800, 21600, 43200, 86400):
        if span / step <= 12:
            return step
    return 86400


def render(rows, since, now, title, path):
    """Write the chart to path and return (path, stats)."""
    samples = []
    for row in rows:
        stamp = _num(row.get('timestamp'))
        if stamp is None or not since <= stamp <= now:
            continue
        tps = _num(row.get('tps')) if row.get('tick_parser', 2) == 2 else None
        samples.append((stamp, tps, _num(row.get('mspt')), _num(row.get('players'))))
    samples.sort()
    # perf-samples.jsonl is read from its last 8 MiB (about 4 days): start where the samples start.
    if samples and samples[0][0] - since > 3600:
        since = samples[0][0] - 600
    width = WIDTH - LEFT - RIGHT
    span = max(60.0, now - since)

    def x_of(stamp):
        return LEFT + (stamp - since) / span * width

    tps_top, tps_bottom = TOP, TOP + TPS_H
    pl_top = tps_bottom + GAP
    pl_bottom = pl_top + PLAYERS_H
    columns = {}
    for stamp, tps, _mspt, players in samples:
        column = int(x_of(stamp))
        entry = columns.setdefault(column, {'tps': [], 'players': [], 'stamp': stamp})
        if tps is not None:
            entry['tps'].append(min(20.0, max(0.0, tps)))
        if players is not None:
            entry['players'].append(players)
    peak_players = max([max(e['players']) for e in columns.values() if e['players']] + [1])
    top_players = max(4, int(math.ceil(peak_players / 2.0)) * 2)

    def y_tps(value):
        return tps_bottom - value / 20.0 * TPS_H

    def y_players(value):
        return pl_bottom - value / top_players * PLAYERS_H

    image = Image.new('RGB', (WIDTH, HEIGHT), 'white')
    draw = ImageDraw.Draw(image)
    big, small, tiny = _font(26), _font(17), _font(15)
    draw.text((LEFT, 18), title, fill=(30, 30, 30), font=big)
    valid = [t for _s, t, _m, _p in samples if t is not None]
    if valid:
        worst = min((s for s in samples if s[1] is not None), key=lambda s: s[1])
        lag = sum(1 for _s, t, m, _p in samples if t is not None and (t < 18 or (m or 0) >= 50))
        when = datetime.fromtimestamp(worst[0], TZ).strftime('%m-%d %H:%M' if span > 86400 else '%H:%M')
        subtitle = (f'平均 TPS {sum(valid) / len(valid):.1f}，最低 {worst[1]:.1f}（{when}），'
                    f'卡顿样本 {100 * lag / len(valid):.0f}%，在线峰值 {int(peak_players)} 人；每分钟采样 {len(samples)} 个')
    else:
        subtitle = '这段时间没有有效的 TPS 采样'
    draw.text((LEFT, 54), subtitle, fill=(90, 90, 90), font=small)
    # TPS panel: grid, the 18 (smooth) and 10 (bad) lines.
    for value in (0, 5, 10, 15, 20):
        y = y_tps(value)
        draw.line([(LEFT, y), (LEFT + width, y)], fill=(232, 232, 232), width=1)
        draw.text((LEFT - 34, y - 9), f'{value:>2}', fill=(110, 110, 110), font=tiny)
    for value, color in ((18, (60, 160, 90)), (10, (210, 80, 70))):
        y = y_tps(value)
        for start in range(LEFT, LEFT + width, 14):
            draw.line([(start, y), (min(start + 7, LEFT + width), y)], fill=color, width=1)
    draw.text((8, tps_top - 4), 'TPS', fill=(40, 90, 170), font=small)
    ordered = sorted(columns.items())
    for column, entry in ordered:
        if entry['tps']:
            draw.line([(column, y_tps(min(entry['tps']))), (column, y_tps(sum(entry['tps']) / len(entry['tps'])))],
                      fill=(190, 212, 240), width=1)
    last = None
    for column, entry in ordered:
        if not entry['tps']:
            continue
        point = (column, y_tps(sum(entry['tps']) / len(entry['tps'])))
        if last and entry['stamp'] - last[1] <= max(GAP_SECONDS, span / width * 3):
            draw.line([last[0], point], fill=(40, 90, 170), width=2)
        last = (point, entry['stamp'])
    # Players panel.
    for value in range(0, top_players + 1, max(1, top_players // 4)):
        y = y_players(value)
        draw.line([(LEFT, y), (LEFT + width, y)], fill=(236, 236, 236), width=1)
        draw.text((LEFT - 34, y - 9), f'{value:>2}', fill=(110, 110, 110), font=tiny)
    draw.text((8, pl_top - 4), '在线', fill=(205, 120, 30), font=small)
    last = None
    for column, entry in ordered:
        if not entry['players']:
            continue
        point = (column, y_players(max(entry['players'])))
        if last and entry['stamp'] - last[1] <= max(GAP_SECONDS, span / width * 3):
            draw.line([last[0], (point[0], last[0][1]), point], fill=(225, 135, 40), width=2)
        last = (point, entry['stamp'])
    # Time axis (Beijing time).
    step = _tick_step(span)
    first = math.ceil((since + 8 * 3600) / step) * step - 8 * 3600
    tick = first
    while tick <= now:
        x = x_of(tick)
        moment = datetime.fromtimestamp(tick, TZ)
        label = moment.strftime('%m-%d') if step >= 86400 or (moment.hour == 0 and moment.minute == 0) else moment.strftime('%H:%M')
        for top, bottom in ((tps_top, tps_bottom), (pl_top, pl_bottom)):
            draw.line([(x, top), (x, bottom)], fill=(242, 242, 242), width=1)
        draw.text((x - 20, pl_bottom + 8), label, fill=(110, 110, 110), font=tiny)
        tick += step
    for top, bottom in ((tps_top, tps_bottom), (pl_top, pl_bottom)):
        draw.rectangle([LEFT, top, LEFT + width, bottom], outline=(200, 200, 200), width=1)
    draw.text((LEFT, HEIGHT - 28), '蓝线：平均 TPS；浅蓝：同一时段的最低值；绿虚线 18：流畅线；红虚线 10：很卡；'
              '橙线：在线人数。北京时间。', fill=(140, 140, 140), font=tiny)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, 'PNG', optimize=True)
    return path, {'samples': len(samples), 'valid': len(valid), 'since': since}
