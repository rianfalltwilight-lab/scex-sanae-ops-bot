"""Read posted crash reports, logs and updater diagnostics with bounded extraction.

Files arrive through LLBot get_file. Text, ZIP and GZip inputs are condensed into
error, stack, runtime and mod-version evidence. Only a bounded excerpt reaches
the model; supported username, token and address patterns are redacted first.
"""
import gzip
import io
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

MAX_FILE = 20 * 1024 * 1024
MAX_TEXT = 24 * 1024 * 1024
MAX_ENTRIES = 12
DOC_CHARS = 3600
TOTAL_CHARS = 9000

READABLE = re.compile(r'\.(?:txt|log|gz|zip|json)$', re.I)
# Recognizable crash/diagnostic exports can be read without a separate text request.
# PCL exports 错误报告-*.zip; HMCL exports minecraft-exported-crash-info-*.zip / minecraft-exported-logs-*.zip.
OBVIOUS = re.compile(r'(?i)^(?:crash-.*\.txt|hs_err_pid\d+\.log|.*(?:诊断|diagnos).*\.zip|.*crash.*\.(?:txt|log|zip)|'
                     r'错误报告.*\.zip|.*(?:崩溃|报错).*\.(?:txt|log|zip)|minecraft-exported-(?:crash-info|logs).*\.zip)$')

LLBOT_DATA = Path(os.environ.get('SANAE_LLBOT_DATA') or Path(__file__).parent / 'llbot-data')
_ROOTS = [LLBOT_DATA, Path(tempfile.gettempdir()), Path.home() / 'Documents' / 'Tencent Files',
          Path.home() / 'AppData' / 'Roaming' / 'Tencent', Path.home() / 'AppData' / 'Local' / 'Tencent']
_ROOTS += [Path(x) for x in os.environ.get('SANAE_MEDIA_CACHE_ROOTS', '').split(os.pathsep) if x]

KIND_LABELS = {'crash': 'Minecraft 崩溃报告', 'jvm': 'Java 虚拟机致命错误日志', 'updater': '更新器诊断',
               'log': '游戏/启动器日志'}
_VANILLA = {'minecraft', 'neoforge', 'brigadier', 'fml_loader', 'fmlcore', 'datafixerupper', 'authlib', 'netty',
            'forge', 'javafmllanguage', 'mclanguage', 'lowcodelanguage'}


# ===== reading =====

def file_segments(message):
    """[{file_id, name, size}] for the file segments of one OneBot message (array format)."""
    rows = []
    for segment in message if isinstance(message, list) else []:
        if not isinstance(segment, dict) or segment.get('type') != 'file':
            continue
        data = segment.get('data') or {}
        name = str(data.get('file') or data.get('file_name') or data.get('name') or '').strip()
        file_id = str(data.get('file_id') or data.get('id') or '').strip()
        try:
            size = int(data.get('file_size') or data.get('size') or 0)
        except (TypeError, ValueError):
            size = 0
        if name and file_id:
            rows.append({'file_id': file_id, 'name': name[:120], 'size': size})
    return rows


def readable(name):
    return bool(READABLE.search(str(name or '')))


def _read_local(value, limit):
    """Bytes of a file LLBot reported; only inside its own and QQ's cache folders.

    LLBot saves downloads without an extension as "<uuid>." (trailing dot), which only opens through
    the \\\\?\\ prefix on Windows.
    """
    raw = str(value or '')
    parts = re.split(r'[\\/]+', raw)
    if not raw or '..' in parts or raw.startswith('\\\\'):
        raise ValueError('文件路径无效')
    check = Path(raw.rstrip('. ')).resolve()
    if not any(check.is_relative_to(root.resolve()) for root in _ROOTS if str(root)):
        raise ValueError('文件不在允许的缓存目录')
    target = ('\\\\?\\' + raw) if os.name == 'nt' and re.match(r'^[A-Za-z]:\\', raw) else raw
    with open(target, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('文件太大')
    return data


def fetch(call, row):
    """Download one posted file through LLBot; `call(action, params)` is the OneBot call."""
    if row.get('size') and int(row['size']) > MAX_FILE:
        raise ValueError(f'文件太大（{int(row["size"]) // 1024 // 1024} MB，最多 {MAX_FILE // 1024 // 1024} MB）')
    data = call('get_file', {'file_id': row['file_id']}) or {}
    data = data.get('data', data) if isinstance(data, dict) else {}
    path = data.get('file') or ''
    if not path:
        raise ValueError('没有拿到文件')
    return _read_local(path, MAX_FILE)


def _decode(data):
    for encoding in ('utf-8', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode('utf-8', 'replace')


def documents(name, data):
    """[(name, text)] from one file: a zip's text entries, a gz, or the file itself."""
    name = str(name or 'file')
    if data[:2] == b'PK':
        docs, total = [], 0
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [info for info in archive.infolist()
                       if not info.is_dir() and re.search(r'\.(?:txt|log|json|gz)$', info.filename, re.I)]
            # Crash reports and the newest logs first.
            entries.sort(key=lambda info: (0 if re.search(r'crash|hs_err|summary', info.filename, re.I) else
                                           1 if re.search(r'latest', info.filename, re.I) else
                                           2 if re.search(r'debug', info.filename, re.I) else 3,
                                           info.filename))
            for info in entries[:MAX_ENTRIES]:
                if total + info.file_size > MAX_TEXT:
                    continue
                with archive.open(info) as stream:
                    raw = stream.read(MAX_TEXT - total + 1)
                total += len(raw)
                if info.filename.lower().endswith('.gz'):
                    raw = _gunzip(raw)
                docs.append((info.filename, _decode(raw)))
        return docs
    if data[:2] == b'\x1f\x8b':
        return [(re.sub(r'\.gz$', '', name, flags=re.I), _decode(_gunzip(data)))]
    return [(name, _decode(data))]


def _gunzip(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        out = stream.read(MAX_TEXT + 1)
    if len(out) > MAX_TEXT:
        raise ValueError('解压后太大')
    return out


# ===== condensing =====

_REDACT = [
    (re.compile(r'(?i)([A-Z]:[\\/]+Users[\\/]+)[^\\/\s:*?"<>|]+'), r'\1<用户>'),
    (re.compile(r'(/(?:Users|home)/)[^/\s]+'), r'\1<用户>'),
    # "--accessToken X" and ModLauncher's "[--username, Alice, --accessToken, ❄❄❄❄]".
    (re.compile(r'(?i)(--(?:accessToken|uuid|xuid|clientId|session|token|username)(?:\s+|,\s*))[^\s,\]]+'), r'\1<已隐去>'),
    (re.compile(r'(?i)("?(?:accessToken|access_token|refresh_token|token|session(?:Id)?|password)"?\s*[:=]\s*"?)[^"\s,]+'),
     r'\1<已隐去>'),
    (re.compile(r'(?i)(Session ID is )\S+'), r'\1<已隐去>'),
    # Only addresses that look like one: "21.1.4.0" and "0.2.2.107" are versions.
    (re.compile(r'(https?://|(?:ip|address|connecting to|host|server)\W{0,3})(\d{1,3}(?:\.\d{1,3}){2})\.\d{1,3}', re.I),
     r'\1\2.*'),
    (re.compile(r'(?<![\d.])(\d{1,3}(?:\.\d{1,3}){2})\.\d{1,3}(?=:\d{2,5}\b)'), r'\1.*'),
    # "minecraft@1.21.1/net…" in stack frames is not an address.
    (re.compile(r'[\w.+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?![\w/@.])'), '<邮箱>'),
]


def redact(text):
    for pattern, replacement in _REDACT:
        text = pattern.sub(replacement, text)
    return text


def kind_of(name, text):
    head = text[:6000]
    if '---- Minecraft Crash Report ----' in head:
        return 'crash'
    if 'A fatal error has been detected by the Java Runtime Environment' in head:
        return 'jvm'
    if re.search(r'summary\.json$|portable-sync-logs', name, re.I) or '"errorCode"' in head[:3000]:
        return 'updater'
    return 'log'


def mod_frames(lines, limit=6):
    """'modid@version 类.方法' for stack frames outside Minecraft, NeoForge and Java."""
    found = []
    for line in lines:
        m = re.search(r'at (?:[A-Z][A-Z-]*/)?([a-z0-9_]+)@([^/\s]+)/([\w.$]+)\.([\w$<>]+)\(', line)
        if m and m.group(1) not in _VANILLA:
            item = f'{m.group(1)}@{m.group(2)} {m.group(3).rsplit(".", 1)[-1]}.{m.group(4)}'
            if item not in found:
                found.append(item)
        if len(found) >= limit:
            break
    return found


def mixin_configs(lines, limit=5):
    seen = []
    for line in lines:
        for name in re.findall(r'pl:mixin:A(?:PP|\w*):([\w.-]+?)\.mixins?\.json', line):
            if name not in seen:
                seen.append(name)
    return seen[:limit]


def parse_mod_list(text):
    """{modid: version} from a crash report's "Mod List:" section."""
    mods = {}
    start = text.find('Mod List:')
    if start < 0:
        return mods
    for line in text[start:].splitlines()[1:]:
        if '|' not in line:
            if mods:
                break
            continue
        cells = [cell.strip() for cell in line.split('|')]
        if len(cells) >= 4 and re.fullmatch(r'[a-z0-9_.-]{2,64}', cells[2]):
            mods[cells[2]] = cells[3]
    return mods


def _version_key(value):
    return re.sub(r'[^0-9a-z.]+', '', str(value or '').lower())


def compare_mods(client, server):
    """Mods in both lists whose versions differ (the crash report cuts versions at 20 characters).

    Mods the client lacks are not listed: the inventory cannot tell server-only mods apart.
    """
    if not client or not server:
        return []
    diff = [f'{mid} 客户端 {client[mid]} / 服务器 {server[mid]}' for mid in sorted(client)
            if mid in server and server[mid] and client[mid]
            and not _version_key(client[mid]).startswith(_version_key(server[mid])[:12])
            and not _version_key(server[mid]).startswith(_version_key(client[mid])[:12])]
    return diff[:8]


def server_mods(inventory_path):
    """{modid: version} from the server's mod inventory (state/ops/<server>/mod-inventory.json)."""
    try:
        data = json.loads(Path(inventory_path).read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return {}
    mods = {}
    for row in data.get('mods') or []:
        for mid in row.get('ids') or [row.get('id')]:
            if mid and re.fullmatch(r'[a-z0-9_.-]{2,64}', str(mid)):
                mods[str(mid)] = str(row.get('version') or '')
    return mods


def _first_stack(lines, start):
    stack = []
    for line in lines[start:start + 400]:
        if line.strip().startswith('at '):
            stack.append(line.strip())
        elif stack and not line.strip().startswith(('Caused by', '...')):
            break
    return stack


def _pick(lines, pattern, limit=1):
    found = []
    for line in lines:
        if re.search(pattern, line):
            found.append(line.strip()[:300])
            if len(found) >= limit:
                break
    return found


def _crash(text, server):
    lines = text.splitlines()
    out = _pick(lines, r'^Time:') + _pick(lines, r'^Description:')
    desc = next((i for i, line in enumerate(lines) if line.startswith('Description:')), 0)
    error = next((line.strip() for line in lines[desc + 1:desc + 8] if line.strip()), '')
    if error:
        out.append('错误：' + error[:400])
    stack = _first_stack(lines, desc)
    out += ['原因链：' + line[:300] for line in _pick(lines, r'^Caused by:', 4)]
    frames = mod_frames(stack)
    if frames:
        out.append('堆栈里的模组（从上到下）：' + '；'.join(frames))
    configs = mixin_configs(stack[:40])
    if configs:
        out.append('相关 mixin 配置：' + '、'.join(configs))
    if stack:
        out.append('堆栈开头：\n' + '\n'.join(re.sub(r' ~\[.*$', '', line)[:200] for line in stack[:8]))
    suspected = next((i for i, line in enumerate(lines) if re.match(r'\s*Suspected Mods?:', line)), None)
    if suspected is not None:
        block = [line.strip() for line in lines[suspected:suspected + 10] if line.strip()]
        out.append('崩溃报告认为可疑的模组：' + ' / '.join(block[1:6] or block[:1])[:400])
    for pattern in (r'^\s*Minecraft Version:', r'^\s*Operating System:', r'^\s*Java Version:', r'^\s*Memory:',
                    r'^\s*JVM Flags:', r'^\s*Graphics card #0 name:', r'^\s*(?:OpenGL|GL) (?:Version|info):',
                    r'^\s*Backend (?:library|API):', r'^\s*Launched Version:', r'^\s*Type:',
                    r'^\s*(?:NeoForge|Forge|FML):', r'^\s*ModLauncher:'):
        out += _pick(lines, pattern)
    client = parse_mod_list(text)
    if client:
        out.append(f'模组列表：{len(client)} 个')
        # Only a client's list says anything about the player's own install.
        if re.search(r'^\s*Type:\s*Client', text, re.M):
            diff = compare_mods(client, server)
            if diff:
                out.append('和服务器版本不同的模组：' + '；'.join(diff))
    return out


def _jvm(text):
    lines = text.splitlines()
    out = [line.strip() for line in lines[:40] if line.startswith('#') and line.strip('# ').strip()][:18]
    out += _pick(lines, r'^Command Line:') + _pick(lines, r'^Host:') + _pick(lines, r'^OS:')
    native = next((i for i, line in enumerate(lines) if line.startswith('Native frames:')), None)
    if native is not None:
        out.append('原生调用栈：\n' + '\n'.join(line.strip()[:160] for line in lines[native + 1:native + 9]
                                           if line.strip()))
    return out


_LOG_NOISE = re.compile(r'^\[[^\]]*\] \[[^\]]*\] \[[^\]]*\]:? ?')
_LOG_HIT = re.compile(r'/(?:ERROR|FATAL)\]|\b(?:Exception|Error)\b[:\s]|Caused by:|Missing or unsupported mandatory '
                      r'dependencies|requires .{1,60} or above|[Mm]ixin.{0,40}(?:fail|error|apply)|OutOfMemory|'
                      r'Crash report saved|Reported exception|Incompatible|Failed to|could not|无法|失败|错误|超时|E-[A-Z]+')
_LOG_HEAD = re.compile(r'Loading Minecraft|NeoForge(?: version)?|ModLauncher running|Java is|Launched Version|'
                       r'Minecraft Version|Operating System|JVM|内存|版本')


def _log(text):
    lines = text.splitlines()
    out = [line.strip()[:240] for line in lines[:200] if _LOG_HEAD.search(line)][:6]
    hits, seen = [], set()
    for index, line in enumerate(lines):
        if not _LOG_HIT.search(line):
            continue
        # Repeated errors with different IDs/numbers should not fill the entire excerpt.
        key = re.sub(r'[0-9a-f]{8,}(?:-[0-9a-f]{4,})*|\d+', '#', _LOG_NOISE.sub('', line.strip()), flags=re.I)[:160]
        if key in seen:
            continue
        seen.add(key)
        block = [line.strip()[:300]]
        for follow in lines[index + 1:index + 5]:
            # Stack frames, causes and the indented detail lines ("\tMod ID: 'geckolib', Requested by: …").
            if follow.strip() and (follow.startswith((' ', '\t')) or follow.strip().startswith('Caused by')):
                block.append('  ' + follow.strip()[:200])
            else:
                break
        hits.append('\n'.join(block))
    frames = mod_frames(lines)
    if frames:
        out.append('报错堆栈里的模组：' + '；'.join(frames))
    if hits:
        out.append(f'报错相关的行（共 {len(hits)} 处，列最后几处）：\n' + '\n'.join(hits[-14:]))
    elif not out:
        out.append('没有找到报错行。末尾：\n' + '\n'.join(line.strip()[:200] for line in lines[-12:]))
    return out


def condense(name, text, server=None):
    """(kind, excerpt) for one document."""
    text = redact(str(text or ''))
    kind = kind_of(name, text)
    if kind == 'crash':
        lines = _crash(text, server or {})
    elif kind == 'jvm':
        lines = _jvm(text)
    elif kind == 'updater':
        lines = [text.strip()[:2800]]
    else:
        lines = _log(text)
    body = '\n'.join(lines)
    if len(body) > DOC_CHARS:
        body = body[:DOC_CHARS] + '\n（后面省略）'
    return kind, body


def excerpt(file_name, data, server=None):
    """The evidence for the model: one block per readable document in the posted file."""
    blocks, total = [], 0
    for name, text in documents(file_name, data):
        kind, body = condense(name, text, server)
        if not body.strip():
            continue
        block = f'〔{name}｜{KIND_LABELS[kind]}〕\n{body}'
        if total + len(block) > TOTAL_CHARS:
            break
        blocks.append(block)
        total += len(block)
    return '\n\n'.join(blocks)
