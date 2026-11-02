"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import unittest
from unittest import mock
from tests import test_reply_guards as guards
import public_errors
from tests import test_qq_interact_1027 as qq_tests
s = guards.s

NOTICE = ("The prompt could not be submitted. The prompt contains sensitive words that violate Google's "
          "[Generative AI Prohibited Use policy](https://policies.google.com/terms/generative-ai/use-policy). "
          "Try rephrasing the prompt. If you think this was an error, "
          "[send feedback](https://ai.google.dev/gemini-api/docs/troubleshooting).")


def body(parts=None, finish=None, **extra):
    candidate = {'content': {'parts': parts or []}}
    if finish:
        candidate['finishReason'] = finish
    return json.dumps(dict({'candidates': [candidate]}, **extra))


def response(text):
    handle = mock.MagicMock()
    handle.__enter__.return_value.read.return_value = text.encode('utf-8')
    return handle


class GeminiCase(unittest.TestCase):
    def post(self, *bodies):
        bodies = list(bodies)
        opener = mock.Mock()
        opener.open.side_effect = lambda request, **kw: response(bodies.pop(0))
        with mock.patch.object(s.urllib.request, 'build_opener', return_value=opener), \
                mock.patch.object(s, 'GEMINI_KEY', 'test-placeholder'), mock.patch.object(s, 'GEMINI_STREAM', False), \
                mock.patch.object(s, '_retry_sleep') as sleep:
            try:
                result = s._gemini_post({'model': 'm', 'messages': [{'role': 'user', 'content': 'x'}]})
            except Exception as exc:
                result = exc
        return result, opener.open.call_count, sleep.call_count


class GeminiPostTests(GeminiCase):
    def test_the_notice_is_raised_not_returned_and_not_retried(self):
        result, calls, sleeps = self.post(body([{'text': NOTICE}]))
        self.assertIsInstance(result, s.UpstreamRefusal)
        self.assertEqual((1, 0), (calls, sleeps))
        self.assertTrue(s._fallback_worthy(result))
        self.assertEqual('模型接口拦下了这次请求', public_errors.public_failure_label(result))

    def test_blocked_prompts_and_safety_stops_count_too(self):
        for text in (body(promptFeedback={'blockReason': 'PROHIBITED_CONTENT'}, candidates=[]),
                     body(finish='SAFETY'), body(finish='PROHIBITED_CONTENT')):
            with self.subTest(text=text):
                self.assertIsInstance(self.post(text)[0], s.UpstreamRefusal)

    def test_ordinary_answers_and_tool_calls_pass(self):
        ok, _calls, _sleeps = self.post(body([{'text': '晚上好呀'}], finish='STOP'))
        self.assertEqual('晚上好呀', ok['choices'][0]['message']['content'])
        call, _calls, _sleeps = self.post(body([{'functionCall': {'name': 'run_rcon', 'args': {'command': 'list'}}}]))
        self.assertEqual('run_rcon', call['choices'][0]['message']['tool_calls'][0]['function']['name'])

    def test_a_passing_mention_is_not_a_refusal(self):
        for text in ('谷歌的 Prohibited Use policy 是管什么的？', 'The prompt 这个词怎么翻译',
                     '它说 contains sensitive words，其实就是撞了敏感词'):
            with self.subTest(text=text):
                self.assertFalse(s.relay_refusal_text(text))
        self.assertTrue(s.relay_refusal_text(NOTICE))
        self.assertTrue(s.relay_refusal_text('  The request cannot be processed right now.'))


class ChatTurnTests(guards.OfflineCase):
    def test_a_refused_chat_turn_is_answered_by_deepseek(self):
        with mock.patch.object(s, '_text_post', side_effect=s.UpstreamRefusal('relay policy refusal')) as primary, \
                mock.patch.object(s, '_post', return_value=guards.model_reply('我在呢，刚才是在帮人传话')) as fallback:
            answer, usage, used = self.chat('早苗怎么乱传话')
        self.assertEqual('我在呢，刚才是在帮人传话', answer)
        self.assertTrue(usage.model_answer)
        self.assertTrue(usage.text_fallback)
        self.assertFalse(used)
        primary.assert_called_once()
        self.assertEqual(s.DEEPSEEK_URL, fallback.call_args.args[0])

    def test_without_the_fallback_the_turn_ends_with_the_usual_line(self):
        with mock.patch.object(s, 'TEXT_FALLBACK', ''), \
                mock.patch.object(s, '_text_post', side_effect=s.UpstreamRefusal('relay policy refusal')), \
                mock.patch.object(s, '_post') as fallback:
            answer, usage, _used = self.chat('早苗怎么乱传话')
        self.assertEqual(s._chat_failure_reply(), answer)
        self.assertFalse(usage.model_answer)
        self.assertEqual('UpstreamRefusal', usage.failure)
        fallback.assert_not_called()

    def test_an_uninvited_social_turn_stays_quiet(self):
        with mock.patch.object(s, 'TEXT_FALLBACK', ''), \
                mock.patch.object(s, '_text_post', side_effect=s.UpstreamRefusal('relay policy refusal')):
            meta = {}
            reply = s.sanae_reply('早苗怎么乱传话', 'u', 'FixtureAdmin', group_id=1001, force=True,
                                  social_only=True, include_usage_footer=False, explicit_interaction=False,
                                  reply_metadata=meta)
        self.assertIsNone(reply)
        self.assertEqual('quiet-failure', meta['outcome'])



# 10-29 15:23 (+8): the whole social reply was the model's English planning.
LEAK = ("⌊Thinking Process:\n\n1.  Analyze the user's message: \"早苗有辅助自我递归学习\".\n"
        "2.  Persona & Guidelines:\n    *   Keep it short.\n3.  Formulate response:\n"
        "    *   Draft 1: 听起来好厉害\n    *   Combine: (Keep it natural).说的这么高级\n其实只是常识啦")


class ThoughtLeakTests(GeminiCase):
    def test_an_open_thinking_block_is_asked_once_more(self):
        result, calls, _sleeps = self.post(body([{'text': LEAK}]), body([{'text': '说得这么高级'}]))
        self.assertEqual('说得这么高级', result['choices'][0]['message']['content'])
        self.assertNotIn('_thought_leak', result)
        self.assertEqual(2, calls)
        result, calls, _sleeps = self.post(body([{'text': LEAK}]), body([{'text': LEAK}]))
        self.assertIsInstance(result, s.RelayThoughtLeak)
        self.assertEqual(2, calls)
        self.assertTrue(s._fallback_worthy(result))
        self.assertEqual('模型回答格式出错', public_errors.public_failure_label(result))

    def test_a_closed_block_keeps_the_answer_after_it(self):
        result, calls, _sleeps = self.post(body([{'text': '⌊Thinking: plan it⌋好呀'}]))
        self.assertEqual(('好呀', 1), (result['choices'][0]['message']['content'], calls))
        self.assertEqual(('我觉得 Thinking: 是个词', False), s._split_thought_lead('我觉得 Thinking: 是个词'))

    def test_any_provider_reply_starting_with_thinking_is_blocked(self):
        self.assertTrue(s._leaked_tool_markup(LEAK))
        self.assertTrue(s._leaked_tool_markup('**Thinking Process:** plan'))
        self.assertFalse(s._leaked_tool_markup('它的 Thinking Process 写得不错'))


class ThoughtLeakChatTests(guards.OfflineCase):
    def test_a_leaked_chat_turn_is_answered_by_deepseek(self):
        with mock.patch.object(s, '_text_post', side_effect=s.RelayThoughtLeak('x')), \
                mock.patch.object(s, '_post', return_value=guards.model_reply('说得这么高级')):
            answer, usage, _used = self.chat('早苗有辅助自我递归学习')
        self.assertEqual('说得这么高级', answer)
        self.assertTrue(usage.text_fallback)


class MuteSlangTests(unittest.TestCase):
    def test_group_slang_asks_for_the_mute_tool(self):
        for text, quote in (('这不杀？', True), ('杀。', True), ('封了吧', True), ('给他封五分钟', False),
                            ('封10分钟', False), ('关他五分钟', False)):
            with self.subTest(text=text):
                self.assertIn('group_mute', s._qq_action_request(text, quote))
        for text, quote in (('杀了那只末影龙', False), ('这不杀？', False), ('封装五分钟', False),
                            ('服务器几点关', False), ('杀怪掉什么', True)):
            with self.subTest(text=text):
                self.assertNotIn('group_mute', s._qq_action_request(text, quote))

    def test_spoken_only_mutes_are_caught(self):
        for text in ('[~2]安排上了，先让他冷静五分钟', '这回真封上五分钟了', '已经让他闭嘴了'):
            with self.subTest(text=text):
                self.assertTrue(s._claims_unexecuted_mute(text, 1001))
        for text in ('要是再闹我可要让你冷静五分钟', '安排上了，明天带你去看海', '让他冷静一下也好'):
            with self.subTest(text=text):
                self.assertFalse(s._claims_unexecuted_mute(text, 1001))
        with mock.patch.object(s, 'RECENT_MUTE_FN', lambda gid: True):
            self.assertFalse(s._claims_unexecuted_mute('这回真封上五分钟了', 1001))


class MuteTargetTests(qq_tests.Base):
    """A numeric card can be another member's full QQ number."""
    CARDED = '63030'
    TARGET = '29040'

    def make_group(self, messages=None):
        members = qq_tests.MEMBERS + [{'user_id': int(self.TARGET), 'card': 'NumericTarget'},
                                      {'user_id': int(self.CARDED), 'card': self.TARGET}]
        roles = dict(qq_tests.ROLES, **{self.CARDED: 'member', self.TARGET: 'member'})
        return self.make(members=members, roles=roles, messages=messages or {})

    def test_the_quoted_sender_is_the_target(self):
        qq = self.make_group({777: {'group_id': qq_tests.GID, 'user_id': int(self.CARDED), 'raw_message': '来点萝莉'}})
        for target in ('被引用的人', '他', ''):
            with self.subTest(target=target):
                self.qq.calls.clear()
                result = qq.run('group_mute', {'target': target}, qq_tests.GID, qq_tests.OWNER, {'reply_id': 777})
                self.assertIn(f'QQ {self.CARDED}', result)
                self.assertIn(('mute', qq_tests.GID, self.CARDED, 300), self.qq.calls)
        self.qq.calls.clear()
        self.assertIn('引用那条消息', qq.run('group_mute', {'target': '被引用的人'}, qq_tests.GID, qq_tests.OWNER, {}))
        self.assertFalse([c for c in self.qq.calls if c[0] == 'mute'])

    def test_a_card_that_looks_like_a_qq_number_is_asked_about(self):
        qq = self.make_group()
        result = qq.run('group_mute', {'target': self.TARGET}, qq_tests.GID, qq_tests.OWNER)
        self.assertIn(f'QQ {self.CARDED}', result)
        self.assertIn('说清楚是哪一个', result)
        self.assertFalse([c for c in self.qq.calls if c[0] == 'mute'])
        result = qq.run('group_mute', {'target': f'QQ {self.CARDED}'}, qq_tests.GID, qq_tests.OWNER)
        self.assertEqual([('mute', qq_tests.GID, self.CARDED, 300)], [c for c in self.qq.calls if c[0] == 'mute'])
        # The plain QQ case from 10-27 is unchanged.
        self.qq.calls.clear()
        qq.run('group_mute', {'target': f'QQ {self.TARGET}'}, qq_tests.GID, qq_tests.OWNER)
        self.assertEqual([('mute', qq_tests.GID, self.TARGET, 300)], [c for c in self.qq.calls if c[0] == 'mute'])

    def test_a_card_of_digits_with_no_such_qq_in_the_group_names_its_holder(self):
        members = qq_tests.MEMBERS + [{'user_id': int(self.CARDED), 'card': '1234567'}]
        qq = self.make(members=members, roles=dict(qq_tests.ROLES, **{self.CARDED: 'member'}))
        qq.run('group_mute', {'target': '1234567'}, qq_tests.GID, qq_tests.OWNER)
        self.assertEqual([('mute', qq_tests.GID, self.CARDED, 300)], [c for c in self.qq.calls if c[0] == 'mute'])

if __name__ == '__main__':
    unittest.main()
