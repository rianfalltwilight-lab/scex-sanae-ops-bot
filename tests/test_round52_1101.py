"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_remote_collectors import run_local
from tests.test_round14 import saved_data, server_for
from tests import test_yachiyo_runtime as runtime_tests
import railway_info as ri
import remote_server_reader as reader
import sanae_local_ops

s = runtime_tests.s

STATIC = {
    'builder': '服务器管理组',
    'lines': [{'number': 1, 'name': '一号线', 'title': '测试干线', 'area': 'A 区', 'length_km': 2.0, 'platform_y': 102,
               'stations': ['甲站', '乙终点站', '丙站'], 'notes': ['单程约 2 分钟。']}],
    'station_notes': {'甲站': '地面入口在 (5, 9)。'},
    'transfers': ['A、B 两区铁路不互通。'],
    'rules': ['列车要自己组装。', '双线靠右行驶。'],
    'landmarks': [{'name': '测试大桥', 'aliases': ['大桥'], 'pos': [2400, 300], 'note': '桥面 y=138。',
                   'ride': '一号线乙终点站，约 500 格。'}],
}


def node(x, y, z, *links):
    return {'Location': (10, {'Pos': (9, (3, [x * 2, y * 2, z * 2])), 'D': (3, 0)}),
            'Normal': (9, (6, [0.0, 1.0, 0.0])),
            'Connections': (9, (10, [{'To': (3, j), 'EdgeData': (10, {})} for j in links]))}


def station(name, x, y, z):
    return {'Name': (8, name), 'BlockEntityPos': (9, (3, [x, y, z])), 'BlockEntityDimension': (3, 0),
            'Assembling': (1, 0), 'Id': (9, (3, [1, 2, 3, 4]))}


def graph(nodes, stations):
    return {'Id': (9, (3, [5, 6, 7, 8])), 'Color': (3, -12032), 'Nodes': (9, (10, nodes)),
            'Points': (10, {'create:station': (9, (10, stations)), 'create:signal': (9, (10, [{}, {}])),
                            'create:observer': (9, (10, []))})}


class RemoteScriptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        line = [node(x, 100, 0, *([i - 1] if i else []) + ([i + 1] if x < 2000 else []))
                for i, x in enumerate(range(0, 2001, 100))]
        other = [node(5000, 100, 5000, 1), node(5000, 100, 5400, 0)]
        train = {'Name': (8, '{"text":"甲号"}'), 'Carriages': (9, (10, [{}, {}])), 'Derailed': (1, 0),
                 'Runtime': (10, {'Schedule': (10, {'Entries': (9, (10, [
                     {'Instruction': (10, {'Id': (8, 'create:destination'), 'Data': (10, {'Text': (8, '甲站')})})},
                     {'Instruction': (10, {'Id': (8, 'create:destination'), 'Data': (10, {'Text': (8, '乙终点站')})})}]))})})}
        saved_data(Path(temp.name) / 'world' / 'data' / 'create_tracks.dat', {
            'DimensionPalette': (9, (10, [{'Id': (8, 'minecraft:overworld')}])),
            'RailGraphs': (9, (10, [
                graph(line, [station('甲站', 0, 101, -3), station('甲站', 0, 101, 3), station('乙终点站', 2000, 101, 0)]),
                graph(other, [station('新站', 5000, 101, 5200)])])),
            'Trains': (9, (10, [train])),
            'SignalBlocks': (9, (10, []))})
        self.data = reader.railway_network(server_for(temp.name), runner=run_local)

    def test_graphs_and_trains_without_positions(self):
        self.assertEqual([], self.data['errors'])
        first, second = self.data['graphs']
        self.assertEqual((21, 2000, 2, 100.0), (first['nodes'], first['track_m'], first['signals'], first['y']))
        self.assertEqual({'name': '甲站', 'pos': [0, 101, -3], 'dim': 'minecraft:overworld'}, first['stations'][0])
        self.assertIn([0, 0], first['points'])
        self.assertEqual(400, second['track_m'])
        self.assertEqual([{'name': '甲号', 'carriages': 2, 'derailed': False, 'stops': ['甲站', '乙终点站'], 'graph': ''}],
                         self.data['trains'])

    def test_reports_from_the_save(self):
        line = ri.report('[怀旧]', self.data, STATIC, line='1号线')
        self.assertIn('一号线 · 测试干线（A 区，2.0 km，2 站，站台高度 y=102）', line)
        self.assertIn('1. 甲站 (0, 0)', line)
        self.assertIn('2. 乙终点站 (2000, 0)', line)
        self.assertIn('公告里有、存档里没找到的车站：丙站', line)
        self.assertIn('沿线巨构：测试大桥（离乙终点站直线约 500 格）', line)
        overview = ri.report('[怀旧]', self.data, STATIC)
        self.assertIn('1 条线', overview)
        self.assertIn('另外还有 1 段没登记的轨道', overview)
        self.assertNotIn('新站', overview)
        self.assertIn('存档里有 1 列列车：甲号（一号线）。', overview)
        self.assertIn('服务器管理组修建', overview)
        place = ri.report('[怀旧]', self.data, STATIC, place='甲')
        self.assertIn('甲站：一号线 · 测试干线，终点站（共 2 站）', place)
        self.assertIn('坐标：站台中心 (0, 0)，站台高度 y=102', place)
        self.assertIn('地面入口在 (5, 9)', place)
        bridge = ri.report('[怀旧]', self.data, STATIC, place='大桥')
        self.assertIn('测试大桥：(2400, 300)', bridge)
        self.assertIn('乘车（公告）：一号线乙终点站，约 500 格。', bridge)
        self.assertIn('最近的车站是乙终点站（一号线）(2000, 0)，直线约 500 格，在西北边', bridge)
        near = ri.report('[怀旧]', self.data, STATIC, near='1000，x，-350')
        self.assertIn('(1000, -350) 附近的铁路', near)
        self.assertIn('最近的轨道：一号线，直线约 350 格，在南边', near)
        far = ri.report('[怀旧]', self.data, STATIC, near='20000 0')
        self.assertIn('2 km 内没有铁路；最近的是', far)
        self.assertIn('坐标要写成', ri.report('[怀旧]', self.data, STATIC, near='附近'))
        self.assertIn('没有叫「蘑菇岛」的车站或巨构', ri.report('[怀旧]', self.data, STATIC, place='蘑菇岛'))
        self.assertIn('没有「七号线」这条线', ri.report('[怀旧]', self.data, STATIC, line='七号线'))

    def test_without_the_save_the_announcement_still_answers(self):
        text = ri.report('[怀旧]', {}, STATIC)
        self.assertIn('存档里的铁路数据暂时读不到', text)
        self.assertIn('甲站 — 乙终点站 — 丙站', text)
        self.assertIn('没有铁路资料', ri.report('[怀旧]', {}, {}))


class AnnouncementTests(unittest.TestCase):
    """Load a synthetic announcement and compare it with paired-platform fixtures."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.announcement = dict(STATIC, lines=STATIC['lines'] + [
            {'number': 2, 'name': '二号线', 'title': '测试支线', 'area': 'B 区', 'length_km': 3.0,
             'platform_y': 102, 'stations': ['丁终点站', '戊站', '己站', '庚终点站']}])
        (self.root / 'railway-fixture.json').write_text(json.dumps(self.announcement), encoding='utf-8')

    def test_resource_and_paired_platform_positions(self):
        static = ri.static_info('fixture', base=self.root)
        self.assertEqual(self.announcement, static)
        self.assertEqual({}, ri.static_info('missing', base=self.root))
        data = {'graphs': [
            {'track_m': 4000, 'signals': 5, 'points': [[0, 0], [2000, 0]], 'stations': [
                {'name': '甲站', 'pos': [-4, 101, -3]}, {'name': '甲站', 'pos': [4, 101, 3]},
                {'name': '乙终点站', 'pos': [1996, 101, -4]}, {'name': '乙终点站', 'pos': [2004, 101, 4]}]},
            {'track_m': 6000, 'signals': 7, 'points': [[5000, 5000], [5000, 6000], [5000, 7000]], 'stations': [
                {'name': '丁终点站', 'pos': [5000, 101, 5000]}, {'name': '戊站', 'pos': [5000, 101, 6000]}]}],
            'trains': []}
        hub = ri.report('[测试]', data, static, place='甲站')
        self.assertIn('甲站：一号线 · 测试干线', hub)
        self.assertIn('站台中心 (0, 0)', hub)
        self.assertIn('地面入口在 (5, 9)', hub)
        landmark = ri.report('[测试]', data, static, place='大桥')
        self.assertIn('最近的车站是乙终点站（一号线）(2000, 0)，直线约 500 格', landmark)
        near = ri.report('[测试]', data, static, near='5300 6000')
        self.assertIn('最近的轨道：二号线，直线约 300 格，在西边', near)
        self.assertIn('戊站（二号线）(5000, 6000)，直线约 300 格，在西边', near)
        self.assertIn('存档里现在没有列车', ri.report('[测试]', data, static))

    def test_a_new_station_takes_its_place_on_the_line(self):
        static = ri.static_info('fixture', base=self.root)
        platforms = {'丁终点站': (0, 0), '戊站': (1000, 0), '己站': (2000, 0),
                     '新增站': (2500, 0), '庚终点站': (3000, 0)}
        data = {'graphs': [{'track_m': 6000, 'signals': 7, 'points': [], 'stations': [
            {'name': name, 'pos': [x, 101, z]} for name, (x, z) in platforms.items()]}], 'trains': []}
        line = ri.report('[测试]', data, static, line='二号线')
        self.assertIn('3. 己站 (2000, 0)\n4. 新增站 (2500, 0)（公告里还没有这个站）\n5. 庚终点站', line)


class WiringTests(unittest.TestCase):
    def test_tool_is_offered_to_everyone(self):
        self.assertIn(s.RAILWAY_INFO, s.SERVER_INFO_TOOLS)
        self.assertIn(s.RAILWAY_INFO, s.TOOLS_MEMBER)
        self.assertIn(s.RAILWAY_INFO, s.TOOLS_ADMIN)
        self.assertIn('railway_info', s.READ_QUERY_TOOL_NAMES)
        self.assertIn('railway_info', sanae_local_ops.INSIGHT_TOOLS)
        self.assertIn('不受这条限制', s.SANAE_OPERATIONAL_POLICY)
        self.assertIn('已配置的公共铁路', s.SANAE_OPERATIONAL_POLICY)
        self.assertIn('用 railway_info 核对', s.SANAE_OPERATIONAL_POLICY)
        self.assertIn('线路公告由部署者维护', s.SANAE_OPERATIONAL_POLICY)
        self.assertIn('不声称自己亲手修建', s.SANAE_OPERATIONAL_POLICY)
        self.assertIn('只应连接允许对外发布的车站、轨道和地标', s.SANAE_OPERATIONAL_POLICY)

    def test_railway_questions_need_the_tool(self):
        for text in ('1000，x，-2000附近有没有你修的路', '合并怀旧服B区铁路有经过蘑菇岛吗', '有没有其他的坐标你修建的铁路图',
                     '计算服务器当前管理员已敷设铁路距离。', '这是几号线？', '甲中央站在哪', '五号线有几个站',
                     '怎么坐车去金门大桥', '怎么去柳京饭店', '给输入铁路表'):
            with self.subTest(text=text):
                self.assertTrue(s._has_server_query_intent(text))
        for text in ('这铁路怎么这么像罗马水渠（', '铁路不好建吧', '修铁路好啊，要致富先修路',
                     '现实生活中，铁路引桥斜率的规范一般是每一千米上升25米。在麦块里，铁路引桥的斜率最好是多少？'):
            with self.subTest(text=text):
                self.assertFalse(s._has_server_query_intent(text))
        profile = s.request_profile('1000，x，-2000附近有没有你修的路', short_reply=True, selected_server={'id': 'legacy'})
        self.assertTrue(profile['read_only_tool_required'])
        self.assertFalse(profile['chat_mode'])

    def test_public_coordinates_are_not_relayed(self):
        result = '[怀旧] 甲站（一号线）(0, 0)，直线约 500 格'
        with mock.patch.object(s, 'ADMIN_GROUP_IDS', frozenset({2105})), \
                mock.patch.object(s, '_execute_tool', return_value=result), \
                mock.patch.object(s, 'ADMIN_NOTIFY_FN', None):
            self.assertEqual(result, s.execute_tool('railway_info', {'near': '1000 -2000'}, True,
                                                    current_user_text='附近有没有铁路', group_id=1001))
            hidden = s.execute_tool('server_world', {'topic': 'machines'}, True,
                                    current_user_text='机器多少', group_id=1001)
        self.assertIn('[坐标已隐藏]', hidden)

    def test_route(self):
        server = {'id': 'legacy', 'prefix': '[怀旧]', 'server_dir': 'mirror', 'remote_ssh_host': 'remote-test'}
        data = {'graphs': [{'track_m': 4000, 'signals': 1, 'points': [[0, 0], [2000, 0]], 'stations': [
            {'name': '甲站', 'pos': [0, 101, 0]}, {'name': '乙终点站', 'pos': [2000, 101, 0]}]}], 'trains': []}
        run = lambda args, srv=server: sanae_local_ops.execute_insight('railway_info', args, {'id': 'legacy'}, False)
        with mock.patch.object(sanae_local_ops.server_registry, 'resolve_server', return_value=server), \
                mock.patch.object(sanae_local_ops.railway_info, 'static_info', return_value=STATIC), \
                mock.patch.object(sanae_local_ops.railway_info, 'network', return_value=data) as net:
            self.assertIn('最近的轨道：一号线', run({'near': '1000 30'}))
            self.assertIn('2. 乙终点站 (2000, 0)', run({'line': '一号线'}))
        self.assertEqual(server, net.call_args.args[0])
        with mock.patch.object(sanae_local_ops.server_registry, 'resolve_server', return_value=server), \
                mock.patch.object(sanae_local_ops.railway_info, 'static_info', return_value=STATIC), \
                mock.patch.object(sanae_local_ops.railway_info, 'network', side_effect=OSError('ssh')):
            self.assertIn('存档里的铁路数据暂时读不到', run({}))


if __name__ == '__main__':
    unittest.main()
