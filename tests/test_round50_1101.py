"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_reply_guards as guards
from tests.test_fusion_integration import bridge, s
import legacy_mslx_control as control

ADMIN_GROUP = 2105
MAIN_GROUP = 1001


class StrayScriptTests(unittest.TestCase):
    def test_hangul_is_removed_from_chinese(self):
        self.assertEqual('先去角落里凉快5分钟吧', s._strip_stray_script('흐 先去角落里凉快5分钟吧'))
        self.assertEqual('흐 你好', s._strip_stray_script('흐 你好', '韩语的“嗯”怎么写'))
        self.assertEqual('안녕하세요 是你好', s._strip_stray_script('안녕하세요 是你好', '안녕하세요 是什么意思'))

    def test_a_notice_without_chinese_is_unusable(self):
        for text in ('흐💭', '💭', '', '<｜｜DSML｜｜ calls>', 'ok~'):
            with self.subTest(text=text):
                self.assertTrue(s.unusable_notice(text))
        self.assertFalse(s.unusable_notice('链接先收收，凉快5分钟吧'))


class FunNoticeTests(unittest.TestCase):
    ITEM = {'id': '1', 'uid': '2004', 'text': '晚上父母不在家🔞 https://h5.example/x'}

    def notice(self, *texts):
        with mock.patch.object(s, 'write_fun_mute_notice', side_effect=list(texts)) as writer:
            text = bridge._fun_notice(self.ITEM, 'adult', 300, {'reason': '引流链接'}, [], MAIN_GROUP)
        return text, writer.call_count

    def test_an_unusable_notice_is_written_again(self):
        self.assertEqual(('链接先收收，凉快5分钟吧', 2), self.notice('흐💭', '链接先收收，凉快5分钟吧'))

    def test_two_unusable_notices_mean_no_mute(self):
        self.assertEqual(('', 2), self.notice('흐💭', '💭'))

    def test_silence_and_good_notices_are_not_retried(self):
        self.assertEqual(('', 1), self.notice('[SILENT]'))
        self.assertEqual(('凉快5分钟吧', 1), self.notice('흐 凉快5分钟吧'))


NETWORK = ('[怀旧] 服务器网络\n- 游戏端口 25566 的连接：5 个（公网 4、局域网 1）\n'
           '- 管理员可见：出口 198.51.100.7；解析 198.51.100.7；公网连接来源：192.0.2.x ×1、203.0.113.x ×2、'
           '2001:db8:24a0:… ×1\n判断：没看到明显问题。NeoForge 21.1.77，日志 21:45:43。')


class AddressTests(unittest.TestCase):
    def call(self, name, group, result=NETWORK, privileged=True):
        with mock.patch.object(s, 'ADMIN_GROUP_IDS', frozenset({ADMIN_GROUP})), \
                mock.patch.object(s, 'ADMIN_NOTIFY_FN', mock.Mock(return_value=True)) as notify, \
                mock.patch.object(s, '_execute_tool', return_value=result):
            text = s.execute_tool(name, {}, privileged, current_user_text='服务器玩家几个用的备线，几个用的主线？',
                                  group_id=group, user_id='2002', nickname='FixtureAdmin')
        return text, notify

    def test_addresses_are_hidden_outside_the_admin_group(self):
        for privileged in (True, False):
            with self.subTest(privileged=privileged):
                text, notify = self.call('server_network', MAIN_GROUP, privileged=privileged)
                for value in ('192.0.2', '203.0.113', '198.51.100.7', '2001:db8'):
                    self.assertNotIn(value, text)
                self.assertIn('[IP 已隐藏] ×2', text)
                self.assertIn('只在管理群给', text)
                self.assertIn('NeoForge 21.1.77，日志 21:45:43', text)
                notify.assert_not_called()

    def test_the_admin_group_and_other_tools_keep_them(self):
        self.assertEqual(NETWORK, self.call('server_network', ADMIN_GROUP)[0])
        self.assertEqual(NETWORK, self.call('web_search', MAIN_GROUP)[0])
        self.assertEqual('版本 1.21.1，地址 game.example:25565',
                         self.call('read_server_log', MAIN_GROUP, '版本 1.21.1，地址 game.example:25565')[0])
        self.assertTrue(self.call('read_server_log', MAIN_GROUP, '地址是1.2.3.4的')[0].startswith('地址是[IP 已隐藏]的'))


NBT = ('FixturePlayerB has the following entity data: {' + 'a' * 1800
       + ', Pos: [-123.58d, 64.87d, 456.20d], ' + 'b' * 1800 + '}')


class CoordinateTests(unittest.TestCase):
    def call(self, text, result=NBT):
        with mock.patch.object(s, 'ADMIN_GROUP_IDS', frozenset({ADMIN_GROUP})), \
                mock.patch.object(s, 'ADMIN_NOTIFY_FN', mock.Mock(return_value=True)) as notify, \
                mock.patch.object(s, '_execute_tool', return_value=result):
            out = s.execute_tool('run_rcon', {'command': 'data get entity FixturePlayerB'}, True,
                                 current_user_text=text, group_id=2103, user_id='2002',
                                 nickname='FixtureAdmin')
        return out, notify

    def test_coordinates_are_hidden_without_a_relay_when_nobody_asked_where(self):
        out, notify = self.call('@早苗 你怎么查询扭曲的，在哪个目录下')
        self.assertIn('[坐标已隐藏]', out)
        self.assertNotIn('-123.58d', out)
        notify.assert_not_called()

    def test_a_position_question_relays_only_the_coordinates(self):
        out, notify = self.call('@早苗 FixturePlayerB 现在在哪')
        self.assertIn('[坐标已发管理群]', out)
        sent = notify.call_args.args[0]
        self.assertIn('[-123.58d, 64.87d, 456.20d]', sent)
        self.assertLess(len(sent), 400)

    def test_where_a_thing_is_kept_is_not_a_position(self):
        for text in ('FixtureMember 去过哪', 'FixturePlayerB 在哪', '他在哪里', '附近有什么', '坐标多少'):
            with self.subTest(text=text):
                self.assertTrue(s._asks_position(text))
        for text in ('在哪个目录下', '客户端在哪下载', '这个配置在哪个文件', '扭曲在哪看', '你都能做什么'):
            with self.subTest(text=text):
                self.assertFalse(s._asks_position(text))


def tool_calls(*rows):
    return {'choices': [{'message': {'content': '', 'tool_calls': [
        {'id': f'c{i}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
        for i, (name, args) in enumerate(rows)]}}], 'usage': {}}


# search_server_commands is left out: for a syntax question its catalog result is the answer by itself.
LOOKUPS = ([('verify_rcon_command', {'command': 'tc'}), ('search_server_config', {'query': 'warp'}),
            ('group_info', {'topic': 'notices'}), ('thaumcraft_progress', {'top': 'warp'}),
            ('run_rcon', {'command': 'data get entity FixturePlayerB ForgeData'})] * 3)[:13]


class ToolCapTests(guards.OfflineCase):
    SERVER = {'id': 'legacy', 'prefix': '[怀旧]'}

    def run_turn(self, rows):
        payloads = []
        replies = [tool_calls(*rows), guards.model_reply('扭曲用 /thaumcraft warp 查，配置在 config/thaumcraft')]

        def post(payload, **kwargs):
            payloads.append(dict(payload))
            return replies.pop(0)
        with mock.patch.object(s, '_text_post', side_effect=post), \
                mock.patch.object(s, 'execute_tool', return_value='查到一些结果') as execute:
            answer, _usage, _used = s.run_agent('查询扭曲用什么命令呀', 'u', True, 'g', selected_server=self.SERVER,
                                                explicit_server=True)
        return answer, payloads, execute

    def test_lookups_are_answered_from_their_results(self):
        answer, payloads, execute = self.run_turn(LOOKUPS)
        self.assertEqual('扭曲用 /thaumcraft warp 查，配置在 config/thaumcraft', answer)
        self.assertEqual(2, len(payloads))
        self.assertEqual('none', payloads[-1].get('tool_choice'))
        rows = [m for m in payloads[-1]['messages'] if m.get('role') == 'tool']
        self.assertEqual(13, len(rows))
        self.assertIn('本轮查询次数已到上限', rows[-1]['content'])

    def test_a_turn_that_reached_people_still_stops(self):
        answer, payloads, execute = self.run_turn([('notify_admins', {'message': 'x'})] + LOOKUPS[:12])
        self.assertIn('本次已达到工具调用上限', answer)
        self.assertEqual(1, len(payloads))


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        for name in ('_AI_PENDING', '_AI_LATEST'):
            patcher = mock.patch.object(bridge, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def event(mid, text='[CQ:reply,id=77][CQ:at,qq=1002] 这个符号你猜一下可能性', uid='2003'):
        return {'group_id': MAIN_GROUP, 'user_id': uid, 'message_id': mid, 'raw_message': text,
                'sender': {'card': 'FixtureMember'}}

    def test_the_same_question_while_the_first_is_pending(self):
        bridge._ai_pending_start(self.event('1'))
        self.assertTrue(bridge._duplicate_pending(self.event('2', '[CQ:reply,id=77]这个符号你猜一下可能性 ')))
        self.assertFalse(bridge._duplicate_pending(self.event('2', uid='6205')))
        self.assertFalse(bridge._duplicate_pending(self.event('2', '[CQ:reply,id=78]这个符号你猜一下可能性')))
        self.assertFalse(bridge._duplicate_pending(self.event('1')))
        bridge._ai_pending_done(self.event('1'))
        self.assertFalse(bridge._duplicate_pending(self.event('2')))

    def test_bare_calls_and_old_turns_are_not_duplicates(self):
        bridge._ai_pending_start(self.event('1', '[CQ:at,qq=1002]'))
        self.assertFalse(bridge._duplicate_pending(self.event('2', '[CQ:at,qq=1002]')))
        bridge._ai_pending_start(self.event('3'))
        later = bridge.time.time() + 600
        self.assertFalse(bridge._duplicate_pending(self.event('4'), now=later))


STOP_FAILED = {'at': '2026-10-31T21:45:43.79+09:00', 'target': 'Legacy', 'action': 'stop', 'success': False,
               'result': '使用“0”个参数调用“GetResult”时发生异常:“无法连接到远程服务器”'}
RESTART_FAILED = dict(STOP_FAILED, action='restart')


class RestartReasonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audit = Path(self.temp.name) / 'fleet-actions.jsonl'
        self.audit.write_text(json.dumps(dict(STOP_FAILED, result='old')) + '\n', encoding='utf-8')

    def append(self, *rows):
        with self.audit.open('a', encoding='utf-8') as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + '\n')

    def test_the_failed_phase_comes_from_new_audit_lines(self):
        offset = control._audit_offset(self.audit)
        self.assertEqual('', control.failure_reason(offset, self.audit))
        self.append(STOP_FAILED, RESTART_FAILED)
        self.assertEqual('停服阶段出错：连不上 Mac 上的 MSLX 控制台，停服前的公告和存档命令没发出去，所以没有停服',
                         control.failure_reason(offset, self.audit))
        self.assertEqual('', control.failure_reason(None, self.audit))

    def test_the_group_notice_names_the_reason(self):
        process = mock.Mock(pid=4321)
        process.wait.return_value = 1
        with mock.patch.object(control, 'FLEET', 'fixture-control.ps1'), \
                mock.patch.object(control, 'AUDIT', self.audit), \
                mock.patch.object(control.subprocess, 'Popen',
                                  side_effect=lambda *a, **k: self.append(STOP_FAILED, RESTART_FAILED) or process), \
                mock.patch.object(control, 'server_state', return_value='怀旧服现在能正常响应，在线 1 人'), \
                mock.patch.object(control, 'notify') as notify:
            control.run('restart', '2002')
        self.assertEqual('[怀旧][控制台] 重启失败（停服阶段出错：连不上 Mac 上的 MSLX 控制台，停服前的公告和存档命令没发出去，'
                         '所以没有停服）；怀旧服现在能正常响应，在线 1 人。请检查 MSLX 状态和本地控制日志。',
                         notify.call_args.args[0])

    def test_an_unknown_error_is_shown_briefly(self):
        offset = control._audit_offset(self.audit)
        self.append(dict(STOP_FAILED, action='start', result='x' * 200))
        self.assertEqual('开服阶段出错：' + 'x' * 80, control.failure_reason(offset, self.audit))


if __name__ == '__main__':
    unittest.main()
