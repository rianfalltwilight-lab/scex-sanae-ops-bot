"""Offline regression with synthetic identities, messages, and server fixtures."""
import socket
import time
import unittest
import urllib.error
from unittest import mock
from tests.test_fusion_integration import FusionCase, bridge, s


class StillWorkingTests(FusionCase):
    PENDING = {'group_id': 1001, 'message_id': 9001, 'user_id': 6202,
               'sender': {'card': 'FixturePlayerB'}, 'raw_message': '[CQ:at,qq=1002] 请分析服务器性能情况'}

    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(bridge, '_AI_PENDING', {}))
        self.delivered = self.stack.enter_context(mock.patch.object(bridge, '_send_social_answer', return_value=True))

    def chat(self, reply, finish_first):
        bridge._ai_pending_start(self.PENDING)
        event = self.event('完了，疑似早苗上游有点宕机的样子')

        def model(*args, **kwargs):
            self.assertIn('请分析服务器性能情况', kwargs['context_reference'])
            if finish_first:
                bridge._ai_pending_done(self.PENDING)       # the answer goes out meanwhile
            return reply
        with mock.patch.object(s, 'sanae_reply', side_effect=model):
            self.handler._social_reply_thread(event, '合成上下文')
        bridge._ai_pending_done(self.PENDING)

    def test_a_still_working_reply_is_dropped_once_the_answer_is_out(self):
        self.chat('没宕机啦，刚才问的服务器性能我还在查着呢，马上就好', finish_first=True)
        self.delivered.assert_not_called()

    def test_it_is_sent_while_the_answer_is_still_coming(self):
        self.chat('没宕机啦，刚才问的服务器性能我还在查着呢，马上就好', finish_first=False)
        self.delivered.assert_called_once()

    def test_other_chat_is_not_held_back(self):
        self.chat('上班摸鱼被抓到就不好了', finish_first=True)
        self.delivered.assert_called_once()

    def test_detector(self):
        self.assertFalse(bridge._still_working_stale(set(), 1001, '还在查着呢'))
        with mock.patch.object(bridge, '_AI_PENDING', {'1001': {'9': {'started': time.time()}}}):
            self.assertFalse(bridge._still_working_stale({'9'}, 1001, '还在查着呢'))
            self.assertTrue(bridge._still_working_stale({'8'}, 1001, '稍等，马上就好'))


def response(text):
    handle = mock.MagicMock()
    handle.__enter__.return_value.read.return_value = text.encode('utf-8')
    return handle


class DeepSeekRetryTests(unittest.TestCase):
    OK = '{"choices": [{"message": {"content": "ok"}}], "usage": {}}'

    def post(self, *outcomes):
        outcomes = list(outcomes)

        def urlopen(request, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return response(outcome)
        with mock.patch.object(s.urllib.request, 'urlopen', side_effect=urlopen) as opened, \
                mock.patch.object(s, '_retry_sleep') as sleep, \
                mock.patch.object(s, '_record_deepseek_usage'):
            try:
                result = s._post('https://api.deepseek.com/chat/completions', 'k', {'model': 'm'})
            except Exception as exc:
                result = exc
        return result, opened.call_count, sleep.call_count

    def test_a_connection_that_never_opened_is_tried_once_more(self):
        for error in (urllib.error.URLError(ConnectionResetError(10054, 'reset')),
                      urllib.error.URLError(OSError('getaddrinfo failed')), ConnectionResetError('reset')):
            with self.subTest(error=repr(error)):
                result, calls, sleeps = self.post(error, self.OK)
                self.assertEqual('ok', result['choices'][0]['message']['content'])
                self.assertEqual((2, 1), (calls, sleeps))
        result, calls, _ = self.post(urllib.error.URLError('down'), urllib.error.URLError('down'))
        self.assertIsInstance(result, urllib.error.URLError)
        self.assertEqual(2, calls)

    def test_timeouts_http_errors_and_budget_limits_are_final(self):
        http = urllib.error.HTTPError('https://api.deepseek.com/x', 503, 'busy', {}, None)
        for error in (http, urllib.error.URLError(socket.timeout('timed out')), TimeoutError('slow'),
                      s.RequestTimeout('budget')):
            with self.subTest(error=repr(error)):
                result, calls, sleeps = self.post(error, self.OK)
                self.assertIs(result, error)
                self.assertEqual((1, 0), (calls, sleeps))
        with mock.patch.object(s, 'remaining_timeout', return_value=5):
            result, calls, _ = self.post(urllib.error.URLError('down'), self.OK)
        self.assertIsInstance(result, urllib.error.URLError)
        self.assertEqual(1, calls)


if __name__ == '__main__':
    unittest.main()
