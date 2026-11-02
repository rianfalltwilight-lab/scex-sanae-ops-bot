"""Build and upload requested files through OneBot upload_group_file.

mods/report are member requests; config/log/crash require administrator checks
in the dispatcher. Logs, crashes and detected coordinates are restricted to a
configured management group. Generated copies live in an outbox and expire
after two days. The LLBot host must be able to read the staged file path.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import remote_server_reader
import server_insight

TZ = timezone(timedelta(hours=8))
KINDS = {'mods': '模组清单', 'report': '报告', 'config': '配置文件', 'log': '服务器日志', 'crash': '崩溃报告'}
ADMIN_KINDS = frozenset({'config', 'log', 'crash'})
ADMIN_GROUP_ONLY = frozenset({'log', 'crash'})
MAX_BYTES = 8 * 2 ** 20
MAX_REPORT_CHARS = 200_000
LOG_LINES = (200, 3000, 20000)            # minimum, default, maximum
KEEP_SECONDS = 2 * 86400
# Block coordinates as the tools print them: "(x, y, z)", "x=1 y=2 z=3", NBT "[1.0d, 2.0d, 3.0d]".
COORDINATES = re.compile(
    r'\(\s*-?\d{1,8}\s*,\s*-?\d{1,8}\s*(?:,\s*-?\d{1,8}\s*)?\)'
    r'|\[\s*-?\d+(?:\.\d+)?d?\s*,\s*-?\d+(?:\.\d+)?d?\s*,\s*-?\d+(?:\.\d+)?d?\s*\]'
    r'|(?<![A-Za-z])[xX]\s*[=:：]\s*-?\d+(?:\.\d+)?[\s,，]*(?:[yY]\s*[=:：]\s*-?\d+(?:\.\d+)?[\s,，]*)?'
    r'[zZ]\s*[=:：]\s*-?\d+(?:\.\d+)?')


def safe_name(text, fallback='文件'):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(text or '')).strip(' ._')
    return name[:60] or fallback


def _stamp(now):
    return datetime.fromtimestamp(now, TZ).strftime('%Y%m%d-%H%M')


def mods_csv(inventory):
    rows = [mod for mod in (inventory or {}).get('mods') or [] if isinstance(mod, dict)]
    rows.sort(key=lambda mod: (str(mod.get('category') or ''), str(mod.get('name') or '').casefold()))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['分类', '名称', '版本', '模组 ID', '文件', '运行端'])
    for mod in rows:
        writer.writerow([mod.get('category') or '', mod.get('name') or '', mod.get('version') or '',
                         mod.get('id') if mod.get('metadata') != 'filename' else '', mod.get('file') or '',
                         {'server': '服务端', 'client': '客户端', 'both': '双端'}.get(str(mod.get('side') or ''), '')])
    # Excel opens a UTF-8 CSV with Chinese text correctly only with the BOM.
    return out.getvalue().encode('utf-8-sig'), len(rows)


def build(kind, args, server, ops_root, mirror, now=None, *, reader=None):
    """{'name', 'data', 'admin_only', 'what'}, or a refusal sentence."""
    now = time.time() if now is None else now
    reader = reader or remote_server_reader
    args = args or {}
    prefix = re.sub(r'[\[\]]', '', str((server or {}).get('prefix') or ''))
    if kind == 'mods':
        try:
            inventory = json.loads((Path(ops_root) / 'mod-inventory.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return '模组清单还没同步好，稍后再要。'
        data, count = mods_csv(inventory)
        return {'name': f'{prefix}服模组清单-{_stamp(now)}.csv', 'data': data, 'admin_only': False,
                'what': f'{count} 个模组'}
    if kind == 'report':
        content = str(args.get('content') or '').strip()
        if len(content) < 20:
            return '拒绝：content 里要放完整的报告正文（Markdown）。'
        content = content[:MAX_REPORT_CHARS]
        title = safe_name(args.get('title') or '报告')
        # HTML reports can be opened directly in a browser.
        extension = {'html': 'html', 'txt': 'txt'}.get(str(args.get('format') or '').lower(), 'md')
        return {'name': f'{title}-{_stamp(now)}.{extension}', 'data': content.encode('utf-8'),
                'admin_only': bool(COORDINATES.search(content)), 'what': f'{len(content)} 字'}
    if not mirror and kind == 'config':
        return '这台服务器没有本机同步的配置副本。'
    if kind == 'config':
        path, rel = server_insight._config_path(mirror, args.get('path') or '')
        if not path.is_file():
            return f'{rel} 不是文件；可以先用 search_server_config 找文件名。'
        if path.stat().st_size > MAX_BYTES:
            return f'{rel} 超过 8 MiB，太大了。'
        text = server_insight.redact(path.read_text(encoding='utf-8', errors='replace'))
        return {'name': safe_name(path.name), 'data': text.encode('utf-8'), 'admin_only': bool(COORDINATES.search(text)),
                'what': f'{rel}（敏感值已隐藏）'}
    if not (server or {}).get('remote_ssh_host'):
        return '这台服务器的日志和崩溃报告不在远端主机上，这里取不到。'
    if kind == 'log':
        try:
            lines = max(LOG_LINES[0], min(LOG_LINES[2], int(args.get('lines') or LOG_LINES[1])))
        except (TypeError, ValueError):
            lines = LOG_LINES[1]
        rows = reader.log_file(server, lines)
        return {'name': f'latest-{_stamp(now)}.log', 'data': '\n'.join(rows).encode('utf-8'), 'admin_only': True,
                'what': f'latest.log 末尾 {len(rows)} 行（IP 已遮挡）'}
    if kind == 'crash':
        report = reader.crash_file(server, str(args.get('name') or ''), kind=str(args.get('crash_kind') or ''))
        if not report['name']:
            return '远端没有崩溃报告。'
        return {'name': safe_name(report['name']), 'data': '\n'.join(report['lines']).encode('utf-8'), 'admin_only': True,
                'what': f'{report["name"]}（{len(report["lines"])} 行）'}
    return 'kind 只能是 ' + '、'.join(KINDS) + '。'


class FileSender:
    """Stage a file and upload it to one group's files."""

    def __init__(self, actions, outbox, clock=time.time):
        self.actions = actions          # OneBotActions with a long timeout: upload_group_file waits for the upload
        self.outbox = Path(outbox)
        self.clock = clock

    def _prune(self):
        cutoff = self.clock() - KEEP_SECONDS
        for folder in self.outbox.glob('*'):
            try:
                if folder.is_dir() and folder.stat().st_mtime < cutoff:
                    for item in folder.iterdir():
                        item.unlink()
                    folder.rmdir()
            except OSError:
                continue

    def upload(self, group_id, name, data):
        if len(data) > MAX_BYTES:
            raise ValueError('文件超过 8 MiB')
        self._prune()
        folder = self.outbox / f'{_stamp(self.clock())}-{uuid.uuid4().hex[:8]}'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / safe_name(name)
        path.write_bytes(data)
        self.actions.call('upload_group_file', {'group_id': int(group_id), 'file': str(path.resolve()),
                                                'name': path.name})
        return path
