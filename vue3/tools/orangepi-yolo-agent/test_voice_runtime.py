import io
import json
import struct
import tempfile
import unittest
import wave
from collections import deque
from pathlib import Path
from unittest.mock import Mock, patch

import voice_runtime as voice


class VoiceRuntimeTest(unittest.TestCase):
    def test_restricted_listener_cannot_confirm_or_trigger_from_questions(self):
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True, asr_url='test'),
                                     Mock(), Mock())
        self.addCleanup(runtime.chat_pool.shutdown)
        phrases = ['我确认安全抓取', '抓住你面前的瓶子？', '不要抓住你面前的瓶子', '抓住你面前的瓶子', '停止抓取']
        with patch.object(voice, '_capture', return_value=bytes(32000)), \
                patch.object(voice, 'recognize', side_effect=phrases):
            self.assertEqual([runtime._listen_priority(lambda: False) for _ in phrases],
                             [None, None, None, phrases[3], phrases[4]])
        runtime.speaker.playing = 'reply'
        for text in (voice.GRASP_CHECK, voice.PRESET_NOTICE, voice.PRESET_RETRY, '先说“抓住你面前的瓶子”。'):
            runtime.speaker.playing_text = text
            self.assertFalse(runtime.speaker.ordinary_playback())
        runtime.speaker.playing = 'danger'
        runtime.speaker.playing_text = voice.DANGER_CALL
        self.assertFalse(runtime.speaker.ordinary_playback())

    def test_interrupt_spoken_reply_before_launching_once(self):
        started = voice.threading.Event()
        events = []
        def play(path, interrupt, on_start):
            on_start()
            if not started.is_set():
                started.set()
                if interrupt.wait(2):
                    events.append('interrupted')
                return False
            return True
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=play)
        self.addCleanup(runtime.chat_pool.shutdown)
        voice.threading.Thread(target=runtime.speaker.run, daemon=True).start()
        runtime.speaker.enqueue_reply('今天过得怎么样？')
        self.assertTrue(started.wait(1))
        self.assertTrue(runtime.speaker.ordinary_playback())
        with patch.object(runtime.actions, 'start_worker', side_effect=events.append):
            runtime._handle_interruption('抓住你面前的瓶子')
        self.assertEqual(events, ['interrupted', 'auto-grasp'])
        self.assertIsNone(runtime.actions.pending)

    def test_interrupt_model_generation_discards_late_answer(self):
        started = voice.threading.Event()
        release = voice.threading.Event()
        def generate(history, message):
            started.set()
            release.wait(3)
            return '上一句的过期回复'
        def listen(done):
            self.assertTrue(started.wait(1))
            self.assertFalse(done())
            return '抓住你面前的瓶子'
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True, asr_url='test'),
                                     Mock(), generate)
        self.addCleanup(runtime.chat_pool.shutdown)
        self.addCleanup(release.set)
        runtime.actions.announce_grasp = Mock(return_value=True)
        with patch.object(voice, '_capture', side_effect=[bytes(32000), StopIteration]), \
                patch.object(voice, 'recognize', return_value='为什么冰会浮在水上'), \
                patch.object(runtime, '_listen_priority', side_effect=listen), \
                patch.object(runtime.speaker, 'enqueue_reply') as say, \
                patch.object(runtime.actions, 'start_worker', return_value='') as launch:
            with self.assertRaises(StopIteration):
                runtime._chat_loop()
            release.set()
            runtime.chat_pool.shutdown()
            launch.assert_called_once_with('auto-grasp')
            say.assert_not_called()

    def test_unclear_audio_can_only_cancel_never_authorize(self):
        for alternate,expected in [('取校抓取','取消'), ('许校抓取','取消'), ('我确认安全抓取',''), ('', '')]:
            with patch.object(voice,'recognize',side_effect=['',alternate]):
                self.assertEqual(voice.recognize_pending(bytes(32000),'test'),expected)
        with patch.object(voice,'recognize',return_value='我确认安全抓取') as transcribe:
            self.assertEqual(voice.recognize_pending(bytes(32000),'test'),'我确认安全抓取')
            transcribe.assert_called_once_with(bytes(32000+4*voice.SAMPLES*2),'test')

    def test_unclear_then_fresh_confirmation_uses_same_worker_once(self):
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE,automatic_bottle_grasp=True,asr_url='test'), Mock(), Mock())
        runtime.actions.preset = True
        pending = runtime.actions.pending = ('preset', '@confirm-preset', voice.time.monotonic()+22)
        stream = io.StringIO()
        runtime.actions.child = Mock(stdin=stream)
        captures = iter([bytes(32000)] * 3)
        def capture(settings, interrupted):
            pcm = next(captures)
            self.assertEqual(runtime.actions.pending, pending)
            self.assertFalse(stream.closed)
            self.assertEqual(stream.getvalue(), '')
            return pcm
        with patch.object(runtime.actions,'collect',return_value=None), \
                patch.object(runtime,'_announce_grasp',return_value=True) as cue, \
                patch.object(voice,'_capture',side_effect=capture), \
                patch.object(voice,'recognize',side_effect=['', '我确认安全抓取', '啊', '', '我确认安全抓取']):
            with self.assertRaises(StopIteration):
                runtime._chat_loop()
        self.assertEqual(stream.getvalue(), 'confirm-preset\n')
        self.assertIsNone(runtime.actions.pending)
        cue.assert_called_once_with(text=voice.PRESET_RETRY)
        runtime.generate_reply.assert_not_called()

    def test_unclear_then_stop_cancels_without_ack(self):
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE,automatic_bottle_grasp=True,asr_url='test'), Mock(), Mock())
        runtime.actions.preset = True
        runtime.actions.pending = ('preset', '@confirm-preset', voice.time.monotonic()+25)
        stream = Mock(closed=False)
        runtime.actions.child = Mock(stdin=stream)
        with patch.object(runtime.actions,'collect',return_value=None), \
                patch.object(runtime.speaker,'enqueue_reply') as result, \
                patch.object(runtime,'_announce_grasp',return_value=True) as cue, \
                patch.object(voice,'_capture',side_effect=[bytes(32000),bytes(32000),StopIteration]), \
                patch.object(voice,'recognize',side_effect=['', '', '停止抓取']):
            with self.assertRaises(StopIteration):
                runtime._chat_loop()
        cue.assert_called_once_with(text=voice.PRESET_RETRY)
        self.assertIsNone(runtime.actions.pending)
        stream.close.assert_called_once()
        stream.write.assert_not_called()
        self.assertIn('取消', result.call_args.args[0])
        runtime.generate_reply.assert_not_called()

    def test_failed_cue_disarms_confirmation(self):
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True), Mock(), Mock())
        runtime.actions.preset = True
        runtime.actions.pending = ('preset', '@confirm-preset', voice.time.monotonic()+30)
        stream = io.StringIO()
        runtime.actions.child = Mock(stdin=stream)
        with patch.object(runtime, '_announce_grasp', return_value=False) as notice:
            self.assertTrue(runtime._play_confirmation_cue(voice.PRESET_NOTICE))
            notice.assert_called_once_with(text=voice.PRESET_NOTICE)
        self.assertIsNone(runtime.actions.pending)
        self.assertTrue(stream.closed)

    def test_preflight_overlaps_notice_without_allowing_motion(self):
        started = voice.threading.Event()
        child = Mock(stdin=io.StringIO())
        def playback(path, interrupt, on_start):
            on_start()
            return started.wait(1) and child.stdin.getvalue() == ''
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=playback)
        voice.threading.Thread(target=runtime.speaker.run, daemon=True).start()
        def begin(action):
            runtime.actions.child = child
            runtime.actions.preset = True
            started.set()
            return ''
        with patch.object(runtime.actions, 'start_worker', side_effect=begin) as launch:
            self.assertEqual(runtime.actions.handle('抓住你面前的瓶子'), '')
            launch.assert_called_once_with('auto-grasp')
            self.assertEqual(child.stdin.getvalue(), '')
            self.assertIsNone(runtime.actions.pending)

    def test_interrupted_notice_closes_preflight_without_confirming(self):
        started = voice.threading.Event()
        child = Mock(stdin=io.StringIO())
        def playback(path, interrupt, on_start):
            on_start()
            started.wait(1)
            return False
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=playback)
        def launch(action):
            runtime.actions.child = child
            runtime.actions.preset = True
            started.set()
            return ''
        voice.threading.Thread(target=runtime.speaker.run, daemon=True).start()
        with patch.object(runtime.actions, 'start_worker', side_effect=launch) as worker:
            self.assertIn('取消', runtime.actions.handle('抓住你面前的瓶子'))
            worker.assert_called_once_with('auto-grasp')
            self.assertTrue(child.stdin.closed)
            self.assertIsNone(runtime.actions.pending)

    def test_cached_notices_do_not_cache_chat_or_skip_audio_output(self):
        synth = Mock(side_effect=lambda text,path: path.write_bytes(b'RIFF' + bytes(80)))
        output = Mock(return_value=True)
        speaker = voice._Speaker({}, synth, output)
        speaker.prepare_arm_prompts()
        self.assertEqual(synth.call_count, 3)
        for phrase in (voice.GRASP_CHECK, voice.PRESET_NOTICE, voice.PRESET_RETRY):
            self.assertTrue(speaker.speak(phrase))
        self.assertEqual(synth.call_count, 3)
        speaker.speak('哈尔滨的冬天')
        self.assertEqual(synth.call_count, 4)
        self.assertEqual(output.call_count, 4)

    def test_losing_voice_stop_channel_cancels_only_automatic_grasp(self):
        for preset in (False, True):
            runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                         Mock(), Mock())
            runtime.actions.preset = preset
            runtime.actions.child = Mock(stdin=io.StringIO())
            runtime.actions.child.poll.return_value = None
            with patch.object(voice, '_capture', side_effect=RuntimeError('lost UART')), \
                    patch.object(voice.time, 'sleep', side_effect=StopIteration), \
                    patch.object(runtime.actions, 'collect', return_value=None):
                with self.assertRaises(StopIteration):
                    runtime._chat_loop()
            self.assertEqual(runtime.actions.child.stdin.closed, preset)

    def test_disabled_configuration_does_not_start_audio(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(voice, 'VoiceRuntime') as runtime:
            config = Path(folder) / '.voice.json'
            self.assertIsNone(voice.start_voice_runtime(Mock(), Mock(), config))
            config.write_text('{"alarm_enabled": false, "chat_enabled": false}', encoding='utf-8')
            self.assertIsNone(voice.start_voice_runtime(Mock(), Mock(), config))
            runtime.assert_not_called()

    def test_unqualified_output_cannot_start_playback(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(voice.sys, 'platform', 'linux'), \
                patch.object(voice, 'VoiceRuntime') as runtime:
            config = Path(folder) / '.voice.json'
            config.write_text('{"alarm_enabled": true, "playback_device": "default"}', encoding='utf-8')
            self.assertIsNone(voice.start_voice_runtime(Mock(), Mock(), config))
            runtime.assert_not_called()

    def test_thermal_alarm_deduplicates_and_prioritizes_danger(self):
        now = 50_000
        snapshot = {'level': 'warning', 'alertId': 'warning-1', 'capturedAtMs': now - 600}
        seen = deque(maxlen=128)
        self.assertEqual(voice.alert_message(snapshot, seen, now), ('warning', voice.WARNINGS['warning']))
        self.assertIsNone(voice.alert_message(snapshot, seen, now))
        self.assertIsNone(voice.alert_message(dict(snapshot, alertId='old', capturedAtMs=0), seen, now))
        danger = voice.alert_message(dict(snapshot, level='danger', alertId='danger-1'), seen, now)
        self.assertEqual(danger, ('danger', voice.WARNINGS['danger']))
        speaker = voice._Speaker({})
        speaker.playing = 'reply'
        speaker.enqueue_alarm(*danger)
        self.assertTrue(speaker.interrupt.is_set())
        speaker.enqueue_alarm('warning', voice.WARNINGS['warning'])
        self.assertEqual(speaker.alarm, danger)

    def test_onboard_danger_repeats_until_scene_question_then_rearms_for_new_event(self):
        now = 50000
        danger = {'level': 'danger', 'alertId': 'first', 'capturedAtMs': now, 'maxC': 53.4}
        current = {**danger, 'maxC': 50.1, 'hotspot': {'x': 8, 'y': 12, 'zone': '左侧'},
                   'trend': {'direction': 'falling', 'deltaC': -2.5, 'windowSeconds': 25}}
        generate_reply = Mock()
        runtime = voice.VoiceRuntime({'emergency_alarm': True}, lambda: current, generate_reply)
        speaker = runtime.speaker
        runtime._update_emergency_alarm({**danger, 'level': 'warning'}, now)
        self.assertIsNone(speaker.alarm)
        speaker.playing = 'reply'
        runtime._update_emergency_alarm(danger, now)
        self.assertEqual(speaker.alarm, ('danger', voice.DANGER_CALL))
        self.assertTrue(speaker.interrupt.is_set())
        speaker.playing = None
        speaker.alarm = None
        speaker.interrupt.clear()
        speaker.last_finished = 10
        self.assertTrue(runtime._reply_to_incident('你好'))
        self.assertTrue(runtime._reply_to_incident(voice.DANGER_CALL))
        with patch.object(voice.time, 'monotonic', return_value=11):
            runtime._update_emergency_alarm(danger, now)
        self.assertIsNone(speaker.alarm)
        with patch.object(voice.time, 'monotonic', return_value=15):
            runtime._update_emergency_alarm(danger, now)
        self.assertEqual(speaker.alarm, ('danger', voice.DANGER_CALL))
        speaker.playing = 'danger'
        with patch.object(voice.time, 'time', return_value=50):
            self.assertTrue(runtime._reply_to_incident('爱丽丝，怎么回事？'))
        self.assertIsNone(speaker.alarm)
        self.assertTrue(speaker.interrupt.is_set())
        self.assertEqual(speaker.reply[0], 'incident_report')
        self.assertIn('53.4 摄氏度', speaker.reply[1])
        self.assertIn('50.1 摄氏度，目前仍是高温风险', speaker.reply[1])
        self.assertIn('热像画面左侧', speaker.reply[1])
        self.assertIn('近 25 秒最高温度下降约 2.5 摄氏度', speaker.reply[1])
        runtime._update_emergency_alarm(danger, now)
        self.assertIsNone(speaker.alarm)
        runtime._update_emergency_alarm({**danger, 'alertId': 'second'}, now)
        self.assertEqual(speaker.alarm, ('danger', voice.DANGER_CALL))
        generate_reply.assert_not_called()

    def test_danger_waits_for_question_even_if_temperature_falls_or_data_expires(self):
        now = 50000
        danger = {'level': 'danger', 'alertId': 'danger', 'capturedAtMs': now, 'maxC': 47.0}
        for level, captured, wording in (('normal', now, '目前低于预警阈值'),
                                         ('danger', 1000, '目前没有最新测温数据')):
            with self.subTest(level=level, captured=captured):
                current = {**danger, 'level': level, 'capturedAtMs': captured, 'maxC': 27.0}
                runtime = voice.VoiceRuntime({'emergency_alarm': True}, lambda: current, Mock())
                runtime._update_emergency_alarm(danger, now)
                runtime.speaker.alarm = None
                with patch.object(voice.time, 'monotonic', return_value=10):
                    runtime._update_emergency_alarm(current, now)
                self.assertEqual(runtime.speaker.alarm, ('danger', voice.DANGER_CALL))
                with patch.object(voice.time, 'time', return_value=50):
                    runtime._reply_to_incident('现在温度多少？')
                self.assertIn(wording, runtime.speaker.reply[1])

    def test_voice_gate_keeps_selected_channel_and_filters_short_noise(self):
        pcm, rms = voice._mono_block(struct.pack('<hhhh', 3000, 23, -3000, -23), 2, 1)
        self.assertEqual(pcm, struct.pack('<hh', 23, -23))
        self.assertEqual(rms, 23)
        loud = b'\x00\x10' * voice.SAMPLES
        quiet = b'\x00\x00' * voice.SAMPLES
        detector = voice.Utterance(400)
        for _ in range(4):
            self.assertIsNone(detector.feed(loud, 4096))
        for _ in range(32):
            self.assertIsNone(detector.feed(quiet, 0))
        self.assertEqual(detector.feed(quiet, 0), b'')
        for _ in range(10):
            self.assertIsNone(detector.feed(loud, 4096))
        for _ in range(32):
            self.assertIsNone(detector.feed(quiet, 0))
        self.assertEqual(detector.feed(quiet, 0), loud * 10 + quiet * 33)

    def test_uart_gain_scales_low_levels_and_saturates_signed_pcm(self):
        raw = struct.pack('<hhhh', -1200, -7, 7, 1200)
        pcm, rms = voice._mono_block(raw, 1, 0, gain=48)
        self.assertEqual(struct.unpack('<hhhh', pcm), (-32768, -336, 336, 32767))
        self.assertGreater(rms, 20000)

    def test_utterance_retains_quiet_tail_until_minimum_capture_length(self):
        detector = voice.Utterance(400, minimum_blocks=75)
        loud = b'\x00\x10' * voice.SAMPLES
        quiet = bytes(2 * voice.SAMPLES)
        for _ in range(10):
            self.assertIsNone(detector.feed(loud, 4096))
        for _ in range(64):
            self.assertIsNone(detector.feed(quiet, 0))
        self.assertEqual(detector.feed(quiet, 0), loud * 10 + quiet * 65)
        self.assertEqual(detector.minimum_blocks, 75)

    def test_shorter_end_of_speech_delay_applies_after_each_utterance(self):
        detector = voice.Utterance(400, silence_blocks=24)
        loud = b'\x00\x10' * voice.SAMPLES
        quiet = bytes(2 * voice.SAMPLES)
        for _ in range(2):
            for _ in range(10):
                self.assertIsNone(detector.feed(loud, 4096))
            for _ in range(23):
                self.assertIsNone(detector.feed(quiet, 0))
            self.assertEqual(detector.feed(quiet, 0), loud * 10 + quiet * 24)

    def test_spoken_follow_up_sends_the_previous_turn(self):
        history = [{'role': 'user', 'content': '冰为什么浮起来？'},
                   {'role': 'assistant', 'content': '因为冰的密度更低。'}]
        reply = Mock(return_value='  换成盐水，它会浮得更高。  ')
        self.assertEqual(voice.spoken_reply(reply, deque(history), '那换盐水呢？'),
                         '换成盐水，它会浮得更高。')
        sent_history, message = reply.call_args.args
        self.assertEqual(sent_history, history)
        self.assertTrue(message['content'].endswith('用户说：那换盐水呢？'))

    def test_chat_neural_fallback_and_alarm_keep_the_explicit_output(self):
        speaker = voice._Speaker({'reply_voice': 'xiaoyi', 'tts_command': ['local', '-w', '{wav}'],
                                  'playback_device': 'plughw:CARD=Array,DEV=0'})
        engines = []

        def command(argv, interrupt, timeout, payload=None):
            if argv[0] == 'aplay':
                self.assertEqual(argv[1:4], ['-q', '-D', 'plughw:CARD=Array,DEV=0'])
                engines.append('play')
            elif argv[0] == 'local':
                Path(argv[2]).write_bytes(bytes(100))
                engines.append('local')
            else:
                engines.append('neural')
                raise RuntimeError('Service unavailable')
            return False

        with patch.object(voice, '_audio_command', side_effect=command):
            speaker.speak('对话回复', is_reply=True)
            speaker.speak('温度异常')
        self.assertEqual(engines, ['neural', 'local', 'play', 'local', 'play'])

    def test_transcription_submits_mono_wav_to_local_asr(self):
        response = io.BytesIO(json.dumps({'success': True, 'data': {'text': ' 你好 '}}).encode())
        opener = Mock()
        opener.open.return_value = response
        samples = b'\x01\x00' * voice.SAMPLES
        with patch.object(voice.request, 'build_opener', return_value=opener):
            self.assertEqual(voice.recognize(samples, voice.ASR_URL), '你好')
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, 'http://127.0.0.1:17001/recognize')
        self.assertIn(b'name="file"; filename="speech.wav"', req.data)
        self.assertIn(b'name="lang"\r\n\r\nzh', req.data)
        with wave.open(io.BytesIO(req.data[req.data.index(b'RIFF'):]), 'rb') as capture:
            self.assertEqual(capture.getframerate(), 16000)
            self.assertEqual(capture.getnchannels(), 1)
            self.assertEqual(capture.readframes(voice.SAMPLES), samples)

    def test_auto_grasp_requires_completed_speaker_notice_and_no_alarm(self):
        def playback(path, interrupt, on_start):
            on_start()
            return True
        output = Mock(side_effect=playback)
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=output)
        speaker = runtime.speaker
        worker = voice.threading.Thread(target=speaker.run, daemon=True)
        worker.start()
        with patch.object(runtime.actions, 'start_worker', return_value='') as launch:
            self.assertEqual(runtime.actions.handle('抓住你面前的瓶子'), '')
            launch.assert_called_once_with('auto-grasp')
            launch.reset_mock()
            output.side_effect = [None, RuntimeError('speaker disconnected')]
            for _ in range(2):
                self.assertIn('取消', runtime.actions.handle('抓住你面前的瓶子'))
            output.side_effect = playback
            runtime.incident = {'alertId':'danger'}
            self.assertIn('取消', runtime.actions.handle('抓住你面前的瓶子'))
            launch.assert_not_called()

    def test_grasp_notice_transient_timeout_only_replays_audio(self):
        output = Mock(side_effect=[TimeoutError(), True, TimeoutError(), TimeoutError()])
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=output)
        voice.threading.Thread(target=runtime.speaker.run, daemon=True).start()
        with patch.object(runtime.actions, 'start_worker', return_value='') as launch:
            self.assertEqual(runtime.actions.handle('开始抓瓶子'), '')
            self.assertEqual(output.call_count, 2)
            self.assertIn('已取消', runtime.actions.handle('抓住你面前的瓶子'))
            self.assertEqual(output.call_count, 4)
            launch.assert_called_once_with('auto-grasp')
            self.assertIn('取消', runtime.actions.handle('抓取进度'))

    def test_result_playback_retries_only_audio(self):
        complete = voice.threading.Event()
        def retry(*args, **kw):
            if output.call_count == 1:
                raise TimeoutError()
            complete.set()
            return True
        output = Mock(side_effect=retry)
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(),Mock(),synthesize=Mock(),playback=output)
        voice.threading.Thread(target=runtime.speaker.run,daemon=True).start()
        with patch.object(runtime.actions,'start_worker') as launch:
            runtime.speaker.enqueue_reply('测距超出范围。',arm_result=True)
            self.assertTrue(complete.wait(timeout=2))
            self.assertEqual(output.call_count,2)
            launch.assert_not_called()

    def test_thermal_interrupt_during_notice_timeout_never_replays_or_launches(self):
        def failed_notice(path, interrupt, on_start):
            interrupt.set()
            raise TimeoutError()
        output = Mock(side_effect=failed_notice)
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, automatic_bottle_grasp=True),
                                     Mock(), Mock(), synthesize=Mock(), playback=output)
        voice.threading.Thread(target=runtime.speaker.run, daemon=True).start()
        with patch.object(runtime.actions, 'start_worker') as launch:
            self.assertIn('取消', runtime.actions.handle('开始抓瓶子'))
            output.assert_called_once()
            launch.assert_not_called()

    def test_onboard_query_and_playback_log_only_the_stages(self):
        generated, warmed = Mock(), Mock()
        runtime = voice.VoiceRuntime(dict(voice.XVF_CAPTURE, speaker_volume_control=True,
                                     asr_url='local', short_replies=True), Mock(), generated,
                                     synthesize=Mock(), playback=lambda path, event, on_start: on_start(),
                                     warm_history=warmed)
        with patch.object(voice, '_log') as log, patch.object(voice, '_capture', return_value=bytes(640)), \
                patch.object(voice, 'recognize', return_value='现在的音量是多少'), \
                patch('voice_actions.speaker_volume', return_value=55), \
                patch.object(runtime.speaker, 'busy', side_effect=[False, StopIteration]):
            with self.assertRaises(StopIteration):
                runtime._chat_loop()
            _, answer, start, _ = runtime.speaker.reply
            self.assertEqual(answer, '现在的音量是 55 格。')
            runtime.speaker.speak(answer, is_reply=True, on_start=start)
            generated.assert_not_called()
            warmed.assert_called_once()
            self.assertEqual([call.args[0] for call in log.call_args_list],
                             ['command reply queued', 'speaker stream started'])


if __name__ == '__main__':
    unittest.main()
