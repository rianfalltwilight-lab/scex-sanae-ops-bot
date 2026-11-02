"""Read in-game public chat from the configured server's own logs.

One SSH call reads matching latest.log and dated .log.gz files under logs/.
Private messages and commands do not match the public-chat format.
"""
import re
from datetime import datetime, timedelta, timezone

import qq_files

# Server host and chat times are UTC+8.
TZ = timezone(timedelta(hours=8))
MAX_DAYS = 14
MAX_LIMIT = 60

CHAT_SCRIPT = r"""
import base64, gzip, json, os, re
cfg = json.loads(base64.b64decode('__CONFIG__'))
folder = os.path.join(cfg['root'], 'logs')
MONTHS = {m: i + 1 for i, m in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun',
                                          'jul', 'aug', 'sep', 'oct', 'nov', 'dec'))}
CHAT = re.compile(r'^\[(\d\d)(\d{1,2}月|[A-Za-z]{3})(\d{4}) (\d\d:\d\d:\d\d)[^\]]*\] '
                  r'\[Server thread/INFO\] \[net\.minecraft\.server\.MinecraftServer/\]: '
                  r'(?:\[Not Secure\] )?<([^>\r\n]{1,64})> (.*)$')
NAMED = re.compile(r'^(\d{4}-\d\d-\d\d)-\d+\.log\.gz$')
names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
archived = sorted(((NAMED.match(n).group(1), n) for n in names if NAMED.match(n)), reverse=True)
first = archived[-1][0] if archived else ''
lo, hi = cfg['from'], cfg['to']
# An archive is named by the day it was rolled, so its lines can start a day or two earlier.
files = [n for day, n in archived if cfg['name_from'] <= day <= cfg['name_to']]
if 'latest.log' in names:
    files.insert(0, 'latest.log')
player = cfg.get('player', '').casefold()
keyword = cfg.get('keyword', '').casefold()
rows, total, scanned = [], 0, []
for name in files:
    path = os.path.join(folder, name)
    opener = gzip.open if name.endswith('.gz') else open
    try:
        with opener(path, 'rt', encoding='utf-8', errors='replace') as stream:
            scanned.append(name)
            for line in stream:
                if '> ' not in line or 'MinecraftServer/]' not in line:
                    continue
                m = CHAT.match(line.rstrip('\r\n'))
                if not m:
                    continue
                day, month, year, clock, who, text = m.groups()
                month = int(month[:-1]) if month.endswith('月') else MONTHS.get(month.lower(), 0)
                date = '%s-%02d-%s' % (year, month, day)
                if not lo <= date <= hi or who.casefold() == 'server':
                    continue
                if player and who.casefold() != player:
                    continue
                if keyword and keyword not in text.casefold():
                    continue
                total += 1
                rows.append([date, clock, who, text[:300]])
    except OSError:
        continue
rows.sort()
print(json.dumps({'rows': rows[-cfg['limit']:] if cfg['tail'] else rows[:cfg['limit']], 'total': total,
                  'first_log': first, 'scanned': scanned}, ensure_ascii=False))
"""

# Plain coordinate triples and labelled X/Z values as players type them in chat.
_CHAT_COORDS = re.compile(
    r'(?<![\d.])-?\d{1,8}(?:\.\d+)?(?:\s*[,，/]\s*|\s+)-?\d{1,4}(?:\.\d+)?(?:\s*[,，/]\s*|\s+)-?\d{1,8}(?:\.\d+)?(?![\d.])'
    r'|(?<![A-Za-z])[xXzZ]\s*[=:：]?\s*-?\d{2,8}(?:\.\d+)?(?:[\s,，]*[yYzZ]\s*[=:：]?\s*-?\d{1,8}(?:\.\d+)?){0,2}')


def resolve_date(value, now=None):
    """'YYYY-MM-DD' for YYYY-MM-DD, MM-DD, 今天, 昨天, 前天; '' when empty; ValueError otherwise."""
    text = str(value or '').strip()
    if not text:
        return ''
    today = (now or datetime.now(TZ)).astimezone(TZ).date()
    words = {'今天': 0, '今日': 0, '昨天': 1, '昨日': 1, '前天': 2}
    if text in words:
        return (today - timedelta(days=words[text])).isoformat()
    m = re.fullmatch(r'(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?号?', text)
    if not m:
        raise ValueError('date 写 YYYY-MM-DD、MM-DD、今天、昨天或前天')
    year = int(m.group(1) or today.year)
    day = datetime(year, int(m.group(2)), int(m.group(3))).date()
    if not m.group(1) and day > today:
        day = day.replace(year=year - 1)
    return day.isoformat()


def query_config(args, now=None):
    """The CHAT_SCRIPT config for the tool arguments."""
    args = args or {}
    today = (now or datetime.now(TZ)).astimezone(TZ).date()
    date = resolve_date(args.get('date'), now)
    try:
        days = max(1, min(MAX_DAYS, int(args.get('days') or 2)))
    except (TypeError, ValueError):
        days = 2
    try:
        limit = max(1, min(MAX_LIMIT, int(args.get('limit') or 40)))
    except (TypeError, ValueError):
        limit = 40
    if date:
        start = end = date
    else:
        start, end = (today - timedelta(days=days - 1)).isoformat(), today.isoformat()
    name_to = (datetime.fromisoformat(end) + timedelta(days=2)).date().isoformat()
    name_from = (datetime.fromisoformat(start) - timedelta(days=1)).date().isoformat()
    player = re.sub(r'[^A-Za-z0-9_]', '', str(args.get('player') or ''))[:16]
    keyword = re.sub(r'\s+', ' ', str(args.get('keyword') or '')).strip()[:40]
    return {'from': start, 'to': end, 'name_to': name_to, 'name_from': name_from,
            'player': player, 'keyword': keyword, 'limit': limit, 'tail': not date}


def chat_lines(server, config, *, runner=None):
    """One SSH call on the server host; reads logs/latest.log and logs/*.log.gz only."""
    import remote_server_reader
    return remote_server_reader._run(server, CHAT_SCRIPT, config, runner=runner, timeout=60)


def format_chat(prefix, data, config, hide_coordinates=True):
    rows = data.get('rows') or []
    total = int(data.get('total') or 0)
    span = config['from'] if config['from'] == config['to'] else f"{config['from']} 至 {config['to']}"
    filters = '、'.join(x for x in (config['player'] and f"玩家 {config['player']}",
                                     config['keyword'] and f"含“{config['keyword']}”") if x)
    head = f'{prefix} 游戏内公屏聊天（服务器日志；不含私聊和命令）：{span}' + (f'，{filters}' if filters else '')
    first = data.get('first_log') or ''
    note = f'\n服务器日志最早到 {first}。' if first else ''
    if first and config['to'] < first:
        return head + f'\n这段时间早于服务器现存的日志，查不到。{note}'
    if not rows:
        return head + f'\n没有找到聊天记录。{note}'
    shown = f'共 {total} 条' + (f'，列出{"最后" if config["tail"] else "最早"} {len(rows)} 条' if total > len(rows) else '')
    lines = []
    for date, clock, who, text in rows:
        if hide_coordinates:
            text = qq_files.COORDINATES.sub('[坐标]', _CHAT_COORDS.sub('[坐标]', text))
        lines.append(f'{date[5:]} {clock} <{who}> {text}')
    tail = '\n（坐标在管理群外已隐去。）' if hide_coordinates and any('[坐标]' in line for line in lines) else ''
    return head + f'，{shown}：\n' + '\n'.join(lines) + note + tail
