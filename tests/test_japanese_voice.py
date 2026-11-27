"""Japanese speech policy, bounded audio, real bridge routing with network mocked."""
import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import wave

from japanese_voice import JapaneseVoice, TTS_URL, validate_japanese, wants_voice
from tests.test_fusion_integration import FusionCase, bridge, s

JA = '口だけは達者なんだから。先にご飯を食べてきなよ。'
ZH = '嘴倒是挺硬，先去吃饭吧'


class VoicePolicyTests(unittest.TestCase):
    def test_explicit_request_and_opt_out(self):
        for text in ('用语音说晚安', '来条语音', '想听你的语音', '用日语说早上好', '语音回复我'):
            self.assertTrue(wants_voice(text), text)
        for text in ('你有语音功能吗', '不要发语音', '只发文字', '别用语音说', '语音关掉'):
            self.assertFalse(wants_voice(text), text)

    def test_disabled_unsupported_group_long_code_and_opt_out_never_reserve(self):
        voice = JapaneseVoice(enabled=True, groups=['1'], rng=lambda: 0)
        for group, request, body in [('2', '来条语音', ZH), ('1', '只发文字', ZH),
                                      ('1', '来条语音', '长' * 161),
                                      ('1', '来条语音', '```python\nprint(1)```'),
                                      ('1', '来条语音', '看这里 https://example.com')]:
            with voice.reserve(group, request, body) as ticket:
                self.assertIsNone(ticket)
        voice.enabled = False
        with voice.reserve('1', '来条语音', ZH) as ticket:
            self.assertIsNone(ticket)

    def test_probability_explicit_override_cooldown_and_busy(self):
        now = [1000.]
        voice = JapaneseVoice(enabled=True, groups=['1'], clock=lambda: now[0], rng=lambda: 1)
        with voice.reserve('1', '普通聊天', ZH) as ticket:
            self.assertIsNone(ticket)
        with voice.reserve('1', '用语音说', ZH) as ticket:
            self.assertTrue(ticket['explicit'])
            with voice.reserve('1', '用语音说', ZH) as duplicate:
                self.assertIsNone(duplicate)
            ticket['attempted'] = True  # Even an uncertain send must cool down.
        now[0] += 29
        with voice.reserve('1', '用语音说', ZH) as ticket:
            self.assertIsNone(ticket)
        now[0] += 2
        with voice.reserve('1', '用语音说', ZH) as ticket:
            self.assertIsNotNone(ticket)
        voice.rng = lambda: 0
        with voice.reserve('1', '普通聊天', ZH) as ticket:
            self.assertIsNone(ticket)
        now[0] += 300
        with voice.reserve('1', '普通聊天', ZH) as ticket:
            self.assertIsNotNone(ticket)

    def test_japanese_only_gate_rejects_non_speech(self):
        self.assertEqual(validate_japanese(JA), JA)
        for text in ('你好，去吃饭吧', 'Hello there', 'こんにちは [happy]', 'こんにちは https://example.com',
                     'これは日语です\n```', '你' * 100 + 'です', 'あ' * 181):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_japanese(text)

    def test_translation_uses_only_existing_answer_and_rejects_truncation(self):
        voice = JapaneseVoice()
        result = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'japanese': JA})}}]}
        with mock.patch.object(voice, '_post', return_value=json.dumps(result).encode()) as post:
            self.assertEqual(voice.translate(ZH), JA)
            payload = post.call_args.args[1]
            self.assertEqual(json.loads(payload['messages'][1]['content']), {'reply': ZH})
            self.assertEqual(payload['thinking'], {'type': 'disabled'})
            self.assertNotIn('tools', payload)
        result['choices'][0]['finish_reason'] = 'length'
        with mock.patch.object(voice, '_post', return_value=json.dumps(result).encode()), self.assertRaises(ValueError):
            voice.translate(ZH)

    def test_streaming_wav_fixed_length_preserves_pcm_and_fixed_female(self):
        output = io.BytesIO()
        pcm = struct.pack('<h', 1024) * 2400
        with wave.open(output, 'wb') as writer:
            writer.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            writer.writeframes(pcm)
        raw = bytearray(output.getvalue())
        raw[4:8] = struct.pack('<I', 0xffffffff)
        raw[40:44] = struct.pack('<I', 0xffffffff)
        with tempfile.TemporaryDirectory() as temp:
            voice = JapaneseVoice(cache_dir=temp)
            with mock.patch.object(voice, '_post', return_value=bytes(raw)) as post:
                clip = voice.synthesize(JA)
            self.assertEqual(post.call_args.args[0], TTS_URL)
            self.assertEqual(post.call_args.args[1]['voice_id'], 'stella')
            self.assertEqual(post.call_args.args[1]['text'], JA)
            with wave.open(str(clip['path']), 'rb') as reader:
                self.assertEqual(reader.getnframes(), 2400)
                self.assertEqual(reader.readframes(2400), pcm)

    def test_invalid_translation_never_calls_tts_and_stale_after_translation_stops(self):
        voice = JapaneseVoice()
        with mock.patch.object(voice, 'translate', side_effect=ValueError), mock.patch.object(voice, 'synthesize') as synth:
            with self.assertRaises(ValueError):
                voice.prepare(ZH)
            synth.assert_not_called()
        with mock.patch.object(voice, 'translate', return_value=JA), mock.patch.object(voice, 'synthesize') as synth:
            self.assertIsNone(voice.prepare(ZH, current=mock.Mock(side_effect=[True, False])))
            synth.assert_not_called()


class VoiceBridgeTests(FusionCase):
    def setUp(self):
        super().setUp()
        self.temp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(self.temp) / 'voice.wav'
        self.path.write_bytes(b'test-file')
        self.voice = JapaneseVoice(enabled=True, groups=[bridge.SOCIAL_LITE_GROUP], rng=lambda: 0)
        self.stack.enter_context(mock.patch.object(bridge, 'JAPANESE_VOICE', self.voice))
        self.prepare = self.stack.enter_context(mock.patch.object(self.voice, 'prepare', return_value={
            'path': self.path, 'japanese': JA, 'seconds': 3.0}))
        self.actions = mock.Mock()
        self.actions.send_group.return_value = {'message_id': 9002}
        self.stack.enter_context(mock.patch.object(bridge, 'OneBotActions', return_value=self.actions))
        self.stack.enter_context(mock.patch.object(bridge.time, 'sleep'))
        self.stack.enter_context(mock.patch.object(bridge, '_auto_sticker', side_effect=lambda *a, **kw: contextlib.nullcontext(None)))
        self.event_row = self.event('用语音说晚安')

    def deliver(self, body=ZH, *, learn=True):
        return bridge._send_social_answer(self.event_row, '用语音说晚安', body, body,
                                         bridge.SOCIAL_LITE_GROUP, learn=learn)

    def test_text_first_single_voice_and_actual_receipt(self):
        order, ids = [], []
        self.send.side_effect = lambda *a, **kw: order.append('text') or True
        self.actions.send_group.side_effect = lambda *a, **kw: order.append('voice') or {'message_id': 9002}
        token = bridge.REPLY_MESSAGE_IDS.set(ids)
        try:
            self.assertTrue(self.deliver())
        finally:
            bridge.REPLY_MESSAGE_IDS.reset(token)
        self.assertEqual(order, ['text', 'voice'])
        self.assertEqual(ids, ['9002'])
        self.assertEqual(self.event_row['_japanese_voice'], JA)
        self.assertEqual(self.actions.send_group.call_args.args[1][0]['type'], 'record')
        self.assertFalse(self.path.exists())

    def test_failure_keeps_text_and_does_not_retry_or_store_voice(self):
        self.actions.send_group.side_effect = TimeoutError
        self.assertTrue(self.deliver())
        self.send.assert_called_once()
        self.actions.send_group.assert_called_once()
        self.assertNotIn('_japanese_voice', self.event_row)
        self.assertTrue(self.path.exists())  # Uncertain upload: retained for TTL cleanup.

    def test_synthesis_failure_does_not_break_delivered_text(self):
        self.prepare.side_effect = ValueError('bad language')
        self.assertTrue(self.deliver())
        self.send.assert_called_once()
        self.actions.send_group.assert_not_called()
        self.assertNotIn('_japanese_voice', self.event_row)

    def test_failed_text_never_synthesizes(self):
        self.send.return_value = False
        self.assertFalse(self.deliver())
        self.prepare.assert_not_called()

    def test_non_model_reply_never_synthesizes(self):
        self.assertTrue(self.deliver(learn=False))
        self.prepare.assert_not_called()

    def test_stale_audio_is_not_sent_and_is_removed(self):
        active = [True]
        def prepare(*a, **kw):
            active[0] = False
            return {'path': self.path, 'japanese': JA, 'seconds': 3}
        self.prepare.side_effect = prepare
        with mock.patch.object(bridge, '_reply_current', side_effect=lambda event: active[0]):
            self.assertTrue(self.deliver())
        self.actions.send_group.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_eight_bubbles_reserve_one_voice_slot(self):
        self.assertTrue(self.deliver('\n'.join(['这是短句' + str(i) for i in range(8)])))
        self.assertEqual(self.send.call_count, 7)
        self.actions.send_group.assert_called_once()

    def test_outgoing_keeps_japanese_as_her_own_reply_never_user_memory(self):
        self.assertTrue(self.deliver())
        with mock.patch.object(bridge.SOCIAL_LITE, 'record_outgoing') as outgoing:
            bridge._commit_social_outgoing(self.event_row, ZH)
        outgoing.assert_called_once()
        self.assertIn(JA, outgoing.call_args.args[1])
        self.assertNotIn(str(self.path), outgoing.call_args.args[1])
        self.store.observe.assert_not_called()

    def test_real_direct_and_ambient_routes_enable_voice_only_for_social_model_answer(self):
        for ambient in (False, True):
            with self.subTest(ambient=ambient):
                self.voice._last.clear()
                self.path.write_bytes(b'test-file')
                self.actions.reset_mock()
                def answer(*a, **kw):
                    kw['reply_metadata'].update(model_answer=True, social_reply=True, reply_body=ZH)
                    return ZH
                event = self.event('[CQ:at,qq=' + str(bridge.SANAE_QQ) + '] 用语音说晚安')
                with mock.patch.object(s, 'sanae_reply', side_effect=answer):
                    if ambient:
                        self.handler._social_reply_thread(event, '当前合成测试上下文')
                    else:
                        self.handler._sanae_reply_thread(event)
                self.actions.send_group.assert_called_once()


if __name__ == '__main__':
    unittest.main()
