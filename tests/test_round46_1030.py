"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import unittest
from unittest import mock
from tests import test_relay_refusal_1029 as relay
from tests import test_reply_guards as guards
s = guards.s

CALL_TEXT = '[::call:default_api:server_trends{window:"1h"}::]'


class GeminiTests(relay.GeminiCase):
    def test_a_call_written_as_text_is_asked_once_more(self):
        result, calls, _ = self.post(relay.body([{'text': CALL_TEXT}]), relay.body([{'text': '最近 1 小时平均 TPS 19.9'}]))
        self.assertEqual('最近 1 小时平均 TPS 19.9', result['choices'][0]['message']['content'])
        self.assertEqual(2, calls)
        result, calls, _ = self.post(relay.body([{'text': '[::'}]), relay.body([{'text': '[::'}]))
        self.assertIsInstance(result, s.RelayThoughtLeak)
        self.assertEqual(2, calls)

    def test_markup_guard(self):
        for text in (CALL_TEXT, '[::', '  [::call:server_trends{}::]', '好的 [::call:default_api:x{}::]'):
            with self.subTest(text=text):
                self.assertTrue(s._leaked_tool_markup(text))
        for text in ('比例是 1:2', '[怀旧] [在线]', '时间 06:55'):
            with self.subTest(text=text):
                self.assertFalse(s._leaked_tool_markup(text))


class AgentTests(guards.OfflineCase):
    SERVER = {'id': 'legacy', 'prefix': '[怀旧]'}

    @staticmethod
    def tool_reply(name, args):
        return {'choices': [{'message': {'content': '', 'tool_calls': [
            {'id': 'c1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}}],
            'usage': {}}

    def test_after_tool_results_the_turn_answers_from_them(self):
        replies = [self.tool_reply('server_trends', {'window': 'today'}), s.RelayThoughtLeak('x'),
                   guards.model_reply('半夜平均 TPS 18.4，00:15 最低 8')]
        payloads = []

        def post(payload, **kwargs):
            payloads.append(dict(payload))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        with mock.patch.object(s, '_text_post', side_effect=post), \
                mock.patch.object(s, 'execute_tool', return_value='今天平均 TPS 18.4'):
            answer, _usage, _used = s.run_agent('请简述半夜服务器tps情况', 'u', False, 'g',
                                                selected_server=self.SERVER, explicit_server=True)
        self.assertEqual('半夜平均 TPS 18.4，00:15 最低 8', answer)
        self.assertEqual('none', payloads[-1].get('tool_choice'))

    def test_before_any_tool_the_turn_moves_to_deepseek(self):
        with mock.patch.object(s, '_text_post', side_effect=s.RelayThoughtLeak('x')), \
                mock.patch.object(s, '_deepseek_tool_fallback_post',
                                  side_effect=[self.tool_reply('server_trends', {'window': '7d'}),
                                               guards.model_reply('晚上 22 点人最多，平均 7.7 人')]) as fallback, \
                mock.patch.object(s, 'execute_tool', return_value='近 7 天按小时的平均在线'):
            answer, usage, _used = s.run_agent('请简述近一周玩家在线数量时间分布', 'u', False, 'g',
                                               selected_server=self.SERVER, explicit_server=True)
        self.assertEqual('晚上 22 点人最多，平均 7.7 人', answer)
        self.assertTrue(usage.text_fallback)
        self.assertEqual(2, fallback.call_count)



class ReadRequestTests(unittest.TestCase):
    """10-30 replay: "请简述半夜服务器tps情况" ("请" + "半夜") was taken for an order to set the time."""

    def test_questions_with_please_are_not_orders(self):
        for text in ('请简述半夜服务器tps情况', '请简述近一周玩家在线数量时间分布', '请列出半夜玩家在线信息',
                     '帮我统计一下掉落物', '请根据近一周tps分析推荐的同时在线人数'):
            with self.subTest(text=text):
                self.assertFalse(s._has_operation_request(text))
        for text in ('请把时间调成半夜', '帮我清理掉落物', '请给 Alice 64 个钻石', '请设置成白天', '重启一下服务器'):
            with self.subTest(text=text):
                self.assertTrue(s._has_operation_request(text))

    def test_a_members_summary_is_not_replaced(self):
        answer = '凌晨 03:38 服务器重启后已经恢复到 20 TPS，半夜平均 18.4'
        self.assertEqual('', s._fake_operation_reply(answer, '请简述半夜服务器tps情况', '2004', False, False, None))
        self.assertEqual('这个我做不了哦，改服务器的事得管理员来',
                         s._fake_operation_reply('已经帮你把时间调成白天了', '请把时间调成白天', '2004',
                                                 False, False, None))

if __name__ == '__main__':
    unittest.main()
