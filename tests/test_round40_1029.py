"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_yachiyo_runtime as runtime_tests
from tests.test_server_round8 import text_reply, tool_call
import command_catalog
import perf_chart
import remote_crash_reader
import server_insight

s, bridge = runtime_tests.s, runtime_tests.bridge
NOW = 1793254000.0          # 10-29 14:06:40 Beijing time


def samples(start, count, step=60):
    return [{'timestamp': start + i * step, 'tps': 12.0 + (i % 8), 'mspt': 55.0, 'players': 2 + i % 5, 'tick_parser': 2}
            for i in range(count)]


class ChartTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_render_and_today(self):
        path, stats = perf_chart.render(samples(NOW - 3 * 3600, 180), NOW - 3 * 3600, NOW, '[怀旧] TPS', self.root / 'a.png')
        self.assertTrue(path.read_bytes().startswith(b'\x89PNG'))
        self.assertEqual(180, stats['valid'])
        label, seconds = server_insight._window('today', now=NOW)
        self.assertEqual('今天', label)
        self.assertAlmostEqual(14 * 3600 + 6 * 60 + 40, seconds, delta=60)
        (self.root / 'legacy').mkdir()
        with open(self.root / 'legacy' / 'perf-samples.jsonl', 'w', encoding='utf-8') as stream:
            for row in samples(NOW - 3 * 3600, 180):
                stream.write(json.dumps(row) + '\n')
        self.assertIn('窗口：今天（', server_insight.trends(self.root / 'legacy', 'today', NOW))

    def test_the_tool_sends_the_picture_once_a_minute(self):
        (self.root / 'ops' / 'legacy').mkdir(parents=True)
        with open(self.root / 'ops' / 'legacy' / 'perf-samples.jsonl', 'w', encoding='utf-8') as stream:
            for row in samples(NOW - 6 * 3600, 360):
                stream.write(json.dumps(row) + '\n')
        actions = mock.Mock()
        server = {'id': 'legacy', 'prefix': '[怀旧]'}
        with mock.patch.dict(os.environ, {'OPS_STATE_BASE': str(self.root / 'ops')}), \
                mock.patch.object(s, 'QQ_INTERACT', mock.Mock(actions=actions)), \
                mock.patch.object(s, '_default_path', side_effect=lambda *parts: str(self.root.joinpath(*parts))), \
                mock.patch.object(s._sanae_local_ops, '_resolved_server', return_value=server), \
                mock.patch.object(s, '_CHART_LAST', {}):
            first = s._send_trend_chart({'window': '6h', 'chart': True}, server, 1001, now=NOW)
            again = s._send_trend_chart({'window': '6h', 'chart': True}, server, 1001, now=NOW + 30)
        self.assertIn('折线图已经发到群里了', first)
        self.assertIn('一分钟内刚发过', again)
        action, params = actions.call.call_args.args
        self.assertEqual('send_group_msg', action)
        image = params['message'][0]
        self.assertEqual('image', image['type'])
        self.assertTrue(image['data']['file'].startswith('file:///'))
        self.assertEqual(1, actions.call.call_count)
        schema = s.SERVER_TRENDS['function']['parameters']['properties']
        self.assertIn('chart', schema)
        self.assertIn('today', schema['window']['enum'])


class InGameMessageTests(unittest.TestCase):
    def test_messages_to_one_player(self):
        # Requests to message individual players.
        for text in ('[CQ:at,qq=1002] 让 FixtureMember去X 1000, Z -2000 Y 64，帮我截个图', '服务器里私聊他[CQ:at,qq=1002]',
                     '早苗，私聊 FixtureMember 让他上线', '早苗 叫 Alice 来主城', '早苗 跟 FixtureMember 说一声晚上维护',
                     '早苗 告诉 FixturePlayerE 别刷了'):
            self.assertTrue(s._has_operation_request(text), text)
        for text in ('早苗 FixtureMember 让我问你在干嘛', '早苗 我让 FixtureMember 去主城了', '早苗 怎么私聊别人', '早苗 他在服里说什么了'):
            self.assertFalse(s._has_operation_request(text), text)
        self.assertEqual('low', command_catalog.classify('msg FixtureMember 管理员请你去 X 1000'))
        self.assertEqual('low', command_catalog.classify('tell FixtureMember hi'))
        self.assertEqual('confirm', command_catalog.classify('msg @a hi'))
        self.assertEqual('confirm', command_catalog.classify('locate biome minecraft:plains'))

    def test_a_refusal_is_said_in_words(self):
        replies = iter([tool_call('request_console_command', {'command': 'msg FixtureMember hi'}),
                        text_reply('这条我没发出去：要先说清楚让我私聊谁、说什么')])
        server = {'id': 'legacy', 'prefix': '[怀旧]'}
        with mock.patch.object(s, '_text_post', side_effect=lambda payload, **kw: next(replies)), \
                mock.patch.object(s, 'execute_tool',
                                  return_value='拒绝：当前消息是在询问/分析，或没有明确要求执行；未创建确认任务。'):
            answer, _usage, _used = s.run_agent('服里的情况怎么样', '2002', True, 2103,
                                                selected_server=server, explicit_server=True)
        self.assertEqual('这条我没发出去：要先说清楚让我私聊谁、说什么', answer)


STACK = '''---- Minecraft Crash Report ----
Description: Watching Server

java.lang.Error: ServerHangWatchdog detected that a single server tick took 6201.00 seconds (should be max 0.05)
\tat TRANSFORMER/minecraft@1.21.1/net.minecraft.world.level.biome.Climate$RTree$SubTree.search(Climate.java:133) ~[server.jar] {}
\tat TRANSFORMER/biomespy@1.3.3/com.moepus.biomespy.compat.terrablender.TerraBiome.getNoiseBiome(TerraBiome.java:12) ~[x.jar] {}
\tat TRANSFORMER/minecraft@1.21.1/net.minecraft.server.commands.LocateCommand.locateBiome(LocateCommand.java:114) ~[server.jar] {}
\tat MC-BOOTSTRAP/brigadier@1.3.10/com.mojang.brigadier.context.ContextChain.runExecutable(ContextChain.java:73) ~[b.jar] {}
\tat TRANSFORMER/minecraft@1.21.1/net.minecraft.server.dedicated.DedicatedServer.lambda$runCommand$3(DedicatedServer.java:556) ~[server.jar] {}

-- Head --
'''


class CrashCulpritTests(unittest.TestCase):
    def culprit(self, text):
        script = remote_crash_reader._POSIX_SCRIPT
        source = script[script.index('VANILLA ='):script.index('def summary')]
        scope = {'re': re}
        exec(source, scope)
        return scope['culprit'](text.splitlines(True))

    def test_the_mod_and_the_command_are_named(self):
        mod, command, origin = self.culprit(STACK)
        self.assertEqual('biomespy TerraBiome.getNoiseBiome', mod)
        self.assertEqual(('locate', 'console'), (command, origin))
        text = remote_crash_reader.render('[怀旧]', {'kind': 'crash', 'name': 'crash-2026-10-29_12.47.40-server.txt',
                                                    'mtime': NOW, 'description': 'Watching Server', 'mod': mod,
                                                    'command': command, 'origin': origin})
        self.assertIn('卡在/出错于 biomespy TerraBiome.getNoiseBiome｜由控制台/RCON 执行的 locate 命令触发', text)
        self.assertEqual(('', '', ''), self.culprit('---- Minecraft Crash Report ----\nno stack\n'))


if __name__ == '__main__':
    unittest.main()
