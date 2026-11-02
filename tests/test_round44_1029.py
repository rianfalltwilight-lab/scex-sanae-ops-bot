"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import unittest
from unittest import mock
from tests.test_fusion_integration import FusionCase, bridge, s
from model_display import strip_reply_period


class QuotePrefixTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(bridge, '_GROUP_SEEN', {})
        patcher.start()
        self.addCleanup(patcher.stop)

    def event(self, mid, when=1000.0):
        event = {'group_id': 1001, 'message_id': mid, 'time': when}
        bridge._note_group_message(event)
        return event

    def test_quote_once_the_chat_moved_on(self):
        asked = self.event(-6203)
        self.assertEqual('', bridge._quote_prefix(asked, now=1030))
        self.event(77)                                          # someone else spoke
        self.assertEqual('[CQ:reply,id=-6203]', bridge._quote_prefix(asked, now=1030))
        other_group = {'group_id': 2103, 'message_id': 5, 'time': 1000.0}
        bridge._note_group_message(other_group)
        self.assertEqual('', bridge._quote_prefix(other_group, now=1030))

    def test_an_old_message_is_quoted_and_unknown_events_are_not(self):
        late = self.event(9, when=1000.0)
        self.assertEqual('[CQ:reply,id=9]', bridge._quote_prefix(late, now=1000 + bridge.QUOTE_AFTER_SECONDS + 1))
        self.assertEqual('', bridge._quote_prefix({'group_id': 1, 'message_id': 9}))
        self.assertEqual('', bridge._quote_prefix(dict(late, message_id='abc'), now=5000))

    def test_the_period_rule_sees_through_the_quote(self):
        self.assertEqual('[CQ:reply,id=9][CQ:at,qq=1] 好的', strip_reply_period('[CQ:reply,id=9][CQ:at,qq=1] 好的。'))


class SendTests(unittest.TestCase):
    def response(self, retcode):
        handle = mock.MagicMock()
        handle.__enter__.return_value.read.return_value = json.dumps(
            {'status': 'ok' if not retcode else 'failed', 'retcode': retcode, 'data': {'message_id': 1}}).encode()
        return handle

    def test_a_refused_quote_is_dropped_and_the_answer_still_goes_out(self):
        sent = []

        def urlopen(request, **kwargs):
            sent.append(json.loads(request.data.decode('utf-8'))['message'])
            return self.response(200 if len(sent) == 1 else 0)
        with mock.patch.object(bridge.urllib.request, 'urlopen', side_effect=urlopen), \
                mock.patch.object(bridge, 'REPLY_PERSON', mock.Mock(get=lambda: '')):
            self.assertTrue(bridge.send_group_msg('[CQ:reply,id=123][CQ:at,qq=1] 在呢'))
        self.assertEqual(['[CQ:reply,id=123][CQ:at,qq=1] 在呢', '[CQ:at,qq=1] 在呢'], sent)

    def test_a_lost_receipt_is_not_resent(self):
        with mock.patch.object(bridge.urllib.request, 'urlopen', side_effect=TimeoutError('slow')) as opened:
            self.assertFalse(bridge.send_group_msg('[CQ:reply,id=123][CQ:at,qq=1] 在呢'))
        opened.assert_called_once()

    def test_folded_answers_carry_no_quote_code(self):
        payloads = []

        def urlopen(request, **kwargs):
            payloads.append(json.loads(request.data.decode('utf-8')))
            return self.response(0)
        with mock.patch.object(bridge.urllib.request, 'urlopen', side_effect=urlopen):
            bridge._send_folded_ai_text('[CQ:reply,id=123][CQ:at,qq=1] ' + '长' * 4000, 1001)
        content = payloads[0]['messages'][0]['data']['content']
        self.assertEqual({'type': 'at', 'data': {'qq': '1'}}, content[0])
        self.assertNotIn('CQ:reply', json.dumps(payloads, ensure_ascii=False))


class AnswerTests(FusionCase):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(bridge, '_GROUP_SEEN', {}))

    def answer(self, others):
        event = self.event(f'[CQ:at,qq={bridge.SANAE_QQ}] 服务器卡吗', uid='10001', mid='-6204')
        event['time'] = 1793260000
        bridge._note_group_message(event)
        for index in range(others):
            bridge._note_group_message(self.event('闲聊', uid='10002', mid=str(600 + index)))
        with mock.patch.object(s, 'sanae_reply', return_value='现在 TPS 18.6'), \
                mock.patch.object(bridge.time, 'time', return_value=1793260030):
            self.handler._sanae_reply_thread(event)
        return [call.args[0] for call in self.send.call_args_list]

    def test_the_answer_quotes_the_question_when_others_spoke_in_between(self):
        self.assertEqual(['[CQ:reply,id=-6204][CQ:at,qq=10001] 现在 TPS 18.6'], self.answer(others=2))

    def test_no_quote_right_after_the_question(self):
        self.assertEqual(['[CQ:at,qq=10001] 现在 TPS 18.6'], self.answer(others=0))


class BugJudgeRuleTests(unittest.TestCase):
    def test_questions_about_bugs_are_not_reports(self):
        self.assertIn('只问有没有 bug、是不是 bug、能不能用，自己没说遇到什么现象的提问', s.BUG_JUDGE_SYSTEM)


if __name__ == '__main__':
    unittest.main()
