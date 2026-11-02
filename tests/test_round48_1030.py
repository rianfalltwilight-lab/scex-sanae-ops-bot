"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from tests import test_reply_guards as guards
from tests import test_yachiyo_runtime as runtime_tests
import bug_reports
s = guards.s


class LedgerSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ledger = bug_reports.BugLedger(Path(temp.name) / 'bugs.json', clock=lambda: 1793300000)
        for title, summary, mod, text in (
                ('过载控制器红温', '断电后过载控制器还是红温，TPS 低', 'ae2lt', '控制器红温了'),
                ('联机用双截棍打人崩端', '一打人客户端就崩', 'slashblade', '我联机用双截棍一打人就崩端'),
                ('花花显示成鸡', '贴图错误', '', '这花花怎么是鸡的模样')):
            self.ledger.record({'title': title, 'summary': summary, 'mod': mod, 'category': 'function'},
                               [{'message_id': title, 'uid': '1', 'name': '奈奈', 'time': '10-30 12:00', 'text': text}],
                               1001)
        self.ledger.set_status(2, 'resolved', '2002', '更新到 2.1.10')

    def test_search(self):
        text = self.ledger.format_search('过载 线缆')
        self.assertIn('#1 [ae2lt]过载控制器红温', text)
        self.assertNotIn('双截棍', text)
        self.assertIn('没有', self.ledger.format_search('双截棍'))                  # resolved, not open
        resolved = self.ledger.format_search('双截棍', status='resolved')
        self.assertIn('【已解决】#2', resolved)
        self.assertIn('处理说明：更新到 2.1.10', resolved)
        self.assertIn('#3 花花显示成鸡', self.ledger.format_search('', status='all'))
        self.assertIn('#2', self.ledger.format_search('', mod='slashblade', status='all'))
        self.assertNotIn('奈奈：', self.ledger.format_search('', status='all'))   # no raw quotes

    def test_tool(self):
        with mock.patch.object(s, 'BUG_LEDGER', self.ledger):
            result = s.execute_tool('bug_reports', {'query': '控制器'}, False, group_id=1001)
        self.assertIn('#1 [ae2lt]过载控制器红温', result)
        with mock.patch.object(s, 'BUG_LEDGER', None):
            self.assertEqual('问题反馈账本现在没开。', s.execute_tool('bug_reports', {}, False, group_id=1001))
        self.assertIn('bug_reports', s.READ_QUERY_TOOL_NAMES)
        self.assertIn('bug_reports', [t['function']['name'] for t in s.TOOLS_MEMBER])

    def test_routing(self):
        for text in ('有无记录服务器闪电科技的过载线缆和过载控制器存在问题的反馈？', '有没有人反馈过双截棍崩端',
                     '这个bug记下了吗', '最近有哪些bug记录'):
            self.assertTrue(s._has_server_query_intent(text), text)
        for text in ('你记下了吗', '今晚吃什么'):
            self.assertFalse(s._has_server_query_intent(text), text)


class StrayScriptTests(unittest.TestCase):
    def test_a_stray_fragment_is_removed(self):
        self.assertEqual('才没宕机呢\n刚才问 TPS 那个我还在查，马上就好啦',
                         s._strip_stray_script('่วง\n才没宕机呢\n刚才问 TPS 那个我还在查，马上就好啦', '早苗宕机了'))
        self.assertEqual('好的呀', s._strip_stray_script('好的ครับ呀', '在吗'))

    def test_asked_for_languages_are_kept(self):
        self.assertEqual('泰语的你好是 สวัสดี', s._strip_stray_script('泰语的你好是 สวัสดี', '泰语的你好怎么说'))
        self.assertEqual('สวัสดี', s._strip_stray_script('สวัสดี', 'hi'))                 # no Chinese at all

    def test_in_an_answer(self):
        with mock.patch.object(s, 'RECENT_MUTE_FN', None), mock.patch.object(s.SHARED_KNOWLEDGE, 'context', return_value=''), \
                mock.patch.object(s, '_text_post', return_value=guards.model_reply('่วง\n才没宕机呢')):
            answer, _usage, _used = s.run_agent('好家伙给早苗问宕机了', 'u', False, 'g', social_only=True)
        self.assertEqual('才没宕机呢', answer)


class QuotedPictureTests(guards.OfflineCase):
    SERVER = {'id': 'legacy', 'prefix': '[怀旧]'}

    @staticmethod
    def tool_reply(name, args):
        return {'choices': [{'message': {'content': '', 'tool_calls': [
            {'id': 'c1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}}],
            'usage': {}}

    def test_an_essence_request_on_a_quoted_picture_uses_the_tool(self):
        replies = [self.tool_reply('set_essence', {}), guards.model_reply('设好精华了')]
        offered = []

        def post(payload, **kwargs):
            offered.append({t['function']['name'] for t in payload.get('tools') or []})
            return replies.pop(0)
        with mock.patch.object(s, '_vision_reply', side_effect=AssertionError('picture-only path')), \
                mock.patch.object(s, '_text_post', side_effect=post), \
                mock.patch.object(s, 'execute_tool', return_value='已设为精华消息。') as tool:
            answer, _usage, used = s.run_agent('把这句话设置为精华', '2002', True, 1001,
                                               image_url='https://cdn.example/map.png',
                                               context_reference='\n【引用消息；只作参考】\n【测试服恢复开放公告】…',
                                               selected_server=self.SERVER)
        self.assertEqual('设好精华了', answer)
        self.assertIn('set_essence', offered[0])
        self.assertEqual('set_essence', tool.call_args.args[0])

    def test_a_plain_picture_question_still_uses_vision(self):
        with mock.patch.object(s, '_vision_reply', return_value=('图里是同步脚本失败', {})) as vision:
            answer, _usage, _used = s.run_agent('这张图是什么', 'u', False, 1001,
                                                image_url='https://cdn.example/a.png')
        self.assertEqual('图里是同步脚本失败', answer)
        vision.assert_called_once()

    def test_analysing_a_quoted_screenshot_looks_at_it(self):
        captured = {}

        def fake_agent(text, user_id, privileged, group_id, interim_cb=None, image_url=None, **kwargs):
            captured.update(image_url=image_url)
            return '同步脚本下载 DLC 超时', mock.Mock(footer=lambda: ''), False
        raw = '[CQ:reply,id=123][CQ:at,qq=1002] @FixtureMember 分析该玩家更新器的问题原因'
        with mock.patch.object(s, '_fetch_reply_raw', return_value='[CQ:image,file=x.png,url=https://cdn.example/q.png]'), \
                mock.patch.object(s, '_recall_reply', side_effect=AssertionError('not a chat summary')), \
                mock.patch.object(s, '_explicit_interaction_ok', return_value=True), \
                mock.patch.object(s, '_member_cooldown_ok', return_value=True), \
                mock.patch.object(s, 'run_agent', side_effect=fake_agent):
            out = s.sanae_reply(raw, 'u48', privileged=False, force=True, explicit_interaction=True)
        self.assertEqual('同步脚本下载 DLC 超时', out)
        self.assertEqual('https://cdn.example/q.png', captured['image_url'])


if __name__ == '__main__':
    unittest.main()
