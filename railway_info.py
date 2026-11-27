"""Create railway and landmark lookup from a configured public network.

remote_server_reader.railway_network reads saved rail graphs and train metadata.
resources/railway-<server id>.json optionally supplies line names, station order,
transfers, landmarks and operating rules. No production resource is included.

This formatter was designed for a double-track network: inferred route length
halves the sum of rail edges, and station order may be inferred geometrically.
Enable only for railway coordinates intended to be public. Train positions are
not read; the saved data and cache do not provide live arrival information.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import remote_server_reader

TZ = timezone(timedelta(hours=8))
CACHE_SECONDS = 600
RESOURCES = Path(__file__).with_name('resources')
NEAR_TRACK = 2000          # farther than this, the point has no railway "nearby"
LANDMARK_RADIUS = 3000     # landmarks listed around a point or a station
_CN_NUMBERS = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
_CACHE = {}
_LOCK = threading.Lock()


def network(server):
    """The parsed rail graphs of a remote server, cached for CACHE_SECONDS (one SSH call per burst)."""
    key = ('rail', server['id'])
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = remote_server_reader.railway_network(server)
    with _LOCK:
        _CACHE[key] = (time.time(), data)
    return data


def static_info(server_id, base=None):
    """resources/railway-<id>.json, re-read when the file changes; {} when there is none."""
    path = Path(base or RESOURCES) / f'railway-{server_id}.json'
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    key = ('static', str(path))
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    with _LOCK:
        _CACHE[key] = (stamp, data)
    return data


def _stamp(value):
    return datetime.fromtimestamp(float(value), TZ).strftime('%m-%d %H:%M')


def _core(name):
    """A station name without spaces and its 站/终点站 suffix: 示例终点站 and 示例站 both give 示例."""
    value = re.sub(r'[\s·・]', '', str(name or '')).casefold()
    return re.sub(r'(?:终点站|总站|站)$', '', value) or value


def _plain(text):
    return re.sub(r'[\s·・]', '', str(text or '')).casefold()


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _span(meters):
    meters = float(meters)
    return f'约 {meters / 1000:.1f} km' if meters >= 1000 else f'约 {int(round(meters))} 格'


def _direction(origin, target):
    """Where target lies seen from origin; +x is east and +z is south in Minecraft."""
    dx, dz = target[0] - origin[0], target[1] - origin[1]
    if math.hypot(dx, dz) < 1:
        return '就在这里'
    angle = math.degrees(math.atan2(dx, -dz)) % 360
    return '在' + ('北', '东北', '东', '东南', '南', '西南', '西', '西北')[int((angle + 22.5) // 45) % 8] + '边'


def parse_point(text):
    """(x, z) from "x z", "x y z" or "1000，x，-2000" (a letter standing in for y); None otherwise."""
    numbers = [float(v) for v in re.findall(r'-?\d+(?:\.\d+)?', str(text or ''))]
    if len(numbers) == 2:
        return numbers[0], numbers[1]
    if len(numbers) == 3:
        return numbers[0], numbers[2]
    return None


def build(data, static):
    """Lines with their stations' public positions: each live rail graph matched to an announced line
    by station names; graphs that match nothing are kept as unnamed lines."""
    data, static = data or {}, static or {}
    announced = [dict(row) for row in static.get('lines') or []]
    lines, used = [], set()
    for graph in data.get('graphs') or []:
        platforms = {}
        for row in graph.get('stations') or []:
            pos = row.get('pos') or []
            if len(pos) == 3 and row.get('name'):
                platforms.setdefault(row['name'], []).append(pos)
        best, overlap = None, 0
        for index, line in enumerate(announced):
            count = len(set(line.get('stations') or []) & set(platforms))
            if count > overlap and index not in used:
                best, overlap = index, count
        info = announced[best] if best is not None else {}
        registered = best is not None
        if registered:
            used.add(best)
        centre = {name: (sum(p[0] for p in rows) / len(rows), sum(p[2] for p in rows) / len(rows))
                  for name, rows in platforms.items()}
        order = [name for name in info.get('stations') or [] if name in platforms]
        for name in [n for n in platforms if n not in order]:
            # Insert unannounced stations where they add the least geometric distance;
            # this is an ordering heuristic, not a full route-topology reconstruction.
            if len(order) < 2:
                order.append(name)
                continue
            spot = centre[name]
            cost = lambda i: (_distance(centre[order[i - 1]], spot) + _distance(spot, centre[order[i]])
                              - _distance(centre[order[i - 1]], centre[order[i]]))
            ends = {0: _distance(spot, centre[order[0]]), len(order): _distance(centre[order[-1]], spot)}
            best = min([(cost(i), i) for i in range(1, len(order))] + [(v, k) for k, v in ends.items()])
            order.insert(best[1], name)
        stations = []
        for name in order:
            rows = platforms[name]
            stations.append({'name': name, 'x': round(centre[name][0]), 'z': round(centre[name][1]),
                             'y': max(p[1] for p in rows) + 1, 'platforms': len(rows),
                             'announced': name in (info.get('stations') or [])})
        missing = [name for name in info.get('stations') or [] if name not in platforms]
        lines.append({**info, 'stations': stations, 'missing': missing, 'live': True, 'registered': registered,
                      'track_m': graph.get('track_m') or 0, 'signals': graph.get('signals') or 0,
                      'points': graph.get('points') or [], 'dim': graph.get('dim') or ''})
    for index, line in enumerate(announced):
        if index not in used:
            lines.append({**line, 'stations': [{'name': name, 'announced': True} for name in line.get('stations') or []],
                          'missing': [], 'live': False, 'registered': True, 'points': []})
    lines.sort(key=lambda row: (row.get('number') is None, row.get('number') or 0))
    return lines


def _label(line):
    if line.get('name'):
        return line['name'] + (f' · {line["title"]}' if line.get('title') else '')
    names = [row['name'] for row in line.get('stations') or []][:3]
    return '未登记的线路（' + '、'.join(names) + (' 等' if len(line.get('stations') or []) > 3 else '') + '）'


def _length_km(line):
    if line.get('length_km'):
        return float(line['length_km'])
    # Every line is double track: half the summed edge length is the route length.
    return (line.get('track_m') or 0) / 2000


def _line_number(query):
    match = re.search(r'(\d+)\s*号?线?', query)
    if match:
        return int(match.group(1))
    match = re.search(r'([一二三四五六七八九十])\s*号', query)
    return _CN_NUMBERS.get(match.group(1)) if match else None


def find_lines(lines, query):
    wanted = _plain(query)
    number = _line_number(wanted)
    if number is not None:
        return [line for line in lines if line.get('number') == number]
    hits = [line for line in lines if wanted and any(
        wanted in _plain(line.get(key)) or (_plain(line.get(key)) and _plain(line.get(key)) in wanted)
        for key in ('name', 'title'))]
    return hits or [line for line in lines if wanted and wanted in _plain(line.get('area'))]


def _stations(lines):
    for line in lines:
        for station in line.get('stations') or []:
            yield line, station


def find_places(lines, static, query):
    """[('station', line, station) | ('landmark', landmark)] for a station or landmark name."""
    core = _core(query)
    if not core:
        return []
    exact = [('station', line, st) for line, st in _stations(lines) if _core(st['name']) == core]
    partial = [('station', line, st) for line, st in _stations(lines)
               if (core in _core(st['name']) or _core(st['name']) in core) and ('station', line, st) not in exact]
    marks = []
    for mark in static.get('landmarks') or []:
        names = [mark.get('name')] + list(mark.get('aliases') or [])
        if any(_plain(n) and (_plain(n) in _plain(query) or _plain(query) in _plain(n)) for n in names):
            marks.append(('landmark', mark))
    return (exact or partial)[:3] + marks[:2]


def nearest_track(lines, point):
    best = None
    for line in lines:
        for x, z in line.get('points') or []:
            gap = _distance(point, (x, z))
            if best is None or gap < best[0]:
                best = (gap, line, (x, z))
    return best


def nearest_stations(lines, point, count=2):
    rows = [(_distance(point, (st['x'], st['z'])), line, st) for line, st in _stations(lines) if 'x' in st]
    return sorted(rows, key=lambda row: row[0])[:count]


def _where(station):
    return f'({station["x"]}, {station["z"]})' if 'x' in station else '（存档里没找到坐标）'


def _note(static):
    return '轨道和车站来自存档，线路名、换乘和巨构来自管理组公告。'


def _saved(data):
    return f'（存档于 {_stamp(data["saved_at"])}）' if (data or {}).get('saved_at') else ''


def _trains_line(data, lines):
    trains = (data or {}).get('trains')
    if trains is None:
        return ''
    if not trains:
        return '存档里现在没有列车；铁路不提供公共班次，列车要自己用机械动力组装。'
    parts = []
    for train in trains[:8]:
        stops = set(train.get('stops') or [])
        line = max(lines, key=lambda row: len(stops & {s['name'] for s in row.get('stations') or []}), default=None)
        on = (line and stops & {s['name'] for s in line.get('stations') or []}) and line.get('name')
        parts.append((train.get('name') or '未命名列车') + (f'（{on}）' if on else '')
                     + ('，已脱轨' if train.get('derailed') else ''))
    return f'存档里有 {len(trains)} 列列车：' + '、'.join(parts) + ('等' if len(trains) > 8 else '') + '。'


def _overview(prefix, data, static, lines, extra=()):
    stations = {st['name'] for _, st in _stations(lines)}
    total = sum(_length_km(line) for line in lines)
    network_name = str(static.get('name') or '铁路网')
    head = f'{prefix} {network_name}：{len(lines)} 条线，总长约 {total:.1f} km，{len(stations)} 座车站'
    head += f'，{static.get("builder")}修建。' if static.get('builder') else '。'
    out = [head]
    if extra:
        out.append(f'（存档里另外还有 {len(extra)} 段没登记的轨道，共约 {sum(_length_km(l) for l in extra):.1f} km，'
                   '不算已公布的公共线路，也不列位置。）')
    for line in lines:
        names = [st['name'] for st in line.get('stations') or []]
        meta = '，'.join(v for v in (line.get('area') or '', f'{_length_km(line):.1f} km', f'{len(names)} 站') if v)
        out.append(f'- {_label(line)}（{meta}）：' + ' — '.join(names))
    if static.get('transfers'):
        out.append('换乘：' + ''.join(static['transfers']))
    if static.get('rules'):
        out.append('乘车：' + ''.join(static['rules'][:2]))
    trains = _trains_line(data, lines)
    if trains:
        out.append(trains)
    if static.get('landmarks'):
        out.append('巨构：' + '、'.join(m['name'] for m in static['landmarks']) + '（可以按名字查最近的车站）。')
    if static.get('map'):
        out.append(static['map'])
    out.append('各站坐标按线路或站名查；某个坐标附近有没有铁路用坐标查。' + _note(static) + _saved(data))
    return '\n'.join(out)


def _landmarks_near(static, point, radius=LANDMARK_RADIUS):
    rows = []
    for mark in static.get('landmarks') or []:
        pos = mark.get('pos') or []
        if len(pos) == 2:
            gap = _distance(point, pos)
            if gap <= radius:
                rows.append((gap, mark))
    return sorted(rows, key=lambda row: row[0])


def _line_report(prefix, line, static):
    stations = line.get('stations') or []
    meta = [v for v in (line.get('area') or '', f'{_length_km(line):.1f} km', f'{len(stations)} 站',
                        f'站台高度 y={line["platform_y"]}' if line.get('platform_y') else '') if v]
    out = [f'{prefix} {_label(line)}（' + '，'.join(meta) + '）：']
    for index, station in enumerate(stations, 1):
        extra = '' if station.get('announced', True) else '（公告里还没有这个站）'
        out.append(f'{index}. {station["name"]} {_where(station)}{extra}')
    if line.get('missing'):
        out.append('公告里有、存档里没找到的车站：' + '、'.join(line['missing']))
    for note in line.get('notes') or []:
        out.append('- ' + note)
    if line.get('live'):
        out.append(f'- 存档里：轨道约 {line.get("track_m", 0) / 2000:.1f} km（双线，按单线算），信号 {line.get("signals", 0)} 个')
    marks = []
    for mark in static.get('landmarks') or []:
        pos = mark.get('pos') or []
        near = [(_distance(pos, (st['x'], st['z'])), st) for st in stations if 'x' in st and len(pos) == 2]
        if near:
            gap, station = min(near, key=lambda row: row[0])
            if gap <= LANDMARK_RADIUS:
                marks.append(f'{mark["name"]}（离{station["name"]}直线{_span(gap)}）')
    if marks:
        out.append('- 沿线巨构：' + '、'.join(marks))
    out.append('坐标是站台中心 (x, z)；每站两侧各一个同名站台，时刻表写站名就行。')
    return '\n'.join(out)


def _station_report(prefix, line, station, static):
    stations = line.get('stations') or []
    index = next((i for i, row in enumerate(stations) if row['name'] == station['name']), 0)
    role = '终点站' if index in (0, len(stations) - 1) and len(stations) > 1 else f'第 {index + 1} 站'
    out = [f'{prefix} {station["name"]}：{_label(line)}，{role}（共 {len(stations)} 站）']
    if 'x' in station:
        out.append(f'- 坐标：站台中心 ({station["x"]}, {station["z"]})，站台高度 y={station["y"]}'
                   + ('；两侧各一个同名站台' if station.get('platforms', 0) >= 2 else ''))
    else:
        out.append('- 存档里没找到这个站的坐标（可能还没建成）。')
    neighbours = []
    for offset in (-1, 1):
        if 0 <= index + offset < len(stations):
            other = stations[index + offset]
            gap = f'，直线{_span(_distance((station["x"], station["z"]), (other["x"], other["z"])))}' \
                if 'x' in station and 'x' in other else ''
            neighbours.append(f'{other["name"]}{gap}')
    if neighbours:
        out.append('- 相邻：' + '；'.join(neighbours))
    note = (static.get('station_notes') or {}).get(station['name'])
    if note:
        out.append('- ' + note)
    if 'x' in station:
        marks = _landmarks_near(static, (station['x'], station['z']))
        if marks:
            out.append('- 附近巨构：' + '、'.join(f'{m["name"]}（直线{_span(gap)}）' for gap, m in marks))
    return '\n'.join(out)


def _landmark_report(prefix, mark, lines):
    pos = mark.get('pos') or []
    out = [f'{prefix} {mark["name"]}' + (f'（{mark["built"]} 建成）' if mark.get('built') else '')
           + (f'：({pos[0]}, {pos[1]})' if len(pos) == 2 else '')]
    if mark.get('note'):
        out.append('- ' + mark['note'])
    if mark.get('ride'):
        out.append('- 乘车（公告）：' + mark['ride'])
    if len(pos) == 2:
        track = nearest_track(lines, pos)
        rows = nearest_stations(lines, pos, 1)
        if track and rows:
            gap, line, station = rows[0]
            out.append(f'- 按存档量：离{line.get("name") or "铁路"}轨道直线{_span(track[0])}；最近的车站是{station["name"]}'
                       f'（{line.get("name") or ""}）{_where(station)}，直线{_span(gap)}，{_direction(pos, (station["x"], station["z"]))}')
    return '\n'.join(out)


def _near_report(prefix, point, lines, static):
    x, z = int(round(point[0])), int(round(point[1]))
    out = [f'{prefix} ({x}, {z}) 附近的铁路：']
    track = nearest_track(lines, point)
    if not track:
        return f'{prefix} 存档里的铁路数据暂时读不到，量不了 ({x}, {z}) 离铁路多远。'
    gap, line, spot = track
    if gap <= NEAR_TRACK:
        out.append(f'- 最近的轨道：{line.get("name") or _label(line)}，直线{_span(gap)}，{_direction(point, spot)}')
    else:
        out.append(f'- {NEAR_TRACK // 1000} km 内没有铁路；最近的是{line.get("name") or _label(line)}，'
                   f'直线{_span(gap)}，{_direction(point, spot)}')
    rows = nearest_stations(lines, point, 2)
    if rows:
        out.append('- 最近的车站：' + '；'.join(
            f'{st["name"]}（{ln.get("name") or "未登记线路"}）{_where(st)}，直线{_span(g)}，{_direction(point, (st["x"], st["z"]))}'
            for g, ln, st in rows))
    marks = _landmarks_near(static, point)
    if marks:
        out.append(f'- {LANDMARK_RADIUS // 1000} km 内的巨构：' + '、'.join(
            f'{m["name"]}（直线{_span(g)}，{_direction(point, m["pos"])}）' for g, m in marks))
    out.append('距离是直线距离，不是沿轨道走的路程。' + _note(static))
    return '\n'.join(out)


def report(prefix, data, static, line='', place='', near=''):
    """The railway_info answer. data is railway_network() output (or {} when the host is unreachable)."""
    data, static = data or {}, static or {}
    every = build(data, static)
    # Unregistered graphs may reveal private builds; only expose their aggregate count and length.
    lines = [row for row in every if row.get('registered', True)]
    extra = [row for row in every if not row.get('registered', True)]
    if not lines:
        return f'{prefix} 这台服务器没有铁路资料（存档里没有公布过的铁路线，也没有铁路公告）。'
    live = any(row.get('live') for row in every)
    warning = '' if live else ('（存档里的铁路数据暂时读不到，下面只有公告里的线路和站名，没有坐标。）\n')
    if str(near or '').strip():
        point = parse_point(near)
        if point is None:
            return f'{prefix} 坐标要写成“x z”或“x y z”，比如 1000 -2000。'
        return _near_report(prefix, point, lines, static)
    if str(place or '').strip():
        hits = find_places(lines, static, place)
        if not hits:
            names = '、'.join(st['name'] for _, st in _stations(lines))
            return f'{prefix} 铁路网里没有叫「{place}」的车站或巨构。现有车站：{names}。'
        parts = [_station_report(prefix, hit[1], hit[2], static) if hit[0] == 'station'
                 else _landmark_report(prefix, hit[1], lines) for hit in hits]
        return warning + '\n\n'.join(parts) + '\n' + _note(static) + _saved(data)
    if str(line or '').strip():
        everything = _plain(line) in ('全部', '所有', 'all', '全部线路', '所有线路', '每条线', '各线')
        hits = lines if everything else find_lines(lines, line)
        if not hits:
            return f'{prefix} 没有「{line}」这条线。现有：' + '、'.join(_label(row) for row in lines) + '。'
        return warning + '\n\n'.join(_line_report(prefix, row, static) for row in hits[:len(lines) if everything else 3]) + '\n' + _note(static) + _saved(data)
    return warning + _overview(prefix, data, static, lines, extra)
