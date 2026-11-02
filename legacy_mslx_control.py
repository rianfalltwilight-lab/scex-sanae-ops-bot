"""Confirmed Legacy controls use the existing audited MSLX fleet entry point."""
from pathlib import Path
import base64
import json
import os
import subprocess
import sys
import time

from legacy_backup_control import notify

HERE = Path(__file__).resolve().parent
POWERSHELL = os.environ.get('SANAE_MSLX_POWERSHELL', 'powershell.exe')
FLEET = os.environ.get('SANAE_MSLX_CONTROL_SCRIPT', '').strip()
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
LABELS = {'restart': '重启', 'stop': '停服'}
# A restart includes stop and start waits; bound the external controller's total runtime.
RUN_TIMEOUT_SECONDS = 35 * 60
# Each fleet phase appends one JSON line; inspect only lines added during this request.
AUDIT = Path(os.environ.get('SANAE_MSLX_AUDIT_PATH') or HERE / 'state' / 'fleet-actions.jsonl')
_PHASES = {'stop': '停服阶段', 'start': '开服阶段'}
_REASONS = (
    # Round 51: the fleet script falls back to RCON when the console cannot be reached.
    (('RCON fallback failed',), '连不上 Mac 上的 MSLX 控制台，改用 RCON 也没成功，停服前的公告和存档命令没发出去，所以没有停服'),
    (('无法连接到远程服务器', 'Unable to connect to the remote server'),
     '连不上 Mac 上的 MSLX 控制台，停服前的公告和存档命令没发出去，所以没有停服'),
    (('Could not reach Legacy control node',), '连不上 Mac 上的 MSLX 节点（SSH）'),
    (('Could not read node API credential',), '读不到 MSLX 节点的 API 凭据（SSH）'),
    (('already changing state',), 'MSLX 里怀旧服正在启动或停止，等它结束再试'),
    (('did not reach',), 'MSLX 在限定时间内没等到目标状态'),
    (('rejected the Legacy action',), 'MSLX 拒绝了这次操作'),
)


def control_args(action, uid):
    if action not in LABELS:
        raise ValueError('Unsupported Legacy action')
    if not FLEET:
        raise ValueError('SANAE_MSLX_CONTROL_SCRIPT is not configured')
    def literal(value):
        return "'" + str(value).replace("'", "''") + "'"
    # Windows PowerShell 5 -File treats an explicit switch value as a string.
    # Invoke within PowerShell so Confirm receives the actual Boolean $false.
    code = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); & "
            + literal(FLEET) + " -Target Legacy -Action " + literal(action)
            + " -ApprovalReference " + literal('Sanae confirmed !%s by QQ %s' % (action, uid))
            + " -ApprovePlayerImpact -NoticeSeconds 60 -TimeoutSeconds 900 -Confirm:$false")
    return [POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-EncodedCommand', base64.b64encode(code.encode('utf-16-le')).decode('ascii')]


def start(action, uid):
    if not FLEET:
        return '[控制台] 尚未配置 MSLX 控制入口，本次未执行。'
    control_args(action, uid)
    directory = HERE / 'logs'
    directory.mkdir(exist_ok=True)
    with (directory / 'legacy-mslx-control.log').open('ab') as log:
        subprocess.Popen([sys.executable, '-X', 'utf8', str(Path(__file__).resolve()),
                          '--run', action, str(uid)], cwd=str(HERE),
                         stdout=log, stderr=subprocess.STDOUT,
                         creationflags=NO_WINDOW, close_fds=True)
    return ('[控制台] 已提交怀旧服%s到 MSLX；有人在线时先公告并等待 60 秒，再保存停服。'
            '\n完成或失败后会回群通知。') % LABELS[action]


def server_state():
    """One line on whether Legacy answers its console right now; never raises."""
    try:
        import server_registry
        server = server_registry.resolve_server('legacy')
        if not server:
            return '查不到怀旧服的配置'
        players = (server_registry.parse_player_list(server_registry.query_server(server, 'list')) or {}).get('players')
        return '怀旧服现在能正常响应' + ('，在线 %d 人' % len(players) if players is not None else '')
    except Exception as error:
        return '怀旧服现在没有响应（%s）' % type(error).__name__


def _stamp():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def _audit_offset(path=None):
    try:
        return (path or AUDIT).stat().st_size
    except OSError:
        return None


def failure_reason(offset, path=None):
    """The failed phase and why, from audit lines written after `offset`; '' when there is none."""
    if offset is None:
        return ''
    try:
        with (path or AUDIT).open('rb') as stream:
            stream.seek(offset)
            added = stream.read(65536).decode('utf-8', errors='replace')
    except OSError:
        return ''
    for line in added.splitlines():
        try:
            row = json.loads(line.lstrip('\ufeff'))
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get('success') is not False or row.get('action') not in _PHASES:
            continue
        result = str(row.get('result') or '').strip()
        reason = next((text for keys, text in _REASONS if any(key in result for key in keys)), result[:80] or '原因不明')
        return '%s出错：%s' % (_PHASES[row['action']], reason)
    return ''


def _output():
    """This worker's stdout (the control log), so the fleet script's own messages land there too."""
    try:
        sys.stdout.flush()
        sys.stdout.fileno()
        return sys.stdout
    except (AttributeError, OSError, ValueError):
        return None


def _stop_tree(process):
    try:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True,
                       timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        process.kill()


def run(action, uid):
    label = LABELS[action]
    print('[%s] %s requested by QQ %s' % (_stamp(), action, uid), flush=True)
    offset = _audit_offset()
    try:
        output = _output()
        process = subprocess.Popen(control_args(action, uid), cwd=str(HERE), creationflags=NO_WINDOW,
                                   **({'stdout': output, 'stderr': subprocess.STDOUT} if output else {}))
        try:
            returncode = process.wait(timeout=RUN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            _stop_tree(process)
            returncode = None
        if returncode == 0:
            text = ('[怀旧][控制台] MSLX 已重新启动怀旧服，正在加载。'
                    if action == 'restart' else '[怀旧][控制台] MSLX 已停止怀旧服。')
        elif returncode is None:
            text = ('[怀旧][控制台] %s在 %d 分钟内没有完成（MSLX 控制一直没有回音），已停止等待；%s。'
                    '请管理员确认 MSLX 状态。' % (label, RUN_TIMEOUT_SECONDS // 60, server_state()))
        else:
            reason = failure_reason(offset)
            text = ('[怀旧][控制台] %s失败%s；%s。请检查 MSLX 状态和本地控制日志。'
                    % (label, '（%s）' % reason if reason else '', server_state()))
    except (OSError, subprocess.SubprocessError) as error:
        text = '[怀旧][控制台] %s失败：%s；请检查本地控制日志。' % (label, type(error).__name__)
    print('[%s] %s' % (_stamp(), text), flush=True)
    notify(text)


if __name__ == '__main__' and len(sys.argv) == 4 and sys.argv[1] == '--run':
    run(sys.argv[2], sys.argv[3])
