"""Offline regression with synthetic identities, messages, and server fixtures."""
import gzip
import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from tests.test_fusion_integration import FusionCase, bridge, s
import log_reader as lr

CLIENT_CRASH = """---- Minecraft Crash Report ----
// Who set us up the TNT?
Time: 2026-10-30 12:00:01
Description: Unexpected error

java.lang.NullPointerException: Cannot invoke "net.minecraft.world.entity.Entity.getId()" because "entity" is null
	at TRANSFORMER/minecraft@1.21.1/net.minecraft.client.renderer.LevelRenderer.renderLevel(LevelRenderer.java:1200) ~[client-1.21.1-srg.jar%23386!/:?] {re:mixin,pl:mixin:APP:sodium.mixins.json:core.LevelRendererMixin,pl:mixin:A}
	at TRANSFORMER/slashblade@2.1.9/mods.flammpfeil.slashblade.client.renderer.LockonCircleRender.onRenderWorldLast(LockonCircleRender.java:55) ~[SlashBlade.jar%23500!/:2.1.9] {re:classloading}
	at TRANSFORMER/minecraft@1.21.1/net.minecraft.client.Minecraft.runTick(Minecraft.java:1300) ~[client-1.21.1-srg.jar%23386!/:?] {}
Caused by: java.lang.IllegalStateException: boom

-- System Details --
Details:
	Minecraft Version: 1.21.1
	Operating System: Windows 10 (amd64) version 10.0
	Java Version: 21.0.5, Microsoft
	Memory: 3000000000 bytes (2861 MiB) / 6442450944 bytes (6144 MiB) up to 8589934592 bytes (8192 MiB)
	JVM Flags: 3 total; -Xmx8192m -XX:+UseG1GC --accessToken SECRET123
	Graphics card #0 name: NVIDIA GeForce RTX 3060
	Launched Version: scex legacy genesis
	Type: Client (map_client.txt)
	Mod List:\x20
		SlashBlade.jar                                    |SlashBlade:Resharpened        |slashblade                    |2.1.9               |Manifest: NOSIGNATURE
		ae2-19.2.10.jar                                   |Applied Energistics 2         |ae2                           |19.2.10             |Manifest: NOSIGNATURE
		jei-1.21.1.jar                                    |Just Enough Items             |jei                           |19.70.0.464         |Manifest: NOSIGNATURE
	Log path: C:\\Users\\Alice\\AppData\\Roaming\\.minecraft\\logs\\latest.log
"""
SERVER_MODS = {'slashblade': '2.1.9', 'ae2': '19.2.18', 'jei': '19.64.0.455'}
HS_ERR = """#
# A fatal error has been detected by the Java Runtime Environment:
#
#  EXCEPTION_ACCESS_VIOLATION (0xc0000005) at pc=0x00007ffd, pid=1234, tid=5678
#
# JRE version: OpenJDK Runtime Environment Microsoft (21.0.5+11) (build 21.0.5+11-LTS)
# Problematic frame:
# C  [atio6axx.dll+0x1a2b3c]
#
---------------  S U M M A R Y ------------

Command Line: -Xmx8G net.minecraft.client.main.Main
Host: AMD Ryzen 5 5600, 12 cores, 15G,  Windows 10 , 64 bit Build 19041
Native frames: (J=compiled Java code, j=interpreted, Vv=VM code, C=native code)
C  [atio6axx.dll+0x1a2b3c]
C  [atio6axx.dll+0x112233]
j  org.lwjgl.opengl.GL11C.nglDrawElements(IIIJ)V+0
"""
LATEST = """[30Oct2026 12:00:00.000] [main/INFO] [cpw.mods.modlauncher.Launcher/MODLAUNCHER]: ModLauncher running: args [--username, Alice, --accessToken, ❄❄❄❄❄❄❄❄]
[30Oct2026 12:00:05.000] [main/INFO] [net.neoforged.fml.loading.FMLLoader/CORE]: Loading Minecraft 1.21.1 with NeoForge 21.1.200
[30Oct2026 12:00:30.000] [main/ERROR] [net.neoforged.fml.loading.ModSorter/LOADING]: Missing or unsupported mandatory dependencies:
	Mod ID: 'geckolib', Requested by: 'iceandfire', Expected range: '[4.7,)', Actual version: '[MISSING]'
[30Oct2026 12:00:31.000] [main/INFO] [net.minecraft.client.Minecraft/]: Connecting to 203.0.113.45:25566
"""
DIAG = {'errorCode': 'E-FETCH', 'message': '[获取清单失败] 连接更新源超时。', 'packId': 'scex-legacy-genesis'}


def zip_bytes(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, text in entries:
            archive.writestr(name, text)
    return buffer.getvalue()


class ReaderTests(unittest.TestCase):
    def test_a_client_crash_names_the_mod_and_the_version_gaps(self):
        text = lr.excerpt('crash-2026-10-30_12.00.01-client.txt', CLIENT_CRASH.encode('utf-8'), SERVER_MODS)
        self.assertIn('Minecraft 崩溃报告', text)
        self.assertIn('错误：java.lang.NullPointerException', text)
        self.assertIn('堆栈里的模组（从上到下）：slashblade@2.1.9 LockonCircleRender.onRenderWorldLast', text)
        self.assertIn('相关 mixin 配置：sodium', text)
        self.assertIn('原因链：Caused by: java.lang.IllegalStateException: boom', text)
        self.assertIn('Graphics card #0 name: NVIDIA GeForce RTX 3060', text)
        self.assertIn('和服务器版本不同的模组：ae2 客户端 19.2.10 / 服务器 19.2.18；jei 客户端 19.70.0.464 / 服务器 19.64.0.455',
                      text)
        self.assertNotIn('SECRET123', text)
        self.assertNotIn('Alice', text)

    def test_a_server_crash_is_not_compared_with_the_server(self):
        text = lr.excerpt('crash.txt', CLIENT_CRASH.replace('Type: Client', 'Type: Dedicated Server').encode(), SERVER_MODS)
        self.assertNotIn('和服务器版本不同', text)

    def test_jvm_logs_and_diagnostics(self):
        jvm = lr.excerpt('hs_err_pid1234.log', HS_ERR.encode(), {})
        self.assertIn('Java 虚拟机致命错误日志', jvm)
        self.assertIn('# C  [atio6axx.dll+0x1a2b3c]', jvm)
        self.assertIn('原生调用栈：', jvm)
        log = lr.excerpt('latest.log', LATEST.encode(), {})
        self.assertIn('Missing or unsupported mandatory dependencies', log)
        self.assertIn("Mod ID: 'geckolib'", log)
        self.assertNotIn('203.0.113.45', log)
        self.assertEqual('Connecting to 203.0.113.*:25566', lr.redact('Connecting to 203.0.113.45:25566'))
        self.assertNotIn('Alice', log)
        package = zip_bytes([('summary.json', json.dumps(DIAG, ensure_ascii=False)),
                             ('.portable-sync-logs/latest.log', '[同步] 清单候选：http://192.0.2.16/***\n[错误编号] E-FETCH'),
                             ('mods/x.jar', 'PK')])
        text = lr.excerpt('更新诊断包.zip', package, {})
        self.assertIn('〔summary.json｜更新器诊断〕', text)
        self.assertIn('E-FETCH', text)
        self.assertIn('http://192.0.2.*/', text)
        self.assertNotIn('x.jar', text)
        gz = lr.excerpt('2026-10-30-1.log.gz', gzip.compress(LATEST.encode()), {})
        self.assertIn('〔2026-10-30-1.log｜游戏/启动器日志〕', gz)

    def test_names_and_redaction(self):
        for name in ('crash-2026-10-30_12.00.01-client.txt', 'hs_err_pid99.log', '更新诊断包.zip', 'my_crash.log'):
            self.assertTrue(lr.OBVIOUS.search(name), name)
        for name in ('latest.log', 'UPDATE-URL.txt', '模组清单.csv'):
            self.assertFalse(lr.OBVIOUS.search(name), name)
        self.assertTrue(lr.readable('latest.log'))
        self.assertFalse(lr.readable('SingularityIteration_PV.mp4'))
        self.assertEqual('at TRANSFORMER/minecraft@1.21.1/net v 21.1.4.0 <邮箱>',
                         lr.redact('at TRANSFORMER/minecraft@1.21.1/net v 21.1.4.0 bob@qq.com'))

    def test_files_from_llbot(self):
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, 'abc.')                        # LLBot saves "<uuid>." files
            with open('\\\\?\\' + path if os.name == 'nt' else path, 'wb') as stream:
                stream.write(LATEST.encode())
            call = mock.Mock(return_value={'file': path, 'file_name': 'latest.log'})
            with mock.patch.object(lr, '_ROOTS', [Path(temp)]):
                self.assertEqual(LATEST.encode(), lr.fetch(call, {'file_id': '/x', 'name': 'latest.log', 'size': 10}))
                with self.assertRaises(ValueError):
                    lr._read_local(os.path.join(temp, '..', 'other.txt'), 100)
            with self.assertRaises(ValueError):
                lr._read_local(path, 100)                            # outside the allowed folders
            os.remove('\\\\?\\' + path if os.name == 'nt' else path)
        with self.assertRaises(ValueError):
            lr.fetch(call, {'file_id': '/x', 'name': 'big.log', 'size': lr.MAX_FILE + 1})
        self.assertEqual([{'file_id': '/ac94', 'name': '更新诊断包.zip', 'size': 1712}],
                         lr.file_segments([{'type': 'text', 'data': {'text': 'x'}},
                                           {'type': 'file', 'data': {'file': '更新诊断包.zip', 'file_id': '/ac94',
                                                                     'file_size': '1712'}}]))


class BridgeTests(FusionCase):
    FILE = {'type': 'file', 'data': {'file': 'crash-2026-10-30_12.00.01-client.txt', 'file_id': '/crash1',
                                     'file_size': '4000'}}

    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(bridge, '_RECENT_FILES',
                                                   bridge.collections.defaultdict(lambda: bridge.collections.deque(maxlen=40))))
        self.stack.enter_context(mock.patch.object(bridge, '_LOG_HANDLED', bridge.collections.OrderedDict()))
        self.timers = self.stack.enter_context(mock.patch.object(bridge.threading, 'Timer'))
        self.stack.enter_context(mock.patch.object(bridge, 'BUG_REPORT_GROUPS', frozenset({1001})))

    def posted(self, uid='10001', mid='700'):
        event = {'post_type': 'message', 'message_type': 'group', 'group_id': 1001, 'user_id': uid,
                 'message_id': mid, 'raw_message': '[CQ:file,file=crash.txt]', 'message': [self.FILE],
                 'sender': {'card': 'FixtureMember'}}
        bridge._note_log_file(event, 1001, uid)
        return event

    def test_a_plain_crash_report_starts_the_auto_timer(self):
        self.posted()
        self.timers.assert_called_once()
        self.assertEqual(bridge.LOG_AUTO_DELAY, self.timers.call_args.args[0])
        row = self.timers.call_args.kwargs['args'][1]
        self.assertEqual(('/crash1', '700', '10001'), (row['file_id'], row['message_id'], row['user_id']))

    def test_asking_after_posting_finds_the_file(self):
        self.posted()
        ask = self.event(f'[CQ:at,qq={bridge.SANAE_QQ}] 帮我看看为什么崩了')
        row = bridge._log_file_request(ask, ask['raw_message'], 1001, '10001', True)
        self.assertEqual('/crash1', row['file_id'])
        self.assertIsNone(bridge._log_file_request(ask, ask['raw_message'], 1001, '10001', False))
        self.assertIsNone(bridge._log_file_request(ask, ask['raw_message'], 1001, '10002', True))
        other = self.event(f'[CQ:at,qq={bridge.SANAE_QQ}] 帮我看看刚才那个文件', uid='10002')
        self.assertEqual('/crash1', bridge._log_file_request(other, other['raw_message'], 1001, '10002', True)['file_id'])
        chat = self.event(f'[CQ:at,qq={bridge.SANAE_QQ}] 今天吃什么')
        self.assertIsNone(bridge._log_file_request(chat, chat['raw_message'], 1001, '10001', True))

    def test_a_quoted_file_is_read(self):
        ask = self.event(f'[CQ:reply,id=700][CQ:at,qq={bridge.SANAE_QQ}] 这个怎么回事')
        quoted = {'message_type': 'group', 'group_id': 1001, 'message': [self.FILE], 'user_id': 10003, 'sender': {'card': 'FixturePlayerC'}, 'time': 1793300000}
        with mock.patch.object(bridge._LOG_ACTIONS, 'call', return_value=quoted):
            row = bridge._log_file_request(ask, ask['raw_message'], 1001, '10001', True)
        self.assertEqual(('/crash1', '700', '10003', 'FixturePlayerC'), (row['file_id'], row['message_id'], row['user_id'], row['nick']))

    def test_the_answer_quotes_the_file_and_uses_the_excerpt(self):
        event = self.posted()
        row = bridge._RECENT_FILES['1001'][-1]
        with mock.patch.object(bridge._log_reader, 'fetch', return_value=CLIENT_CRASH.encode()), \
                mock.patch.object(bridge._log_reader, 'server_mods', return_value=SERVER_MODS), \
                mock.patch.object(s, 'sanae_reply', return_value='是拔刀剑的锁定圈渲染空指针') as reply, \
                mock.patch.object(bridge, '_send_ai_text', return_value=True) as sent:
            bridge._log_reply_thread(event, row, '10001', 1001, False, auto=True)
        evidence = reply.call_args.kwargs['evidence']
        self.assertIn('【日志文件摘录：「crash-2026-10-30_12.00.01-client.txt」', evidence)
        self.assertIn('slashblade@2.1.9', evidence)
        self.assertIn('没说话', reply.call_args.args[0])
        self.assertIsNone(reply.call_args.kwargs.get('selected_server'))
        self.assertEqual('[CQ:reply,id=700][CQ:at,qq=10001] 是拔刀剑的锁定圈渲染空指针', sent.call_args.args[0])

    def test_auto_does_not_repeat_an_answered_file(self):
        event = self.posted()
        row = bridge._RECENT_FILES['1001'][-1]
        bridge._log_claim(row['file_id'], force=True)               # somebody asked first
        with mock.patch.object(bridge, '_start_ai_worker') as worker:
            bridge._log_auto(event, row, 1001)
        worker.assert_not_called()

    def test_a_failed_read_says_so_only_when_asked(self):
        event = self.posted()
        row = bridge._RECENT_FILES['1001'][-1]
        with mock.patch.object(bridge._log_reader, 'fetch', side_effect=ValueError('文件太大（30 MB，最多 20 MB）')):
            bridge._log_reply_thread(event, row, '10001', 1001, False, auto=True)
            self.send.assert_not_called()
            bridge._log_reply_thread(event, row, '10001', 1001, False, auto=False)
        self.assertEqual('[CQ:reply,id=700][CQ:at,qq=10001] 这个文件我没读到（文件太大（30 MB，最多 20 MB））',
                         self.send.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
