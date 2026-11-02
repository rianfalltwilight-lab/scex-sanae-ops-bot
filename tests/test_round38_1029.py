"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_yachiyo_runtime as runtime_tests
import qq_files

s, bridge = runtime_tests.s, runtime_tests.bridge
ADMIN_GROUP, MAIN = 2105, 1001
INVENTORY = {'mods': [
    {'file': 'ae2wtlib-19.5.1.jar', 'id': 'ae2wtlib', 'name': 'AE2WTLib', 'version': '19.5.1', 'side': 'both',
     'metadata': 'mods.toml', 'category': '玩法扩展与兼容'},
    {'file': '[AE2多配方兼容] polyeng-0.4.1.jar', 'id': '[AE2多配方兼容] polyeng-0.4.1', 'name': 'polyeng', 'version': '',
     'metadata': 'filename', 'category': '玩法扩展与兼容'}]}


class FakeReader:
    def log_file(self, server, lines):
        return [f'line {i} from 192.0.2.*' for i in range(lines)]

    def crash_file(self, server, name='', kind=''):
        return {'name': 'crash-2026-10-26_16.00.23-server.txt', 'lines': ['---- Minecraft Crash Report ----',
                                                                          'Block location: (12, 64, -80)']}


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'ops').mkdir()
        (self.root / 'ops' / 'mod-inventory.json').write_text(json.dumps(INVENTORY, ensure_ascii=False), encoding='utf-8')
        self.mirror = self.root / 'mirror'
        (self.mirror / 'config').mkdir(parents=True)
        (self.mirror / 'server.properties').write_text('motd=hi\nrcon.password=hunter2\n', encoding='utf-8')
        self.server = {'id': 'legacy', 'prefix': '[怀旧]', 'remote_ssh_host': 'remote-test', 'server_dir': str(self.mirror)}


class BuildTests(Temp):
    def build(self, kind, args=None):
        return qq_files.build(kind, args or {}, self.server, self.root / 'ops', str(self.mirror), 1793240700,
                              reader=FakeReader())

    def test_mods_csv_opens_in_excel(self):
        built = self.build('mods')
        self.assertTrue(built['data'].startswith(b'\xef\xbb\xbf'))
        text = built['data'].decode('utf-8-sig')
        self.assertIn('分类,名称,版本,模组 ID,文件,运行端', text)
        self.assertIn('AE2WTLib,19.5.1,ae2wtlib,ae2wtlib-19.5.1.jar,双端', text)
        self.assertIn('polyeng,,,[AE2多配方兼容] polyeng-0.4.1.jar', text)     # no metadata: no ID
        self.assertEqual('怀旧服模组清单-20261029-1025.csv', built['name'])
        self.assertFalse(built['admin_only'])

    def test_config_hides_secrets_and_stays_inside_the_mirror(self):
        built = self.build('config', {'path': 'server.properties'})
        self.assertIn('rcon.password=<已隐藏>', built['data'].decode('utf-8'))
        self.assertNotIn('hunter2', built['data'].decode('utf-8'))
        with self.assertRaises(ValueError):
            self.build('config', {'path': '../ops/mod-inventory.json'})

    def test_logs_crashes_and_coordinates_are_admin_group_only(self):
        self.assertTrue(self.build('log', {'lines': 50})['admin_only'])
        self.assertEqual(200, len(self.build('log', {'lines': 50})['data'].decode().splitlines()))   # at least 200
        self.assertTrue(self.build('crash')['admin_only'])
        report = self.build('report', {'title': '流量/报告', 'content': '# 报告\n' + '正文' * 20})
        self.assertFalse(report['admin_only'])
        self.assertEqual('流量_报告-20261029-1025.md', report['name'])
        located = self.build('report', {'title': 't', 'content': '# 报告\nFixtureMember 在 (320, 71, 640) 附近停了很久'})
        self.assertTrue(located['admin_only'])
        self.assertIn('content', self.build('report', {'content': '短'}))

    def test_coordinate_patterns(self):
        for text in ('(320, 71, 640)', 'x=-160 y=80 z=420', '[12.5d, 64.0d, -80.2d]', '区块 (-98, 260)'):
            self.assertTrue(qq_files.COORDINATES.search(text), text)
        for text in ('TPS 17.1（每刻 58.5 ms）', '第 46 名', '(10%)', 'P95 81.8 ms'):
            self.assertFalse(qq_files.COORDINATES.search(text), text)


class SenderTests(Temp):
    def test_upload_stages_the_file_and_calls_llbot(self):
        actions = mock.Mock()
        sender = qq_files.FileSender(actions, self.root / 'outbox', clock=lambda: 1793240700)
        old = self.root / 'outbox' / 'old'
        old.mkdir(parents=True)
        (old / 'x.txt').write_text('x')
        os.utime(old, (1793240700 - 3 * 86400,) * 2)
        path = sender.upload(MAIN, 'a/b.csv', b'data')
        self.assertEqual(b'data', path.read_bytes())
        self.assertEqual('a_b.csv', path.name)
        action, params = actions.call.call_args.args
        self.assertEqual('upload_group_file', action)
        self.assertEqual({'group_id': MAIN, 'file': str(path.resolve()), 'name': 'a_b.csv'}, params)
        self.assertFalse(old.exists())                                  # older than two days
        with self.assertRaises(ValueError):
            sender.upload(MAIN, 'big.log', b'x' * (qq_files.MAX_BYTES + 1))


class SendFileToolTests(Temp):
    def setUp(self):
        super().setUp()
        self.sender = mock.Mock()
        self.notify = mock.Mock(return_value=True)
        for name, value in (('FILE_SENDER', self.sender), ('ADMIN_GROUP_IDS', frozenset({ADMIN_GROUP})),
                            ('ADMIN_NOTIFY_FN', self.notify), ('_FILE_LOG', [])):
            patcher = mock.patch.object(s, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in ((s._sanae_local_ops, '_resolved_server'), ):
            patcher = mock.patch.object(target, value, return_value=self.server)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {'OPS_STATE_BASE': str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        (self.root / 'legacy').mkdir()
        (self.root / 'legacy' / 'mod-inventory.json').write_text(json.dumps(INVENTORY), encoding='utf-8')

    def send(self, args, privileged, text, group=MAIN, user='1'):
        return s._send_file(args, privileged, group, user, 'FixtureAdmin', text, {'id': 'legacy'})

    def test_members_get_the_mod_list_but_not_admin_kinds(self):
        text = self.send({'kind': 'mods'}, False, '早苗，服务器的模组清单发我一份')
        self.assertIn('已上传到本群的群文件', text)
        self.assertEqual(MAIN, self.sender.upload.call_args.args[0])
        self.assertIn('拒绝：配置、日志和崩溃报告只有管理员能要', self.send({'kind': 'log'}, False, '日志发我'))
        # Owner 10-29: members may have report files too.
        report = self.send({'kind': 'report', 'format': 'html', 'title': '性能可视化',
                            'content': '<!DOCTYPE html><html><body>' + '图表' * 20 + '</body></html>'},
                           False, '你能把上次计算的内容用html可视化呈现吗', user='3')
        self.assertIn('已上传到本群的群文件', report)
        self.assertTrue(self.sender.upload.call_args.args[1].endswith('.html'))
        self.assertIn('没有要文件', self.send({'kind': 'mods'}, False, '早苗，本服有多少模组'))

    def test_crash_reports_go_to_the_admin_group(self):
        with mock.patch.object(qq_files, 'remote_server_reader', FakeReader()):
            text = self.send({'kind': 'crash'}, True, '@早苗 把崩溃报告发我')
        self.assertIn('已上传到管理群的群文件', text)
        self.assertEqual(ADMIN_GROUP, self.sender.upload.call_args.args[0])
        self.assertIn('在群 1001 要的「crash-2026-10-26_16.00.23-server.txt」', self.notify.call_args.args[0])
        with mock.patch.object(qq_files, 'remote_server_reader', FakeReader()):
            here = self.send({'kind': 'crash'}, True, '把崩溃报告发我', group=ADMIN_GROUP)
        self.assertIn('已上传到本群的群文件', here)

    def test_rate_limit_and_off(self):
        for _ in range(s.FILE_PER_USER_HOUR):
            self.send({'kind': 'mods'}, False, '模组清单发我一份')
        self.assertIn('这一小时已经要了', self.send({'kind': 'mods'}, False, '模组清单发我一份'))
        with mock.patch.object(s, 'FILE_SENDER', None):
            self.assertIn('没开', self.send({'kind': 'mods'}, False, '模组清单发我一份', user='2'))

    def test_file_requests(self):
        for text in ('服务器的模组清单发我一份', '把崩溃报告发我', '做成文件发我', '导出一下日志', '用txt发我',
                     '把刚才的报告做成文件', '日志发我看看'):
            self.assertTrue(s._file_request(text), text)
        for text in ('早苗，群文件里有客户端吗', '怎么上传文件', '给我一个详细报告', '你能发文件吗', '本服有多少模组'):
            self.assertFalse(s._file_request(text), text)
        self.assertTrue(bridge._natural_server_operation_candidate('早苗，把崩溃报告发我', True, direct_call=True))


class CoordinateTests(unittest.TestCase):
    def setUp(self):
        self.notify = mock.Mock(return_value=True)
        for name, value in (('ADMIN_GROUP_IDS', frozenset({ADMIN_GROUP})), ('ADMIN_NOTIFY_FN', self.notify)):
            patcher = mock.patch.object(s, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.inner = mock.patch.object(s, '_execute_tool', return_value='FixtureMember：最后在主世界 (350, 61, 650)')
        self.inner.start()
        self.addCleanup(self.inner.stop)

    def call(self, name, args, privileged=True, group=2103, text='@早苗 FixtureMember 去过哪'):
        return s.execute_tool(name, args, privileged, current_user_text=text, group_id=group, user_id='2002',
                              nickname='FixtureAdmin')

    def test_outside_the_admin_group_coordinates_are_relayed(self):
        text = self.call('player_trail', {'player': 'FixtureMember'})
        self.assertIn('[坐标已发管理群]', text)
        self.assertNotIn('(350, 61, 650)', text)
        self.assertIn('(350, 61, 650)', self.notify.call_args.args[0])
        self.assertIn('在群 2103 问：@早苗 FixtureMember 去过哪', self.notify.call_args.args[0])

    def test_in_the_admin_group_and_for_members_nothing_changes(self):
        self.assertIn('(350, 61, 650)', self.call('player_trail', {}, group=ADMIN_GROUP))
        self.assertIn('(350, 61, 650)', self.call('server_world', {'topic': 'lag'}, privileged=False))
        self.notify.assert_not_called()
        with mock.patch.object(s, 'ADMIN_GROUP_IDS', frozenset()):
            self.assertIn('(350, 61, 650)', self.call('player_trail', {}))

    def test_positions_only_when_asked_where(self):
        # 10-29 10:13: "你都能做什么？尤其是对服务器内的信息掌控能力" -> player_trail as a demo.
        demo = '早苗，给他整个活，你都能做什么？尤其是对服务器内的信息掌控能力'
        self.assertIn('没有问玩家位置', self.call('player_trail', {'minutes': 60}, group=ADMIN_GROUP, text=demo))
        self.assertIn('没有问玩家位置', self.call('server_world', {'topic': 'players', 'with_coordinates': True},
                                              group=ADMIN_GROUP, text=demo))
        self.assertNotIn('没有问玩家位置', self.call('server_world', {'topic': 'lag'}, group=ADMIN_GROUP, text=demo))
        self.assertNotIn('没有问玩家位置', self.call('player_trail', {}, group=ADMIN_GROUP, text='FixtureMember 最近去过哪'))


if __name__ == '__main__':
    unittest.main()
