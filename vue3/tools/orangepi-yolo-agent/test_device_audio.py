import json
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voice_local import device_audio


HEADSET = 'AA:BB:CC:DD:EE:F0'
OTHER = 'AA:BB:CC:DD:EE:F1'
SHOW = 'Controller AA:BB:CC:DD:FF:FF (public)\n\tPowered: yes\n'


def info(connected='no', paired='yes', sink=True):
    uuid = f'\tUUID: Audio Sink ({device_audio.AUDIO_SINK})\n' if sink else ''
    return f'\tAlias: FreeBuds 6i\n\tPaired: {paired}\n\tConnected: {connected}\n{uuid}'


class DeviceAudioTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.config = self.directory / 'config.json'
        self.lock = self.directory / 'headset-session.lock'
        settings = patch.multiple(device_audio, CONFIG=self.config, HEADSET_SESSION_LOCK=self.lock,
                                  SPEAKER_DISABLED=self.directory / '.speaker-disabled',
                                  HEADSET_DISABLED=self.directory / '.headset-disabled',
                                  SPEAKER_VOLUME=self.directory / '.speaker-volume',
                                  HEADSET_VOLUME=self.directory / '.headset-volume')
        settings.start()
        self.addCleanup(settings.stop)

    def test_speaker_preference_is_separate_from_hardware(self):
        with patch.object(device_audio, 'bluetoothctl', return_value=''), \
                patch.object(device_audio, 'speaker_ready', return_value=False):
            self.assertEqual(device_audio.controls('status')['speaker'],
                             {'enabled': True, 'ready': False, 'volume': 100})
            self.assertEqual(device_audio.controls('speaker.set', False)['speaker'],
                             {'enabled': False, 'ready': False, 'volume': 100})
            self.assertFalse(device_audio.controls('speaker.set', False)['speaker']['enabled'])
            with self.assertRaises(ValueError):
                device_audio.controls('speaker.set', 'yes')
            self.assertFalse(device_audio.speaker_enabled())
            self.assertTrue(device_audio.controls('speaker.set', True)['speaker']['enabled'])

    def test_each_output_keeps_its_own_switch_and_volume(self):
        with patch.object(device_audio, 'bluetoothctl', return_value=''), \
                patch.object(device_audio, 'speaker_ready', return_value=False):
            self.assertEqual(device_audio.controls('status')['headset'],
                             {'enabled': True, 'ready': False, 'volume': 100})
            device_audio.controls('speaker.volume', volume=35)
            device_audio.controls('headset.volume', volume=0)
            result = device_audio.controls('headset.set', False)
            self.assertEqual(result['speaker'], {'enabled': True, 'ready': False, 'volume': 35})
            self.assertEqual(result['headset'], {'enabled': False, 'ready': False, 'volume': 0})
            self.assertEqual(device_audio.headset_volume(), 0)
            self.assertFalse(device_audio.headset_enabled())
            self.assertEqual(device_audio.controls('headset.set', True)['headset'],
                             {'enabled': True, 'ready': False, 'volume': 0})
            self.assertEqual(device_audio.controls('headset.volume', volume=80)['headset']['volume'], 80)
            self.assertEqual(set(item.name for item in self.directory.iterdir()),
                             {'.speaker-volume', '.speaker-volume.lock', '.headset-volume'})

    def test_relative_speaker_volume_uses_web_preference_and_clamps(self):
        with patch.object(device_audio, 'bluetoothctl', return_value=''), patch.object(
                device_audio, 'speaker_ready', return_value=False):
            device_audio.controls('speaker.volume', volume=68)
            self.assertEqual(device_audio.set_speaker_volume(20, relative=True), 88)
            self.assertEqual(device_audio.set_speaker_volume(20, relative=True), 100)
            self.assertEqual(device_audio.controls('status')['speaker']['volume'], 100)
            device_audio.controls('speaker.volume', volume=15)
            self.assertEqual(device_audio.set_speaker_volume(-20, relative=True), 0)
            self.assertEqual(device_audio.set_speaker_volume(20, relative=True), 20)
            self.assertEqual(device_audio.headset_volume(), 100)

    def test_speaker_volume_gives_twenty_steps_a_six_decibel_change(self):
        try:
            from voice_local.speaker_i2c import scale_playback_volume
        except ModuleNotFoundError as error:
            if error.name != 'audioop':
                raise
            self.skipTest('The onboard audio stack uses Python 3.8 audioop')
        signal = struct.pack('<hh', 20000, -20000)
        at_68, = struct.unpack_from('<h', scale_playback_volume(signal, 68))
        at_88, = struct.unpack_from('<h', scale_playback_volume(signal, 88))
        self.assertAlmostEqual(20 * math.log10(at_88 / at_68), 6, places=2)
        self.assertEqual(scale_playback_volume(signal, 100), signal)
        self.assertEqual(scale_playback_volume(signal, 0), bytes(len(signal)))

    def test_boosted_speaker_uses_codec_attenuation_without_pcm_amplification(self):
        try:
            from voice_local import speaker_i2c
        except ModuleNotFoundError as error:
            if error.name != 'audioop':
                raise
            self.skipTest('The onboard audio stack uses Python 3.8 audioop')
        for attenuation in (10, 0):
            speaker = speaker_i2c.I2cSpeaker(attenuation_db=attenuation)
            with patch.object(speaker_i2c, 'select_slave'), patch.object(speaker_i2c, 'time'), patch.object(
                    speaker_i2c, 'transmit') as send:
                speaker_i2c.configure_codec(0, speaker.attenuation_db)
            self.assertEqual([call.args[1] for call in send.call_args_list[-2:]],
                             [bytes((43, attenuation * 2)), bytes((44, attenuation * 2))])

    def test_speaker_transient_nack_and_missing_receiver(self):
        from voice_local import speaker_i2c as bus
        status = bus.STATUS.pack(0xa7, 0, 4096, 0, 0)
        nack = OSError(bus.errno.ENXIO, 'no reply')
        with patch.object(bus.time, 'sleep'), patch.object(bus.os, 'read', side_effect=[nack, status]):
            self.assertEqual(bus.receiver_status(1), (0, 4096, 0, 0))
        with patch.object(bus.time, 'sleep'), patch.object(bus.os, 'read', side_effect=nack) as read:
            with self.assertRaises(OSError):
                bus.receiver_status(1)
            self.assertEqual(read.call_count, 1 + len(bus.RETRY_DELAYS))

    def test_underrun_aborts_the_stream_before_sending_more_packets(self):
        from voice_local import speaker_i2c as bus
        speaker = bus.I2cSpeaker()
        interrupt = Mock()
        interrupt.wait.return_value = False
        with patch.object(bus, 'receiver_status', side_effect=[(1,0,4096,32), (4,4096,0,32)]), \
                patch.object(bus, 'transmit') as send:
            with self.assertRaises(TimeoutError):
                speaker._stream(1,bytes(256),interrupt,lambda:False,None)
            send.assert_not_called()

    def test_audio_write_recovery_checks_the_receiver_before_resending(self):
        from voice_local import speaker_i2c as bus
        packet = bus.DATA + struct.pack('<H', 38) + bytes(67)
        for data, state, calls in [(packet, (1, 2048, 2048, 39), 1),
                                   (packet, (1, 2048, 2048, 38), 2),
                                   (bus.START, (1, 2048, 2048, 16), 1),
                                   (bus.EOF, (3, 2048, 2048, 45), 1),
                                   (bus.ABORT, None, 2), (bytes((43, 20)), None, 2)]:
            with patch.object(bus.time, 'sleep'), patch.object(bus, 'receiver_status', return_value=state), \
                    patch.object(bus.os, 'write', side_effect=[OSError(6,'no reply'),len(data)]) as write:
                bus.transmit(1,data)
                self.assertEqual(write.call_count, calls)
        for flags, seq in [(bus.FAULT, 38), (bus.PLAYING, 17)]:
            with patch.object(bus.time, 'sleep'), patch.object(bus.os, 'write', side_effect=OSError(6,'no reply')) as write, \
                    patch.object(bus, 'receiver_status', return_value=(flags,4096,0,seq)):
                with self.assertRaises(OSError):
                    bus.transmit(1, packet)
                write.assert_called_once()

    def test_invalid_volume_does_not_change_the_setting(self):
        for value in (-1, 101, 2.5, True, '40', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                device_audio.controls('headset.volume', volume=value)
        self.assertEqual(device_audio.headset_volume(), 100)

    def test_speaker_notice_completion_only_after_buffer_drains(self):
        try:
            from voice_local import speaker_i2c as bus
        except ModuleNotFoundError as error:
            if error.name != 'audioop':
                raise
            self.skipTest('The onboard audio stack uses Python 3.8 audioop')
        speaker = bus.I2cSpeaker()
        interrupt = Mock()
        interrupt.wait.return_value = False
        start = Mock()
        pcm = bytes(bus.PCM_BYTES_PER_PACKET)
        with patch.object(bus, 'transmit'), patch.object(bus, 'receiver_status',
                side_effect=[(0,4096,0,0), (1,3968,128,1), (0,4096,0,1)]) as status:
            self.assertIs(speaker._stream(0, pcm, interrupt, lambda: False, start), True)
            start.assert_called_once()
            self.assertEqual(status.call_count, 3)
        with patch.object(bus, 'transmit'), patch.object(bus, 'receiver_status', return_value=(0,4096,0,0)):
            self.assertFalse(speaker._stream(0, pcm, interrupt, lambda: True, None))

    def test_headset_ready_only_while_its_session_lock_is_held(self):
        flock = Mock()
        fcntl = SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4)
        with patch.dict('sys.modules', {'fcntl': fcntl}):
            self.assertFalse(device_audio.headset_ready())
            flock.assert_not_called()
            self.lock.touch()
            self.assertFalse(device_audio.headset_ready())
            self.assertEqual(flock.call_args.args[1], 6)
            flock.side_effect = BlockingIOError()
            self.assertTrue(device_audio.headset_ready())

    def test_connect_uses_a_paired_sink_and_reads_back_status(self):
        with patch.object(device_audio, 'bluetoothctl', side_effect=[
            SHOW, f'Device {HEADSET} FreeBuds\nDevice {OTHER} Keyboard\n', info(), info(sink=False),
            'Connection successful', info(connected='yes')
        ]) as bluetooth, patch.object(device_audio, 'speaker_ready', return_value=False):
            result = device_audio.controls('bluetooth.connect')['bluetooth']
            self.assertEqual(result, {'available': True, 'paired': True, 'connected': True, 'name': 'FreeBuds 6i'})
            bluetooth.assert_any_call('connect', HEADSET, timeout=7)
            bluetooth.assert_called_with('info', HEADSET)

    def test_never_selects_between_multiple_audio_devices(self):
        with patch.object(device_audio, 'bluetoothctl', side_effect=[
            SHOW, f'Device {HEADSET} Earbuds\nDevice {OTHER} Speaker\n', info(), info()
        ]) as bluetooth:
            with self.assertRaisesRegex(RuntimeError, '指定蓝牙设备'):
                device_audio.controls('bluetooth.connect')
            self.assertEqual(bluetooth.call_count, 4)

    def test_configured_unpaired_device_cannot_connect(self):
        self.config.write_text(json.dumps({'bluetooth_address': HEADSET.lower()}), encoding='utf-8')
        with patch.object(device_audio, 'bluetoothctl', side_effect=[SHOW, info(paired='no')]) as bluetooth:
            with self.assertRaisesRegex(RuntimeError, '配对'):
                device_audio.controls('bluetooth.connect')
            self.assertEqual(bluetooth.call_args.args, ('info', HEADSET))

    def test_success_message_is_not_a_connected_readback(self):
        self.config.write_text(json.dumps({'bluetooth_address': HEADSET}), encoding='utf-8')
        with patch.object(device_audio, 'bluetoothctl', side_effect=[
            SHOW, info(), 'Connection successful', info()
        ]):
            with self.assertRaisesRegex(RuntimeError, '未能建立蓝牙连接'):
                device_audio.controls('bluetooth.connect')


if __name__ == '__main__':
    unittest.main()
