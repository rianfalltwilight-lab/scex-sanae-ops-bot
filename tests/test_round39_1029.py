"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_yachiyo_runtime as runtime_tests
import qq_files

s, bridge = runtime_tests.s, runtime_tests.bridge
BOT = str(bridge.WIKI_BOT_QQ)
T0 = 1793241500.0


def row(mid, uid, text, at, mention=None, group=1001):
    raw = (f'[CQ:at,qq={mention}] ' if mention else '') + text
    message = ([{'type': 'at', 'data': {'qq': str(mention)}}] if mention else []) + [{'type': 'text', 'data': {'text': text}}]
    return {'message_id': mid, 'user_id': uid, 'time': at, 'raw_message': raw, 'message': message,
            'group_id': group, 'post_type': 'message', 'message_type': 'group', 'self_id': int(BOT)}


ROWS = [
    row(1, 111, '早苗，si的性能占用是正常还是偏高了', T0 - 3, BOT),          # queued 3 s before the restart
    row(2, 222, '列一下当前在线玩家的重连率', T0 - 100, BOT),
    row(3, BOT, '服务器……', T0 - 90, 222),                                 # answered before the restart
    row(4, 333, '!tps', T0 - 50, BOT),                                      # a command, not a question
    row(5, 444, '在吗', T0 - 600, BOT),                                     # too old
    row(6, 555, '早苗在吗', T0 - 80, BOT),
    row(7, 555, '早苗，查下 TPS', T0 - 20, BOT),                            # asked again: only this one
    row(8, 666, '早苗你好', T0 + 5, BOT),                                   # after the start: delivered live
    row(9, 777, '大家好', T0 - 30),                                         # no mention
]


class CatchupTests(unittest.TestCase):
    def test_which_mentions_were_missed(self):
        missed = bridge._missed_mentions(ROWS, T0, BOT)
        self.assertEqual([7, 1], [item['message_id'] for item in missed])

    def test_each_is_replayed_once_through_the_bridge_endpoint(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        posted = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"status":"ok"}'

        def urlopen(request, timeout=10):
            posted.append(json.loads(request.data.decode('utf-8')))
            return Response()
        with mock.patch.object(bridge, 'CATCHUP_PATH', str(Path(temp.name) / 'catchup.json')), \
                mock.patch.object(bridge, 'LLBOT_GROUPS', {1001}), \
                mock.patch.object(bridge, 'DISABLED_GROUPS', set()), \
                mock.patch.object(bridge.QQ_ACTIONS, 'history', return_value={'messages': ROWS}), \
                mock.patch.object(bridge.urllib.request, 'urlopen', side_effect=urlopen):
            bridge._startup_catchup(T0, delay=0)
            bridge._startup_catchup(T0, delay=0)                            # a second restart: nothing again
        self.assertEqual([7, 1], [event['message_id'] for event in posted])
        self.assertEqual('message', posted[0]['post_type'])
        self.assertEqual(1001, posted[0]['group_id'])


class NameTalkTests(unittest.TestCase):
    def discussed(self, rows):
        event = row(20, 999, '东风谷早苗', T0)
        with mock.patch.object(bridge.QQ_ACTIONS, 'history', return_value={'messages': rows + [event]}):
            return bridge._name_discussed(event)

    def test_a_name_inside_someone_elses_sentence(self):
        # 10-29 10:38-10:39 in the 975 group.
        self.assertTrue(self.discussed([row(10, 101, '叫早苗是有什么特殊含义吗', T0 - 61)]))
        self.assertTrue(self.discussed([row(11, 102, '我在想个问题，早苗这配置烧了多少token', T0 - 3)]))
        self.assertTrue(bridge._bare_call('东风谷早苗'))

    def test_calls_and_old_talk_do_not_count(self):
        self.assertFalse(self.discussed([row(10, 101, '早苗，在吗', T0 - 10)]))             # a call, not talk
        self.assertFalse(self.discussed([row(10, 101, '叫早苗是有什么特殊含义吗', T0 - 300)]))
        self.assertFalse(self.discussed([row(10, 101, '早苗好可爱', T0 - 10, BOT)]))       # @ her: a call
        self.assertFalse(self.discussed([]))


class HtmlReportTests(unittest.TestCase):
    def test_html_report_and_request(self):
        built = qq_files.build('report', {'title': '性能可视化', 'format': 'html',
                                          'content': '<!DOCTYPE html><html><body>' + '图表' * 20 + '</body></html>'},
                               None, '', '', T0)
        self.assertTrue(built['name'].endswith('.html'))
        self.assertTrue(s._file_request('你能把上次计算的内容用html可视化呈现吗'))
        self.assertTrue(s._file_request('做成网页发我'))
        self.assertFalse(s._file_request('html 是什么'))


if __name__ == '__main__':
    unittest.main()
