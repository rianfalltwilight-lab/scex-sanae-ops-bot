"""Offline regression with synthetic identities, messages, and server fixtures."""
import json
import unittest
import urllib.error
from unittest import mock
from tests.test_fusion_integration import FusionCase, bridge, s
import log_reader as lr


class CrashPackageNameTests(unittest.TestCase):
    def test_launcher_exports_are_recognised(self):
        for name in ('错误报告-2026-11-1_4.52.32.zip', '错误报告-2026-10-25_14.47.07.zip',
                     'minecraft-exported-crash-info-2026-11-01T05-00-00.zip', 'minecraft-exported-logs-2026.zip',
                     '崩溃日志.txt', '报错.log', 'crash-2026-11-01_05.00.00-client.txt', 'hs_err_pid42.log'):
            with self.subTest(name=name):
                self.assertTrue(lr.OBVIOUS.search(name))
        for name in ('latest.log', 'UPDATE-URL.txt', '模组清单.csv', '整合包.zip', '截图.zip'):
            with self.subTest(name=name):
                self.assertFalse(lr.OBVIOUS.search(name))


class AutoReadTests(FusionCase):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(bridge, '_RECENT_FILES',
                                                   bridge.collections.defaultdict(lambda: bridge.collections.deque(maxlen=40))))
        self.timers = self.stack.enter_context(mock.patch.object(bridge.threading, 'Timer'))
        self.stack.enter_context(mock.patch.object(bridge, 'BUG_REPORT_GROUPS', frozenset({1001})))

    def post(self, name):
        event = {'post_type': 'message', 'message_type': 'group', 'group_id': 1001, 'user_id': '6205',
                 'message_id': '532334', 'raw_message': '[CQ:file]', 'sender': {'card': 'NaArCr'},
                 'message': [{'type': 'file', 'data': {'file': name, 'file_id': '/pcl1', 'file_size': '6206'}}]}
        bridge._note_log_file(event, 1001, '6205')

    def test_a_pcl_crash_export_is_read_after_the_delay(self):
        self.post('错误报告-2026-11-1_4.52.32.zip')
        self.timers.assert_called_once()
        self.assertEqual('/pcl1', self.timers.call_args.kwargs['args'][1]['file_id'])

    def test_an_ordinary_zip_waits_to_be_asked(self):
        self.post('整合包.zip')
        self.timers.assert_not_called()


class SummaryFallbackTests(unittest.TestCase):
    BATCH = {'prompt': '只输出 JSON', 'messages': [{'source_id': '1', 'text': '今晚开荒'}]}
    OK = {'choices': [{'message': {'content': '{"summaries": []}'}}], 'usage': {'prompt_tokens': 10}}

    def run_summary(self, error, fallback='deepseek'):
        with mock.patch.object(s, 'TEXT_PROVIDER', 'gemini'), mock.patch.object(s, 'TEXT_FALLBACK', fallback), \
                mock.patch.object(s, '_text_post', side_effect=error), \
                mock.patch.object(s, '_post', return_value=self.OK) as post:
            try:
                return s.summarize_conversation_memory(self.BATCH), post
            except Exception as exc:
                return exc, post

    def test_relay_failures_fall_back(self):
        for error in (urllib.error.HTTPError('https://relay/x', 502, 'bad gateway', {}, None),
                      TimeoutError('slow'), s.RequestTimeout('budget'), urllib.error.URLError('reset')):
            with self.subTest(error=repr(error)):
                result, post = self.run_summary(error)
                self.assertEqual('{"summaries": []}', result)
                url, _key, request = post.call_args.args[:3]
                self.assertEqual(s.DEEPSEEK_URL, url)
                self.assertEqual({'type': 'disabled'}, request['thinking'])
                self.assertEqual({'type': 'json_object'}, request['response_format'])
                self.assertFalse([k for k in request if k.startswith('_')])

    def test_without_the_switch_the_error_stays(self):
        result, post = self.run_summary(urllib.error.HTTPError('https://relay/x', 502, 'x', {}, None), fallback='')
        self.assertIsInstance(result, urllib.error.HTTPError)
        post.assert_not_called()



class LogNoiseTests(unittest.TestCase):
    """NaArCr's debug.log: 787 session-server timeouts, each with another uuid, filled the excerpt."""

    def test_errors_that_differ_by_an_id_count_once(self):
        lines = [f'[01Nov2026 04:{i:02d}:00.000] [Thread/ERROR] [x/]: Failed to read from '
                 f'https://sessionserver.mojang.com/session/minecraft/profile/{i:032x}?unsigned=false due to Read timed out'
                 for i in range(30)]
        lines.append('[01Nov2026 04:59:00.000] [Render thread/ERROR] [y/]: Missing or unsupported mandatory dependencies:')
        text = lr.excerpt('debug.log', '\n'.join(lines).encode(), {})
        self.assertIn('共 2 处', text)
        self.assertIn('Missing or unsupported mandatory dependencies', text)

    def test_latest_log_comes_before_debug_log(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('.minecraft/logs/debug.log', 'debug')
            archive.writestr('.minecraft/logs/latest.log', 'latest')
            archive.writestr('hs_err_pid1.log', 'jvm')
        names = [name for name, _ in lr.documents('错误报告.zip', buffer.getvalue())]
        self.assertEqual(['hs_err_pid1.log', '.minecraft/logs/latest.log', '.minecraft/logs/debug.log'], names)

if __name__ == '__main__':
    unittest.main()
