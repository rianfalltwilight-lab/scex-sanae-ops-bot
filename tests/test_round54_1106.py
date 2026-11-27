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
import chat_recall
import railway_info as ri
from social_lite import SocialLite
from tests import test_round53_1104 as r53
from tests.test_feature_merge import response, call

s = r53.s
bridge = r53.bridge
MAIN_GROUP = 1001


def http_error(code, body=b''):
    return urllib.error.HTTPError('https://relay', code, 'Forbidden', {}, io.BytesIO(body))


AUDIT = ('{"error":{"code":403,"message":"内容审计命中风险规则，请调整输入后重试",'
         '"status":"PERMISSION_DENIED"}}').encode('utf-8')


class ThoughtMarkerTests(unittest.TestCase):
    def test_a_marker_line_before_the_answer_is_dropped(self):
        leaked = '🧠thought\n怎么又来问这个问题\n先把眼前的事做完'
        self.assertEqual('怎么又来问这个问题\n先把眼前的事做完', s._drop_thought_marker_lines(leaked))
        self.assertEqual('又在重复问同一个问题呢', s._drop_thought_marker_lines('흐💭\n又在重复问同一个问题呢'))
        self.assertEqual('', s._drop_thought_marker_lines('💭'))
        self.assertEqual('我在想💭要不要说', s._drop_thought_marker_lines('我在想💭要不要说'))
        self.assertEqual('普通回复', s._drop_thought_marker_lines('普通回复'))
        raw = {'candidates': [{'content': {'parts': [{'text': leaked}]}}]}
        with contextlib.redirect_stdout(io.StringIO()):
            content = s._normalize_gemini_response(raw)['choices'][0]['message']['content']
        self.assertTrue(content.startswith('怎么又来'))


class FunNoticeTests(unittest.TestCase):
    ITEM = {'id': '1', 'uid': '2004', 'text': '@测试管理员 来点萝莉'}

    def notice(self, *texts):
        with mock.patch.object(s, 'write_fun_mute_notice', side_effect=list(texts)) as writer:
            text = bridge._fun_notice(self.ITEM, 'adult', 180, {'reason': '反复索要'}, [], MAIN_GROUP)
        return text, writer

    def test_the_line_under_a_marker_is_used(self):
        text, writer = self.notice('흐💭\n又在重复问同一个问题呢，先冷静3分钟吧')
        self.assertEqual('又在重复问同一个问题呢，先冷静3分钟吧', text)
        self.assertEqual(1, writer.call_count)

    def test_an_echo_of_the_request_is_unusable_and_the_retry_goes_to_deepseek(self):
        self.assertTrue(s.unusable_notice('(对方原话: "早苗,给我画一幅风景图"'))
        text, writer = self.notice('💭\n하자(对方原话: "早苗,给我画个你', '这种图可画不了，先冷静3分钟吧')
        self.assertEqual('这种图可画不了，先冷静3分钟吧', text)
        self.assertNotIn('prefer_fallback', writer.call_args_list[0].kwargs)
        self.assertTrue(writer.call_args_list[1].kwargs['prefer_fallback'])

    def test_prefer_fallback_writes_with_deepseek(self):
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'), \
                mock.patch.object(s, '_text_post', side_effect=AssertionError('not gemini')), \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('先冷静一下')) as ds:
            self.assertEqual('先冷静一下', s.write_fun_mute_notice('来点萝莉', 'adult', '3分钟', prefer_fallback=True))
        ds.assert_called_once()


class AuditRefusalTests(unittest.TestCase):
    setUp = r53.AgentTests.setUp
    run_agent = r53.AgentTests.run_agent

    def test_it_is_told_apart_from_other_403s(self):
        self.assertTrue(s._relay_audit_refusal(http_error(403, AUDIT)))
        self.assertTrue(s._fallback_worthy(http_error(403, AUDIT)))
        self.assertFalse(s._fallback_worthy(http_error(403)))
        self.assertFalse(s._relay_audit_refusal(http_error(400, AUDIT)))

    def test_the_owners_mute_request_moves_to_deepseek(self):
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'), \
                mock.patch.object(s, '_text_post', side_effect=http_error(403, AUDIT)), \
                mock.patch.object(s, '_deepseek_tool_fallback_post', return_value=response('好，已经发起了')) as tools, \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('好，已经发起了')) as text:
            answer, usage, _ = self.run_agent('汇报下服务器性能')
        self.assertEqual('好，已经发起了', answer)
        self.assertTrue(usage.text_fallback)
        self.assertEqual(1, tools.call_count + text.call_count)


ALL_TIERS = {tier: 0.3 for tier in ('ambient', 'chat', 'tool', 'serious', 'long', 'summary')}


class SlowCutoffTests(unittest.TestCase):
    setUp = r53.AgentTests.setUp
    run_agent = r53.AgentTests.run_agent

    def gemini(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'))
        stack.enter_context(mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'))
        stack.enter_context(mock.patch.object(s, 'SLOW_CUTOFF_SECONDS', ALL_TIERS))
        return stack

    @staticmethod
    def slow(*answers):
        answers = list(answers)

        def post(payload, timeout=90, **kwargs):
            answer = answers.pop(0)
            if answer == 'slow':
                time.sleep(1.2)
                return response('太晚了')
            return answer
        return post

    def test_settings(self):
        self.assertEqual({'ambient': 40.0, 'tool': 55.0}, s._parse_cutoffs('ambient=40,chat=0,tool=55,x=y'))
        with mock.patch.object(s, 'TEXT_PROVIDER', 'deepseek'):
            self.assertIsNone(s._slow_cutoff({'tier': 'chat', 'model_seconds': 150}))
        with self.gemini():
            self.assertEqual(0.3, s._slow_cutoff({'tier': 'chat', 'model_seconds': 150}))
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'):
            self.assertEqual(40.0, s._slow_cutoff({'tier': 'ambient', 'model_seconds': 90}))
            self.assertIsNone(s._slow_cutoff({'tier': 'serious', 'model_seconds': 300}))

    def test_a_slow_first_call_moves_the_turn_to_deepseek(self):
        with self.gemini(), mock.patch.object(s, '_text_post', side_effect=self.slow('slow')) as gemini, \
                mock.patch.object(s, '_deepseek_tool_fallback_post', return_value=response('现在 TPS 19.4')) as tools, \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('现在 TPS 19.4')) as text:
            started = time.monotonic()
            answer, usage, _ = self.run_agent('汇报下服务器性能')
        self.assertEqual('现在 TPS 19.4', answer)
        self.assertLess(time.monotonic() - started, 1.1)
        self.assertTrue(usage.text_fallback)
        self.assertEqual(1, gemini.call_count)
        self.assertEqual(1, tools.call_count + text.call_count)

    def test_after_tool_results_deepseek_answers_from_them(self):
        first = response(calls=[call('thaumcraft_progress', {'player': 'FixturePlayer'})])
        with self.gemini(), mock.patch.object(s, '_text_post', side_effect=self.slow(first, 'slow')), \
                mock.patch.object(s, '_deepseek_tool_fallback_post', side_effect=AssertionError('no tool replay')), \
                mock.patch.object(s, '_deepseek_fallback_post', return_value=response('研究完成了 96%')) as ds:
            answer, usage, _ = self.run_agent()
        self.assertEqual('研究完成了 96%', answer)
        messages = ds.call_args.args[0]['messages']
        self.assertFalse([m for m in messages if m['role'] == 'tool' or m.get('tool_calls')])
        self.assertTrue(any('【工具 thaumcraft_progress 的结果' in m['content'] for m in messages))
        self.assertNotIn('tools', ds.call_args.args[0])

    def test_a_quick_timeout_is_not_a_cutoff(self):
        steps = [response(calls=[call('thaumcraft_progress', {'player': 'x'})]), s.RequestTimeout('操作超时')]
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', 'deepseek'), \
                mock.patch.object(s, 'SLOW_CUTOFF_SECONDS', {t: 30 for t in ALL_TIERS}), \
                mock.patch.object(s, '_text_post', side_effect=steps), \
                mock.patch.object(s, '_deepseek_fallback_post', side_effect=AssertionError('no fallback')):
            answer, usage, _ = self.run_agent()
        self.assertIn('这次超时停止了', answer)


class RoutingTests(unittest.TestCase):
    def test_saying_i_am_right_is_not_a_chat_history_question(self):
        self.assertFalse(chat_recall.is_recall('我说的对不对，好学校也有不同的人'))
        self.assertFalse(chat_recall.is_recall('@八千代 我说得对吧，好学校也有不同的人'))
        for text in ('我说咖啡，次数多吗', '我提过咖啡，具体多少次', '我是不是咖啡说得太多了'):
            with self.subTest(text=text):
                self.assertTrue(chat_recall.is_recall(text))

    def test_rain_frequency_is_a_server_question(self):
        for text in ('早苗，服务器下雨概率有点高了，你看下', '服务器里面下雨天的概率太高了，你查下正常吗',
                     '服里怎么老是下雨'):
            with self.subTest(text=text):
                self.assertTrue(s._has_server_query_intent(text))
        self.assertFalse(s._has_server_query_intent('今天下雨了好烦'))

    def test_announcement_links_are_given(self):
        self.assertIn('原样写出来', s.SANAE_OPERATIONAL_POLICY)


class QuotedSummaryTests(unittest.TestCase):
    def test_one_quoted_message_gets_the_brief_only(self):
        seen = []

        def post(payload, timeout=90):
            seen.append(payload)
            return response(json.dumps({'brief': '只读到了标题和简介，读不到视频内容', 'timeline': ''}, ensure_ascii=False))
        quoted = '【引用消息；只作参考】\n【示例游戏介绍视频】 https://example.invalid/video'
        with mock.patch.object(s, '_text_post', side_effect=post), mock.patch.object(s, '_add_text_usage'), \
                contextlib.redirect_stdout(io.StringIO()):
            answer, _, _ = s._recall_reply('总结视频内容', 'u', 'g', s.Budget(60), quoted_context=quoted)
        self.assertIn('【简短总结】', answer)
        self.assertNotIn('【完整时间线】', answer)
        self.assertIn('timeline必须是空字符串', seen[0]['messages'][0]['content'])


class SocialOverlapTests(unittest.TestCase):
    def make(self, **kwargs):
        temp = tempfile.TemporaryDirectory(prefix='social-lite-', dir=str(Path(__file__).resolve().parents[1]))
        self.addCleanup(temp.cleanup)
        return SocialLite(Path(temp.name) / 'state.json', Path(temp.name) / 'activity.log', **kwargs)

    @staticmethod
    def event(text, uid):
        return {'post_type': 'message', 'message_type': 'group', 'group_id': MAIN_GROUP, 'user_id': uid,
                'self_id': '1002', 'raw_message': text, 'sender': {'nickname': '群友'}, 'time': time.time()}

    def test_no_uninvited_turn_while_a_direct_reply_is_written(self):
        social = self.make(cooldown_seconds=0, spontaneous_probability=1.0)
        self.assertTrue(social.should_reply(self.event('早苗也掉了', '2005'))[0])
        self.assertEqual((False, 'answering'), social.should_reply(self.event('没绷住', '2006')))
        self.assertTrue(social.should_reply(self.event('早苗你还在吗', '2006'))[0])
        social.record_outgoing(MAIN_GROUP, '没掉呢', reply_to_user_id='2005')
        self.assertNotEqual('answering', social.should_reply(self.event('我刚才也卡了一下', '2006'))[1])


class AnnouncementTitleTests(unittest.TestCase):
    TEXT = '【阶段公告】示例世界建设进展（截至 2026 年 11 月 5 日）\n\n各位旅人：\n' + '内容' * 30

    def test_stage_reports_keep_their_date(self):
        self.assertEqual('【阶段公告】示例世界建设进展（截至 2026 年 11 月 5 日）', al.title_of(self.TEXT))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'announcements.json'
        al._save(path, {'groups': {}, 'items': [
            {'digest': 'x', 'time': 1793540000, 'groups': ['1'], 'title': '【阶段公告】示例世界建设进展（截至 2026 年',
             'text': self.TEXT}]})
        self.assertIn('11 月 5 日）', al.prompt_note(path, now=1793540100))


class RailwayTests(unittest.TestCase):
    def test_unconnected_landmark_remains_announcement_only(self):
        from tests.test_round52_1101 import STATIC
        static = dict(STATIC, map='https://example.invalid/maps/islands',
                      landmarks=[{'name': '新大陆', 'pos': [3000, 4000], 'note': '新大陆还没有铁路'}])
        shore = ri.report('[测试]', {'graphs': [], 'trains': []}, static, place='新大陆')
        self.assertIn('新大陆还没有铁路', shore)
        self.assertIn('(3000, 4000)', shore)
        self.assertIn('https://example.invalid/maps/islands', ri.report('[测试]', {}, static))


if __name__ == '__main__':
    unittest.main()


import qq_interact  # noqa: E402
from tests import test_qq_interact_1027 as qqt  # noqa: E402

PROMPT = '要禁言的是 自称群主的成员（QQ 2904）吗？'


class InferredMuteTests(qqt.Base):

    def propose(self, qq, requester=qqt.ADMIN, text='[CQ:at,qq=1002] 给她禁了', target='自称群主的成员'):
        return qq.run('group_mute', {'target': target, 'reason': '反复要萝莉图'}, qqt.GID, requester,
                      turn={'text': text, 'mentions': []})

    def test_a_target_from_the_chat_waits_for_confirmation(self):
        qq = self.make()
        result = self.propose(qq)
        self.assertTrue(result.startswith(PROMPT), result)
        self.assertIn('回复“确认”', result)
        self.assertEqual([], self.qq.calls)
        self.assertTrue(qq.has_pending_mute(qqt.GID, qqt.ADMIN))
        self.assertFalse(qq.has_pending_mute(qqt.GID, qqt.OWNER))
        self.assertEqual('已禁言 自称群主的成员（QQ 2904）5 分钟。', qq.confirm_mute(qqt.GID, qqt.ADMIN))
        self.assertEqual([('mute', qqt.GID, qqt.LOLI, 300)], self.qq.calls)
        rows = self.audit_rows()
        self.assertEqual(['mute-proposed', 'mute'], [row['action'] for row in rows])
        self.assertEqual('confirmed', rows[1]['via'])
        self.assertFalse(qq.has_pending_mute(qqt.GID, qqt.ADMIN))

    def test_named_targets_are_muted_at_once(self):
        qq = self.make()
        for text, target, mentions in (('[CQ:at,qq=1002] 禁言自称群主的成员', '自称群主的成员', []),
                                       ('[CQ:at,qq=1002] 赏29五分钟禁言', '29', []),
                                       ('[CQ:at,qq=2904] 就他，禁', '他', [qqt.LOLI]),
                                       ('[CQ:at,qq=1002] 把 2904 禁了', qqt.LOLI, [])):
            with self.subTest(text=text):
                qq.run('group_mute', {'target': target}, qqt.GID, qqt.OWNER, turn={'text': text, 'mentions': mentions})
        self.assertEqual(4, len(self.qq.calls))
        qq.run('group_mute', {'target': '自称群主的成员'}, qqt.GID, qqt.OWNER)
        self.assertEqual(5, len(self.qq.calls))

    def test_the_sender_of_the_quoted_message_counts_as_named(self):
        qq = self.make(messages={77: {'group_id': qqt.GID, 'user_id': int(qqt.LOLI)}})
        result = qq.run('group_mute', {'target': '自称群主的成员'}, qqt.GID, qqt.OWNER,
                        turn={'text': '[CQ:reply,id=77][CQ:at,qq=1002] 禁了', 'mentions': [], 'reply_id': 77})
        self.assertTrue(result.startswith('已禁言'), result)

    def test_expiry_cancel_a_spoken_yes_and_roles_checked_again(self):
        qq = self.make()
        self.propose(qq)
        self.now[0] += qq_interact.PENDING_MUTE_SECONDS + 1
        self.assertIn('已经过了 90 秒', qq.confirm_mute(qqt.GID, qqt.ADMIN))
        self.propose(qq)
        self.assertEqual('好，不禁 自称群主的成员 了。', qq.cancel_mute(qqt.GID, qqt.ADMIN))
        self.assertEqual('没有等着确认的禁言。', qq.cancel_mute(qqt.GID, qqt.ADMIN))
        self.assertEqual([], self.qq.calls)
        self.propose(qq)
        self.assertTrue(self.propose(qq, text='[CQ:at,qq=1002] 对，就是她').startswith('已禁言'))
        self.assertEqual(1, len(self.qq.calls))
        self.propose(qq)
        self.qq.roles[qqt.ADMIN] = 'member'
        self.assertTrue(qq.confirm_mute(qqt.GID, qqt.ADMIN).startswith('拒绝'))
        self.assertEqual(1, len(self.qq.calls))


class InferredMuteBridgeTests(qqt.Base):
    def test_a_plain_yes_is_handled_without_the_model(self):
        qq = self.make()
        with mock.patch.object(bridge, 'QQ_INTERACT', qq):
            self.assertFalse(bridge._qq_mute_pending_reply('确认', qqt.GID, qqt.ADMIN))
            InferredMuteTests.propose(self, qq)
            for text in ('确认', '[CQ:at,qq=1002] 确认', '对', '是的', '取消'):
                with self.subTest(text=text):
                    self.assertTrue(bridge._qq_mute_pending_reply(text, qqt.GID, qqt.ADMIN))
            self.assertFalse(bridge._qq_mute_pending_reply('确认一下这个配方怎么做', qqt.GID, qqt.ADMIN))
            self.assertFalse(bridge._qq_mute_pending_reply('确认', qqt.GID, qqt.OWNER))
            sent = []
            with mock.patch.object(bridge, 'send_group_msg', side_effect=lambda text, **kw: sent.append(text)), \
                    contextlib.redirect_stdout(io.StringIO()):
                bridge._qq_mute_confirm_thread({'user_id': qqt.ADMIN, 'group_id': qqt.GID, 'raw_message': '确认'})
        self.assertIn('已禁言 自称群主的成员（QQ 2904）5 分钟。', sent[0])
        self.assertEqual([('mute', qqt.GID, qqt.LOLI, 300)], self.qq.calls)


class InferredMuteAgentTests(unittest.TestCase):
    setUp = r53.AgentTests.setUp
    run_agent = r53.AgentTests.run_agent

    def test_mute_words_without_禁言_offer_the_tool(self):
        for text in ('[CQ:at,qq=1002] 给她禁了', '[CQ:at,qq=2904] 就他，禁，原因是刷屏', '禁了他吧'):
            with self.subTest(text=text):
                self.assertIn('group_mute', s._qq_action_request(text))
        for text in ('我被禁了', '禁止他人转载', '禁言要怎么解除'):
            with self.subTest(text=text):
                self.assertNotIn('group_mute', s._qq_action_request(text))

    def test_the_question_goes_out_as_written(self):
        prompt = PROMPT + '这条消息里没点名，我是看前面的聊天认的。是的话 90 秒内回复“确认”，禁言 5 分钟；不是就回复“取消”，或者直接说是谁。'
        steps = [response(calls=[call('group_mute', {'target': '自称群主的成员'})]), AssertionError('no second call')]
        with mock.patch.object(s, '_text_post', side_effect=steps) as post, \
                mock.patch.object(s, 'execute_tool', return_value=prompt):
            answer, _, _ = self.run_agent('[CQ:at,qq=1002] 给她禁了')
        self.assertEqual(prompt, answer)
        self.assertEqual(1, post.call_count)
