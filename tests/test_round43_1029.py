"""Offline regression with synthetic identities, messages, and server fixtures."""
import base64
import contextlib
import gzip
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from tests.test_fusion_integration import FusionCase, bridge, s
import server_chat

NOW = datetime(2026, 10, 29, 20, 0, tzinfo=server_chat.TZ)
CHAT = '[Server thread/INFO] [net.minecraft.server.MinecraftServer/]: '
LATEST = [f'[2910月2026 13:33:41.755] {CHAT}[Not Secure] <FixturePlayerE> 这充电',
          f'[2910月2026 13:34:00.000] {CHAT}<FixtureMember> 来 1000 64 -2000 集合',
          f'[2910月2026 13:35:00.000] {CHAT}[Not Secure] <Server> 公告',
          f'[2910月2026 13:36:00.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: FixtureMember joined the game',
          f'[29Oct2026 13:37:00.000] {CHAT}<FixturePlayerC> tps 好低']
ARCHIVE = [f'[1910月2026 23:59:00.000] {CHAT}[Not Secure] <FixturePlayerC> 前一天',
           f'[2010月2026 20:11:01.808] {CHAT}[Not Secure] <FixturePlayerC> 粒子聚合感觉是内嵌的分子重组仪',
           f'[2010月2026 20:12:46.961] {CHAT}[Not Secure] <FixturePlayerC> 其实路径很简单',
           f'[2010月2026 20:13:00.000] {CHAT}[Not Secure] <FixturePlayerF> X 300 Z -200 这里']


class ScriptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        logs = self.root / 'logs'
        logs.mkdir()
        (logs / 'latest.log').write_text('\n'.join(LATEST) + '\n', encoding='utf-8')
        with gzip.open(logs / '2026-10-20-1.log.gz', 'wt', encoding='utf-8') as stream:
            stream.write('\n'.join(ARCHIVE) + '\n')
        with gzip.open(logs / '2026-10-14-1.log.gz', 'wt', encoding='utf-8') as stream:
            stream.write(f'[1410月2026 10:00:00.000] {CHAT}<Old> 很早\n')

    def run_script(self, args):
        config = dict(server_chat.query_config(args, now=NOW), root=str(self.root))
        body = server_chat.CHAT_SCRIPT.replace('__CONFIG__', base64.b64encode(json.dumps(config).encode()).decode())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(body, 'chat-script', 'exec'), {})
        return json.loads(out.getvalue()), config

    def test_a_day_a_player_and_a_keyword(self):
        data, config = self.run_script({'date': '10-20', 'player': 'fixtureplayerc'})
        self.assertEqual([['2026-10-20', '20:11:01', 'FixturePlayerC', '粒子聚合感觉是内嵌的分子重组仪'],
                          ['2026-10-20', '20:12:46', 'FixturePlayerC', '其实路径很简单']], data['rows'])
        self.assertEqual('2026-10-14', data['first_log'])
        self.assertNotIn('2026-10-14-1.log.gz', data['scanned'])        # outside the day's window
        data, _ = self.run_script({'keyword': 'TPS'})
        self.assertEqual([['2026-10-29', '13:37:00', 'FixturePlayerC', 'tps 好低']], data['rows'])
        data, _ = self.run_script({})
        self.assertEqual(['FixturePlayerE', 'FixtureMember', 'FixturePlayerC'], [row[2] for row in data['rows']])  # no <Server>

    def test_the_report(self):
        data, config = self.run_script({})
        hidden = server_chat.format_chat('[怀旧]', data, config)
        self.assertIn('10-29 13:34:00 <FixtureMember> 来 [坐标] 集合', hidden)
        self.assertIn('坐标在管理群外已隐去', hidden)
        shown = server_chat.format_chat('[怀旧]', data, config, hide_coordinates=False)
        self.assertIn('来 1000 64 -2000 集合', shown)
        data, config = self.run_script({'date': '10-20', 'player': 'FixturePlayerF'})
        self.assertIn('<FixturePlayerF> [坐标] 这里', server_chat.format_chat('[怀旧]', data, config))
        data, config = self.run_script({'date': '2026-10-01'})
        self.assertIn('早于服务器现存的日志', server_chat.format_chat('[怀旧]', data, config))
        data, config = self.run_script({'date': '10-21'})
        self.assertIn('没有找到聊天记录', server_chat.format_chat('[怀旧]', data, config))

    def test_dates(self):
        self.assertEqual('2026-10-20', server_chat.resolve_date('10-20', NOW))
        self.assertEqual('2026-10-20', server_chat.resolve_date('2026/10/20', NOW))
        self.assertEqual('2026-10-20', server_chat.resolve_date('10月20日', NOW))
        self.assertEqual('2026-10-28', server_chat.resolve_date('昨天', NOW))
        self.assertEqual('2025-12-30', server_chat.resolve_date('12-30', NOW))
        self.assertEqual('', server_chat.resolve_date('', NOW))
        with self.assertRaises(ValueError):
            server_chat.resolve_date('上周', NOW)
        config = server_chat.query_config({'player': 'Alice; rm -rf', 'days': 99, 'limit': 500}, now=NOW)
        self.assertEqual(('Alicermrf', '2026-10-16', 60), (config['player'], config['from'], config['limit']))


class ToolTests(unittest.TestCase):
    DATA = {'rows': [['2026-10-29', '13:34:00', 'FixtureMember', '来 1000 64 -2000 集合']], 'total': 1,
            'first_log': '2026-10-14', 'scanned': ['latest.log']}

    def run_tool(self, group, privileged):
        server = {'id': 'legacy', 'prefix': '[怀旧]', 'remote_ssh_host': 'remote-test'}
        notes = []
        with mock.patch.object(s, 'ADMIN_GROUP_IDS', frozenset({2105})), \
                mock.patch.object(s, 'ADMIN_NOTIFY_FN', lambda text: notes.append(text) or True), \
                mock.patch.object(s._sanae_local_ops, '_resolved_server', return_value=server), \
                mock.patch.object(server_chat, 'chat_lines', return_value=self.DATA):
            result = s.execute_tool('server_chat', {'date': '今天'}, privileged, selected_server=server,
                                    group_id=group, current_user_text='FixtureMember 今天在游戏里说了什么')
        return result, notes

    def test_coordinates_stay_out_of_player_groups(self):
        for privileged in (False, True):
            with self.subTest(privileged=privileged):
                result, notes = self.run_tool(1001, privileged)
                self.assertIn('来 [坐标] 集合', result)
                self.assertEqual([], notes)
        result, notes = self.run_tool(2105, True)
        self.assertIn('1000 64 -2000', result)
        self.assertEqual([], notes)

    def test_questions_about_in_game_chat_need_a_tool(self):
        for text in ('FixturePlayerC 20号在游戏里说了什么', '服里刚才有人骂人吗', '游戏里的聊天记录能查吗', '他在服里说什么了'):
            with self.subTest(text=text):
                self.assertTrue(s._has_server_query_intent(text))
                self.assertFalse(s._broadcast_request(s._clean_intent_text(text)))
        self.assertTrue(s._broadcast_request(s._clean_intent_text('服里喊一声让大家上线')))
        self.assertIn('server_chat', s.READ_QUERY_TOOL_NAMES)
        self.assertIn('server_chat', [tool['function']['name'] for tool in s.TOOLS_MEMBER])


class AdminGroupTests(FusionCase):
    def test_bug_list_answers_in_the_admin_group(self):
        with mock.patch.object(bridge, 'BUG_REPORT_GROUPS', frozenset({1001, 2103})), \
                mock.patch.object(bridge, 'BUG_DIGEST_GROUPS', frozenset({2105})), \
                mock.patch.object(bridge, 'LLBOT_GROUPS', frozenset({1001, 2103, 2105})), \
                mock.patch.object(bridge, 'ADMINS', {'2002'}), \
                mock.patch.object(bridge._bugs, 'command', return_value='未处理的问题反馈：…') as command:
            self.handler._process_event(self.event('!bug', uid='2002', gid=2105))
            self.dispatch_workers()
        command.assert_called_once()
        self.send.assert_called_once()
        self.assertEqual('未处理的问题反馈：…', self.send.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
