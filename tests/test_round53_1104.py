"""Offline regressions with synthetic messages, identities and server fixtures."""
import contextlib
import io
import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import announcement_log as al
import fun_mute
import qq_interact
import railway_info as ri
from tests import test_fun_mute_scenes as fm
from tests.test_feature_merge import response, call
from tests import test_yachiyo_runtime as runtime_tests

s = runtime_tests.s
bridge = fm.bridge


def row(seq, text, me=True, stamp=None):
    return {'message_seq': seq, 'time': stamp or 1793540000 + seq, 'text': text,
            'nickname': '八千代（八千代本人：这是你自己之前发的消息）' if me else '群友'}


OPEN = ('【怀旧服已开放｜示例群岛 新大陆到来】\n新大陆已经接入怀旧服主世界，现在可以上线探索了！想先看看海岸，'
        '可以把主世界 X=1200、Z=-2400 标在地图上。')
MAP = ('【新大陆正式开放公告】\n3. 在线 3D 地形预览：\nhttps://example.invalid/maps/islands\n'
       '二、当前游玩说明 1. 正常游玩：各项迁移与配置均已就绪。')


class FixedNoticeTests(fm.BridgeApplyTests):

    def test_a_writer_timeout_still_mutes_with_a_fixed_line(self):
        self.notice.side_effect = TimeoutError('slow')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.apply(seconds=180)
        self.actions.mute.assert_called_once_with(fm.GID, fm.MEMBER, 180)
        self.assertEqual('这种图我这儿可没有，先冷静3分钟吧', self.send.call_args.args[0])
        self.assertIn('notice-failed=TimeoutError; using the fixed line', out.getvalue())

    def test_an_unusable_line_still_drops_the_mute(self):
        self.notice.return_value = '[SILENT]'
        self.apply()
        self.actions.mute.assert_not_called()


for _name in [n for n in dir(fm.BridgeApplyTests) if n.startswith('test_')]:
    setattr(FixedNoticeTests, _name, None)


class NoticeWriterTests(unittest.TestCase):
    def test_gemini_timeout_goes_to_deepseek(self):
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'), \
                mock.patch.object(s, '_text_post', side_effect=TimeoutError('slow')), \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('先冷静一下')) as ds, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual('先冷静一下', s.write_fun_mute_notice('来点萝莉', 'adult', '3分钟'))
        ds.assert_called_once()

    def test_fixed_lines_cover_every_scene(self):
        for scene in s.FUN_MUTE_SCENES:
            with self.subTest(scene=scene):
                self.assertIn('5分钟', fun_mute.fixed_notice(scene, 300))
        self.assertEqual('先安静1小时吧', fun_mute.fixed_notice('unknown', 3600))


class AnnouncementLogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'announcements.json'

    def pages(self, group_rows):
        calls = []

        def read_page(group, before):
            calls.append((group, before))
            rows = [r for r in group_rows[group] if before is None or r['message_seq'] < before]
            rows = rows[-2:]
            return rows, (min(r['message_seq'] for r in rows) if rows else None)
        return read_page, calls

    def test_her_posts_are_kept_once_and_monitor_lines_are_not(self):
        rows = {1: [row(1, '[怀旧]【卡顿提醒】最近 20 分钟平均 TPS 13.8，低于 14，最耗时的维度：Overworld 87 ms/tick'),
                    row(2, OPEN), row(3, '【新大陆】这是群友模仿的一段长长的文字，不是她的号发的，所以不算', me=False),
                    row(4, '@群友 好的'), row(5, MAP)],
                2: [row(2, OPEN)]}
        read_page, calls = self.pages(rows)
        self.assertEqual(2, al.refresh(read_page, [1, 2], self.path, now=1793540100))
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(['【怀旧服已开放｜示例群岛 新大陆到来】', '【新大陆正式开放公告】'], [i['title'] for i in data['items']])
        self.assertEqual(['1', '2'], data['items'][0]['groups'])
        self.assertEqual({'1': 5, '2': 2}, data['groups'])
        rows[1].append(row(6, '【示例服维护预告｜2.27.56】约 3 分钟后保存世界并重启。请结束交易、离开机器界面并安全下线。'))
        calls.clear()
        self.assertEqual(1, al.refresh(read_page, [1], self.path, now=1793540100))
        self.assertEqual([(1, None)], calls)

    def test_report_and_prompt_note(self):
        al.merge(data := {'groups': {}, 'items': []}, 1, [row(2, OPEN), row(5, MAP)], now=1793540100)
        al._save(self.path, data)
        found = al.report('新大陆', self.path, now=1793540100)
        self.assertIn('https://example.invalid/maps/islands', found)
        self.assertIn('提到“新大陆”的 2 条', found)
        self.assertIn('没有提到“火箭”', al.report('火箭', self.path, now=1793540100))
        note = al.prompt_note(self.path, now=1793540100)
        self.assertIn('【新大陆正式开放公告】', note)
        self.assertTrue(note.index('【新大陆正式开放公告】') < note.index('【怀旧服已开放'))
        self.assertEqual('', al.prompt_note(self.path, now=1793540100 + 8 * 86400))
        self.assertIn('还没有记下', al.report('', Path(self.path.parent) / 'none.json'))

    def test_group_info_topic_and_the_prompt(self):
        al.merge(data := {'groups': {}, 'items': []}, 1, [row(2, OPEN)], now=time.time())
        data['items'][0]['time'] = time.time() - 60
        al._save(self.path, data)
        with mock.patch.object(qq_interact, 'ANNOUNCEMENTS_PATH', self.path), \
                mock.patch.object(s, 'ANNOUNCEMENTS_PATH', self.path):
            self.assertIn('X=1200', qq_interact.QQInteract.group_info(None, 1, 'announcements', '新大陆'))
            self.assertIn('示例群岛 新大陆到来', s._announcement_note())
        self.assertIn('announcements', s.GROUP_INFO['function']['parameters']['properties']['topic']['enum'])
        self.assertIn('topic=announcements', s.SANAE_OPERATIONAL_POLICY)
        with mock.patch.dict('os.environ', {'SCE_BOT_TEST_MODE': '1'}):
            self.assertEqual('', s._announcement_note())


class IntentTests(unittest.TestCase):
    def test_announcement_questions_offer_group_info(self):
        for text in ('早苗 怀旧在线地图网址是多少', '新大陆在哪', '新大陆怎么去', '维护什么时候结束', '这次更新了什么',
                     '从养老服迁移过来的建筑有哪些', '最近的公告说了什么'):
            with self.subTest(text=text):
                self.assertIn('group_info', s._qq_action_request(text))
        for text in ('帮忙拟个新大陆的公告', '新大陆好漂亮'):
            with self.subTest(text=text):
                self.assertNotIn('group_info', s._qq_action_request(text))

    def test_the_server_railway_is_not_a_generic_explanation(self):
        self.assertFalse(s._generic_hypothetical('向我解释一下服务器内的铁路系统'))
        self.assertFalse(s._generic_hypothetical('解释一下新大陆是怎么来的'))
        self.assertTrue(s._generic_hypothetical('解释一下红石比较器的原理'))

    def test_telling_the_players(self):
        self.assertTrue(s._broadcast_request('和服务器玩家说一下'))
        self.assertTrue(s._broadcast_request('跟服里的人说一声马上重启'))
        self.assertFalse(s._broadcast_request('早苗跟大家说一下你能做什么'))
        self.assertFalse(s._broadcast_request('他和服务器玩家说了什么'))

    def test_a_chinese_thinking_lead_is_a_leak(self):
        leaked = ('思考过程：\n1. 用户提供了一张图，问相当于多少钻石。\n2. 查到的信息：钻石现价 10 币。\n'
                  '整理语言，保持八千代自然认真的语气。你图里的储罐现在有 12 B')
        self.assertEqual(('', True), s._split_thought_lead(leaked))
        self.assertEqual(('思路清晰的话一条线就够了', False), s._split_thought_lead('思路清晰的话一条线就够了'))


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for name in ('_no_tool_explanation', '_generic_hypothetical', '_has_server_query_intent',
                     '_has_console_command_intent', '_has_confirmation_intent', '_has_cancellation_intent',
                     '_has_mutation_intent', '_has_config_write_intent', '_has_group_file_download_intent'):
            self.stack.enter_context(mock.patch.object(s, name, return_value=False))
        self.history = self.stack.enter_context(mock.patch.object(s, '_get_history', return_value=[]))
        self.stack.enter_context(mock.patch.object(s, '_set_history'))
        self.stack.enter_context(mock.patch.object(s, '_add_text_usage'))
        self.stack.enter_context(mock.patch.object(s.SHARED_KNOWLEDGE, 'context', return_value=''))
        self.tool = self.stack.enter_context(mock.patch.object(s, 'execute_tool', return_value='fixture result'))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def run_agent(self, text='查询2904的神秘时代研究进度'):
        return s.run_agent(text, 'fixture-user', True, 'fixture-group', selected_server={'id': 'legacy'},
                           explicit_server=True)

    def test_a_lookup_that_times_out_says_nothing_was_changed(self):
        steps = [response(calls=[call('thaumcraft_progress', {'player': 'x'})]), s.RequestTimeout('操作超时，结果未知；不自动重复执行')]
        with mock.patch.object(s, '_text_post', side_effect=steps):
            answer, usage, used = self.run_agent()
        self.assertIn('这次超时停止了，没能答完（已经查了 1 项，没有改动任何东西）', answer)
        self.assertNotIn('结果未知', answer)
        self.assertEqual('timeout', usage.failure)

    def test_a_400_is_asked_again_without_the_earlier_turns(self):
        self.history.return_value = [{'role': 'user', 'content': '早前的问题'}, {'role': 'assistant', 'content': '早前的回答'}]
        seen = []

        def post(payload, timeout=90, **kwargs):
            seen.append([m.get('content') for m in payload['messages']])
            if len(seen) == 1:
                raise urllib.error.HTTPError('https://relay', 400, 'Bad Request', {},
                                             io.BytesIO(b'{"error": {"message": "turn order"}}'))
            return response('这次答上了')
        with mock.patch.object(s, '_text_post', side_effect=post):
            answer, _, _ = self.run_agent('汇报下服务器性能')
        self.assertEqual('这次答上了', answer)
        self.assertIn('早前的问题', seen[0])
        self.assertNotIn('早前的问题', seen[1])
        self.assertEqual(2, len(seen))

    def test_a_region_refusal_keeps_the_turns_and_moves_to_deepseek(self):
        self.history.return_value = [{'role': 'user', 'content': '早前的问题'}, {'role': 'assistant', 'content': '早前的回答'}]
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'), \
                mock.patch.object(s, '_text_post', side_effect=region_400()) as gemini, \
                mock.patch.object(s, '_deepseek_tool_fallback_post', return_value=response('五号线 6 站')) as ds_tools, \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('五号线 6 站')) as ds_text:
            answer, usage, _ = self.run_agent('五号线和六号线的车站都在哪')
        self.assertEqual('五号线 6 站', answer)
        self.assertTrue(usage.text_fallback)
        self.assertEqual(1, gemini.call_count)
        ds = ds_tools if ds_tools.called else ds_text
        self.assertEqual(1, ds.call_count)
        self.assertIn('早前的问题', [m.get('content') for m in ds.call_args.args[0]['messages']])


def region_400():
    body = (b'{"error":{"code":400,"message":"User location is not supported for the API use.",'
            b'"status":"FAILED_PRECONDITION"}}')
    return urllib.error.HTTPError('https://relay', 400, 'Bad Request', {}, io.BytesIO(body))


class RegionRefusalTests(unittest.TestCase):
    def test_it_is_told_apart_from_other_400s(self):
        self.assertTrue(s._region_blocked(region_400()))
        self.assertTrue(s._fallback_worthy(region_400()))
        other = urllib.error.HTTPError('https://relay', 400, 'Bad Request', {}, io.BytesIO(b'{"error":"turn order"}'))
        self.assertFalse(s._region_blocked(other))
        self.assertFalse(s._fallback_worthy(other))

    def test_gemini_asks_once_more(self):
        ok = json.dumps({'candidates': [{'content': {'parts': [{'text': '答上了'}]}}]}).encode('utf-8')
        for outcomes, expected in (([region_400(), ok], '答上了'), ([region_400(), region_400(), ok], None)):
            with self.subTest(refusals=len(outcomes) - 1):
                outcomes, waits, urls = list(outcomes), [], []

                def open_(request, **kwargs):
                    urls.append(request.full_url)
                    outcome = outcomes.pop(0)
                    if isinstance(outcome, Exception):
                        raise outcome
                    handle = mock.MagicMock()
                    handle.__enter__.return_value.read.return_value = outcome
                    return handle
                opener = mock.Mock()
                opener.open.side_effect = open_
                with mock.patch.object(s.urllib.request, 'build_opener', return_value=opener), \
                        mock.patch.object(s, 'GEMINI_KEY', 'test-placeholder'), mock.patch.object(s, 'GEMINI_STREAM', False), \
                        mock.patch.object(s, 'GEMINI_RETRIES', 2), mock.patch.object(s, '_retry_sleep', side_effect=waits.append), \
                        contextlib.redirect_stdout(io.StringIO()):
                    try:
                        result = s._gemini_post({'model': 'm', 'messages': [{'role': 'user', 'content': 'x'}]})
                    except urllib.error.HTTPError as exc:
                        result = exc
                if expected:
                    self.assertEqual(expected, result['choices'][0]['message']['content'])
                else:
                    self.assertTrue(s._region_blocked(result))
                    self.assertEqual(2, len(urls))
                self.assertEqual([1.0], waits)


class RailwayResourceTests(unittest.TestCase):
    def test_players_own_tracks_are_counted_not_shown(self):
        from tests.test_round52_1101 import STATIC
        data = {'graphs': [
            {'track_m': 4000, 'signals': 4, 'points': [[0, 0]], 'stations': [
                {'name': '甲站', 'pos': [0, 100, 0]}, {'name': '乙终点站', 'pos': [2000, 100, 0]}]},
            {'track_m': 900, 'signals': 0, 'points': [[64, 0]], 'stations': [
                {'name': '私人测试站', 'pos': [64, 70, 0]}]}], 'trains': []}
        overview = ri.report('[测试]', data, STATIC)
        self.assertIn('1 条线', overview)
        self.assertIn('另外还有 1 段没登记的轨道，共约 0.5 km', overview)
        self.assertNotIn('私人测试站', overview)
        near = ri.report('[测试]', data, STATIC, near='64 0')
        self.assertIn('最近的轨道：一号线，直线约 64 格', near)
        self.assertNotIn('私人测试站', near)
        self.assertIn('没有叫「私人测试站」', ri.report('[测试]', data, STATIC, place='私人测试站'))

    def test_all_registered_lines_are_returned_in_one_call(self):
        static = {'name': '测试铁路', 'lines': [
            {'number': n, 'name': f'测试{n}号线', 'length_km': 2, 'stations': [f'站点{n}']}
            for n in range(1, 8)]}
        everything = ri.report('[测试]', {}, static, line='全部')
        for n in range(1, 8):
            self.assertIn(f'测试{n}号线', everything)


if __name__ == '__main__':
    unittest.main()
