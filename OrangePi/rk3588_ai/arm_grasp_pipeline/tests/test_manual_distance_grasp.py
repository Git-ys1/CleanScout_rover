import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import re
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent), str(ROOT / 'tools')]
import manual_distance_grasp as grasp
from arm_grasp_pipeline.serial_servo_adapter import (
    PWMReadbackError, PWMReadbackSnapshot, SerialServoArmAdapter,
)


class RecordingAdapter(SerialServoArmAdapter):
    def __init__(self, initial=None, fail_at=None, missing_at=None):
        super().__init__(dry_run=True, initial_pwms=initial or grasp.SEARCH)
        self.moves = []
        self.fail_at = fail_at
        self.missing_at = missing_at

    def read_required_pwms(self, *args, **kwargs):
        if self.missing_at is not None and len(self.moves) >= self.missing_at:
            raise PWMReadbackError([3, 4, 5], 3, {0:1500, 1:2299, 2:2450})
        return super().read_required_pwms(*args, **kwargs)

    def send_and_wait_readback(self, assignments, duration, **kwargs):
        self.moves.append((dict(assignments), duration))
        result = super().send_and_wait_readback(assignments, duration, **kwargs)
        if len(self.moves) == self.fail_at:
            result = replace(result, readback_reached=False, reason='injected arrival failure')
        return result


class TimingController:
    """Controller double reproducing the observed small-change timing failure."""
    def connect(self):
        self._ser = SimpleNamespace(flush=lambda: None)

    def close(self):
        self._ser = None

    def read_pwm(self, servo_id, timeout_s=.8):
        return self.current[servo_id]

    def _write_exact_locked(self, data):
        self.commands.append(data.decode())
        for axis, target, duration in re.findall(rb'#(\d{3})P(\d{4})T(\d{4})!', data):
            axis, target, duration = int(axis), int(target), int(duration)
            delta = abs(target - self.current[axis])
            if not delta or delta * 20 / duration >= 1:
                self.current[axis] = target


class UniformTimingController(TimingController, SerialServoArmAdapter):
    def __init__(self):
        super().__init__(dry_run=False, fixed_pwm_requirements={4:1500}, motion_settle_s=.2)
        self.current = dict(enumerate(grasp.SEARCH))
        self.commands = []


class CompatibleTimingController(TimingController, grasp.ManualDistanceArmAdapter):
    def __init__(self):
        super().__init__(dry_run=False, fixed_pwm_requirements={4:1500}, motion_settle_s=.2)
        self.current = dict(enumerate(grasp.SEARCH))
        self.commands = []


class LimitedPacketLink:
    """A fault fixture that accepts only the first three frames in a group.

    This reproduces the observed outcome, not a claim about board firmware.
    """
    def __init__(self, initial, short_at=None):
        self.current = dict(enumerate(initial))
        self.writes = []
        self.short_at = short_at

    def write(self, payload):
        self.writes.append(payload)
        if len(self.writes) == self.short_at:
            return len(payload) - 1
        frames = re.findall(rb'#(\d{3})P(\d{4})T(\d{4})!', payload)
        if payload.startswith(b'{'):
            frames = frames[:3]
        for axis, target, duration in frames:
            self.current[int(axis)] = int(target)
        return len(payload)

    def flush(self):
        pass


class FrameTransportController(grasp.ManualDistanceArmAdapter):
    def __init__(self, short_at=None):
        super().__init__(dry_run=False, fixed_pwm_requirements={4:1500},
                         query_reconnect_retries=0, motion_settle_s=.2)
        self.link = LimitedPacketLink(grasp.SEARCH, short_at)
        self._ser = self.link

    def read_pwm(self, servo_id, timeout_s=.8):
        return self.link.current[servo_id]


class LegacyGroupController(FrameTransportController):
    def _write_exact_locked(self, payload):
        return SerialServoArmAdapter._write_exact_locked(self, payload)


class ElbowOffsetController(FrameTransportController):
    """Keep raw position deviations visible without rewriting them as targets."""
    def __init__(self, offset):
        super().__init__()
        self.offset = offset

    def read_pwm(self, servo_id, timeout_s=.8):
        value = super().read_pwm(servo_id, timeout_s)
        return value + self.offset if servo_id == 2 and value < 2400 else value


class BottleContactController(FrameTransportController):
    """Keep the observed loaded closure below the unchanged 1700 command."""
    def __init__(self, closed_readback=1642, missing_closed=False):
        super().__init__()
        self.closed_readback = closed_readback
        self.missing_closed = missing_closed

    def read_pwm(self, servo_id, timeout_s=.8):
        value = super().read_pwm(servo_id, timeout_s)
        if servo_id == 5 and value == grasp.CLOSED:
            return None if self.missing_closed else self.closed_readback
        return value


class TestClock:
    def __init__(self):
        self.now = 10.

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now


class DelayedReturnController(FrameTransportController):
    """Fresh PRAD fixture for the 7 cm run's first-return shoulder mismatch."""
    def __init__(self, deviations=(-40, -30, -29), missing=False, gripper_error=False,
                 reused=False, gripper_shortfall_pwm=0):
        super().__init__()
        self.deviations = deviations
        self.confirmation_reads = 0
        self.missing = missing
        self.gripper_error = gripper_error
        self.gripper_shortfall_pwm = gripper_shortfall_pwm
        self.reused = reused
        self.first_failed_stamp = None

    def read_required_pwms(self, *args, **kwargs):
        result = super().read_required_pwms(*args, **kwargs)
        if len(self.link.writes) == 54:  # NEAR + six APPROACH + CLOSE + first RETRACT.
            self.confirmation_reads += 1
            if self.missing and self.confirmation_reads > 1:
                raise PWMReadbackError([3], 1, {0:1500, 1:721, 2:2026, 4:1500, 5:1700})
            values = dict(result.pwms)
            values[1] += self.deviations[min(self.confirmation_reads - 1, len(self.deviations) - 1)]
            values[5] -= 81 if self.gripper_error else self.gripper_shortfall_pwm
            if self.first_failed_stamp is None:
                self.first_failed_stamp = result.monotonic_timestamp
            result = replace(result, pwms=values,
                             monotonic_timestamp=self.first_failed_stamp if self.reused
                             else result.monotonic_timestamp)
        return result


class ManualDistanceTests(unittest.TestCase):
    def setUp(self):
        self.serial_block = mock.patch('serial.Serial', side_effect=AssertionError('physical serial forbidden'))
        self.serial_block.start()
        self.addCleanup(self.serial_block.stop)
        self.knots = grasp.load_knots(ROOT / 'config/manual_distance_grasp.json')

    def run_quiet(self, adapter, plan):
        events = []
        with contextlib.redirect_stdout(io.StringIO()):
            result = grasp.run_cycle(adapter, plan, events.append)
        return result, events

    def test_all_distance_plans_keep_near_before_close_and_reverse_route(self):
        for distance in (0, .1, 1, 2.5, 5.25, 7.5, 10.4, 10.5):
            with self.subTest(distance=distance):
                plan = grasp.build_plan(distance, self.knots)
                adapter = RecordingAdapter()
                result, _ = self.run_quiet(adapter, plan)
                self.assertEqual(plan[0].stage, 'NEAR_OPEN')
                self.assertEqual(plan[0].pwms, grasp.NEAR)
                close_index = next(i for i, s in enumerate(plan) if s.stage == 'CLOSE')
                outward = [s.pwms for s in plan if s.stage == 'APPROACH']
                inward = [s.pwms for s in plan if s.stage == 'RETRACT']
                expected_reverse = list(reversed([grasp.NEAR] + outward[:-1])) if outward else []
                self.assertEqual(inward, [grasp.with_gripper(p, grasp.CLOSED) for p in expected_reverse])
                self.assertTrue(all(s.pwms[5] == grasp.OPEN for s in plan[:close_index]))
                self.assertTrue(all(s.pwms[5] == grasp.CLOSED for s in plan[close_index:]))
                self.assertEqual(plan[-1].pwms, (1500,2299,2450,910,1500,1700))
                self.assertTrue(result['ok'])
                self.assertFalse(result['grasp_success_confirmed'])
                previous = grasp.SEARCH
                for step in plan:
                    if step.bounded_step:
                        self.assertLessEqual(max(abs(a-b) for a,b in zip(step.pwms, previous)), 100)
                    self.assertTrue(all(s.pwms[0] == s.pwms[4] == 1500 for s in plan))
                    previous = step.pwms

    def test_endpoints_exact_and_midpoint_explicitly_an_estimate(self):
        self.assertEqual(grasp.target_pose(0, self.knots), grasp.NEAR)
        self.assertEqual(grasp.target_pose(10.5, self.knots), grasp.FAR)
        self.assertEqual(grasp.target_pose(5.25, self.knots), (1500,750,2050,2125,1500,1112))
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(grasp.main(['5.25']), 0)
        self.assertIn('interior_cartesian_calibration_confirmed": false', stream.getvalue())

    def test_invalid_distance_rejected_without_hardware(self):
        for value in (-.1, 10.50001, float('nan'), float('inf'), 'not-a-number'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                grasp.build_plan(value, self.knots)

    def test_wrong_start_and_already_holding_object_write_no_motion(self):
        for initial in ([1500]*6, [1500,2299,2450,910,1500,1700],
                        [1501,2299,2450,910,1500,1112]):
            adapter = RecordingAdapter(initial)
            with self.assertRaises(RuntimeError):
                self.run_quiet(adapter, grasp.build_plan(5.25, self.knots))
            self.assertEqual(adapter.moves, [])

    def test_every_failed_arrival_stops_before_next_command_without_retry(self):
        plan = grasp.build_plan(10.5, self.knots)
        for fail_at in range(1, len(plan) + 1):
            with self.subTest(fail_at=fail_at):
                adapter = RecordingAdapter(fail_at=fail_at)
                with self.assertRaises(RuntimeError):
                    self.run_quiet(adapter, plan)
                self.assertEqual(len(adapter.moves), fail_at)

    def test_missing_prad_at_start_or_after_first_move_never_advances(self):
        for missing_at in (0, 1):
            adapter = RecordingAdapter(missing_at=missing_at)
            # The adapter wraps a post-write outage in a failed command result;
            # an initial outage propagates the original readback exception.
            with self.assertRaises((PWMReadbackError, RuntimeError)):
                self.run_quiet(adapter, grasp.build_plan(10.5, self.knots))
            self.assertEqual(len(adapter.moves), missing_at)

    def test_operator_stop_does_not_send_recovery_stop_or_close(self):
        adapter = RecordingAdapter()
        def stop_after_near(event):
            if event['event'] == 'STEP_RESULT':
                raise KeyboardInterrupt()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            grasp.run_cycle(adapter, grasp.build_plan(10.5, self.knots), stop_after_near)
        self.assertEqual(len(adapter.moves), 1)
        self.assertEqual(adapter.moves[0][0][5], 1112)

    def test_measured_extra_knot_is_used_on_both_target_and_path(self):
        middle = (1500,770,2130,2150,1500,1112)
        knots = ((0., grasp.NEAR), (5.25, middle), (10.5, grasp.FAR))
        self.assertEqual(grasp.target_pose(5.25, knots), middle)
        self.assertIn(middle, [s.pwms for s in grasp.build_plan(10.5, knots) if s.stage == 'APPROACH'])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'knots.json'
            path.write_text(json.dumps(dict(schema_version=1, knots=[
                dict(distance_cm=d, pwms=p) for d,p in knots])), encoding='utf-8')
            self.assertEqual(grasp.load_knots(path), knots)
            bad = dict(schema_version=1, knots=[dict(distance_cm=0, pwms=grasp.FAR),
                                               dict(distance_cm=10.5, pwms=grasp.FAR)])
            path.write_text(json.dumps(bad), encoding='utf-8')
            with self.assertRaises(ValueError):
                grasp.load_knots(path)

    def test_cli_full_simulation_has_summary_and_no_physical_serial(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / 'run'
            with contextlib.redirect_stdout(io.StringIO()):
                result = grasp.main(['10.5', '--dry_run', '--save_dir', str(run)])
            self.assertEqual(result, 0)
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
            self.assertTrue(summary['ok'])
            self.assertTrue(summary['simulated'])
            self.assertFalse(summary['grasp_success_confirmed'])
            self.assertFalse(summary['automatic_pdst'])
            self.assertFalse(summary['automatic_retry'])

    def test_readonly_check_accepts_current_pose_without_motion_or_distance_prompt(self):
        for current in (grasp.SEARCH, grasp.NEAR):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as directory:
                adapter = mock.Mock(dry_run=False)
                adapter.read_required_pwms.return_value = PWMReadbackSnapshot(
                    dict(enumerate(current)), time.monotonic(), attempts=1, simulated=False)
                adapter.send_and_wait_readback.side_effect = AssertionError('readonly motion forbidden')
                run = Path(directory) / 'check'
                with mock.patch.object(grasp, 'ManualDistanceArmAdapter', return_value=adapter), \
                     mock.patch.object(grasp, 'require_free_port'), \
                     mock.patch('builtins.input', side_effect=AssertionError('no distance prompt')), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(grasp.main(['--check_arm', '--save_dir', str(run)]), 0)
                adapter.send_and_wait_readback.assert_not_called()
                adapter.read_required_pwms.assert_called_once_with(range(6))
                summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
                self.assertEqual(summary['status'], 'readonly_prad_complete')
                self.assertEqual(summary['search_pose_matches'], current == grasp.SEARCH)
                self.assertEqual(summary['steps_completed'], 0)

    def test_readonly_missing_feedback_reports_stage_and_never_moves(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = mock.Mock(dry_run=False)
            adapter.read_required_pwms.side_effect = PWMReadbackError([3,4,5], 3, {0:1500})
            run = Path(directory) / 'check'
            with mock.patch.object(grasp, 'ManualDistanceArmAdapter', return_value=adapter), \
                 mock.patch.object(grasp, 'require_free_port'), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(grasp.main(['--check_arm', '--save_dir', str(run)]), 2)
            adapter.send_and_wait_readback.assert_not_called()
            self.assertIn('READONLY_PRAD', err.getvalue())
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
            self.assertFalse(summary['ok'])
            self.assertEqual(summary['steps_completed'], 0)

    def test_failed_near_move_is_reported_without_advancing_or_claiming_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = RecordingAdapter(fail_at=1)
            run = Path(directory) / 'run'
            with mock.patch.object(grasp, 'ManualDistanceArmAdapter', return_value=adapter), \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(grasp.main(['10.5', '--dry_run', '--save_dir', str(run)]), 2)
            self.assertEqual(len(adapter.moves), 1)
            self.assertIn('STEP_RESULT', out.getvalue())
            self.assertIn('NEAR_OPEN', err.getvalue())
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['last_stage'], 'NEAR_OPEN')
            self.assertEqual(summary['steps_completed'], 0)

    def test_strict_pose_failure_does_not_count_step_as_confirmed(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = RecordingAdapter()
            original = adapter.send_and_wait_readback
            def drift(*args, **kwargs):
                result = original(*args, **kwargs)
                values = dict(result.snapshot.pwms)
                values[0] = 1501
                return replace(result, snapshot=replace(result.snapshot, pwms=values))
            # Servo000 must remain exactly 1500 even when the adapter's normal
            # arrival tolerance accepts a one-PWM deviation.
            adapter.send_and_wait_readback = drift
            run = Path(directory) / 'run'
            with mock.patch.object(grasp, 'ManualDistanceArmAdapter', return_value=adapter), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(grasp.main(['10.5', '--dry_run', '--save_dir', str(run)]), 2)
            self.assertEqual(len(adapter.moves), 1)
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['steps_completed'], 0)

    def test_uniform_timing_reproduces_near_failure_compatible_timing_completes_routes(self):
        with mock.patch('time.sleep'):
            uniform = UniformTimingController()
            with self.assertRaisesRegex(RuntimeError, 'NEAR_OPEN'):
                self.run_quiet(uniform, grasp.build_plan(5.5, self.knots))
            self.assertEqual(len(uniform.commands), 1)
            self.assertEqual(uniform.current[2], 2450)
            for distance in (0, .1, 1, 5.25, 5.5, 10.5):
                with self.subTest(distance=distance):
                    adapter = CompatibleTimingController()
                    result, events = self.run_quiet(adapter, grasp.build_plan(distance, self.knots))
                    self.assertTrue(result['ok'])
                    self.assertEqual(tuple(adapter.current.values()), (1500,2299,2450,910,1500,1700))
                    first = next(e for e in events if e['event']=='STEP_RESULT')
                    self.assertIn('#002P2400T0660!', first['command'])
                    self.assertIn('#001P0800T3000!', first['command'])
                    self.assertFalse(result['grasp_success_confirmed'])

    def test_timing_uses_real_reference_and_keeps_targets_wait_and_no_retries(self):
        adapter = CompatibleTimingController()
        adapter.current[2] = 2452
        snapshot = adapter.read_required_pwms(range(6))
        adapter.set_motion_reference(snapshot)
        with mock.patch('time.sleep') as sleep:
            result = adapter.send_and_wait_readback(dict(enumerate(grasp.NEAR)),5000)
        self.assertTrue(result.ok)
        self.assertEqual(len(adapter.commands),1)
        self.assertIn('#002P2400T0680!',result.command)
        sleep.assert_called_once_with(5.2)
        with self.assertRaises(RuntimeError):
            adapter.send_and_wait_readback(dict(enumerate(grasp.NEAR)),5000)
        self.assertEqual(len(adapter.commands),1)

    def test_no_timing_motion_without_fresh_complete_real_reference(self):
        for snapshot in (None,
                         PWMReadbackSnapshot({0:1500},time.monotonic(),attempts=1),
                         PWMReadbackSnapshot(dict(enumerate(grasp.SEARCH)),time.monotonic()-2,attempts=1),
                         PWMReadbackSnapshot(dict(enumerate(grasp.SEARCH)),time.monotonic(),attempts=1,simulated=True)):
            adapter = CompatibleTimingController()
            adapter.set_motion_reference(snapshot)
            with self.assertRaises(RuntimeError):
                adapter.send_and_wait_readback(dict(enumerate(grasp.NEAR)),5000)
            self.assertEqual(adapter.commands,[])

    def test_authorized_near_continuation_requires_actual_near_and_keeps_reverse_route(self):
        plan = grasp.build_plan(5.5,self.knots)[1:]
        with mock.patch('time.sleep'):
            adapter = CompatibleTimingController()
            with self.assertRaises(RuntimeError):
                grasp.run_cycle(adapter,plan,lambda event:None,start_pose=grasp.NEAR)
            self.assertEqual(adapter.commands,[])
            adapter.current = dict(enumerate(grasp.NEAR))
            result = grasp.run_cycle(adapter,plan,lambda event:None,start_pose=grasp.NEAR)
            self.assertTrue(result['ok'])
            self.assertEqual(tuple(adapter.current.values()),(1500,2299,2450,910,1500,1700))

    def test_audited_subclass_factory_can_execute_without_recursive_packet_packing(self):
        class AuditedController(CompatibleTimingController):
            pass
        with mock.patch.object(grasp,'ManualDistanceArmAdapter',AuditedController):
            adapter=AuditedController()
            with mock.patch('time.sleep'):
                result,events=self.run_quiet(adapter,grasp.build_plan(5.5,self.knots))
        self.assertTrue(result['ok'])
        self.assertEqual(len(adapter.commands),13)
        near=next(e for e in events if e['event']=='STEP_RESULT')
        self.assertIn('#002P2400T0660!',near['command'])

    def test_single_frames_recover_from_group_packet_fault_fixture(self):
        with mock.patch('time.sleep'):
            grouped = LegacyGroupController()
            grouped.set_motion_reference(grouped.read_required_pwms(range(6)))
            failed = grouped.send_and_wait_readback(dict(enumerate(grasp.NEAR)), 5000)
            self.assertFalse(failed.ok)
            self.assertEqual(grouped.link.current[3], grasp.SEARCH[3])
            individual = FrameTransportController()
            individual.set_motion_reference(individual.read_required_pwms(range(6)))
            result = individual.send_and_wait_readback(dict(enumerate(grasp.NEAR)), 5000)
        self.assertTrue(result.ok)
        self.assertEqual(tuple(individual.link.current.values()), grasp.NEAR)
        self.assertEqual(len(individual.link.writes), 6)
        self.assertTrue(all(re.fullmatch(rb'#\d{3}P\d{4}T\d{4}!', p)
                            for p in individual.link.writes))
        self.assertEqual(result.command.split(), individual.last_motion_sent_frames)

    def test_individual_transport_completes_entire_outward_close_reverse_routes(self):
        with mock.patch('time.sleep'):
            for distance in (0, .1, 5.25, 5.5, 10.5):
                with self.subTest(distance=distance):
                    adapter = FrameTransportController()
                    plan = grasp.build_plan(distance, self.knots)
                    result, events = self.run_quiet(adapter, plan)
                    self.assertTrue(result['ok'])
                    self.assertEqual(tuple(adapter.link.current.values()),
                                     (1500,2299,2450,910,1500,1700))
                    self.assertEqual(len(adapter.link.writes), 6 * len(plan))
                    self.assertFalse(result['grasp_success_confirmed'])
                    self.assertTrue(all(len(e['sent_frames']) == 6 for e in events
                                        if e['event'] == 'STEP_RESULT'))

    def test_partial_motion_write_stops_without_retries_and_reports_sent_prefix(self):
        with mock.patch('time.sleep'):
            for short_at in (1, 4):
                with self.subTest(short_at=short_at):
                    adapter = FrameTransportController(short_at=short_at)
                    events = []
                    with self.assertRaisesRegex(RuntimeError, 'NEAR_OPEN'):
                        grasp.run_cycle(adapter, grasp.build_plan(5.5, self.knots), events.append)
                    self.assertEqual(len(adapter.link.writes), short_at)
                    self.assertEqual(len(adapter.last_motion_sent_frames), short_at - 1)
                    event = next(e for e in events if e['event'] == 'STEP_RESULT')
                    self.assertFalse(event['ok'])
                    self.assertEqual(event['command_written'], short_at > 1)
                    self.assertEqual(len(event['attempted_frames']), short_at)
                    self.assertFalse(any(e['event'] == 'STEP_CONFIRMED' for e in events))

    def test_motion_frame_gaps_and_original_stage_wait_are_both_preserved(self):
        adapter = FrameTransportController()
        adapter.set_motion_reference(adapter.read_required_pwms(range(6)))
        with mock.patch('time.sleep') as sleep:
            result = adapter.send_and_wait_readback(dict(enumerate(grasp.NEAR)), 5000)
        self.assertTrue(result.ok)
        self.assertEqual([c.args[0] for c in sleep.call_args_list],
                         [grasp.MOTION_FRAME_GAP_S] * 5 + [5.2])

    def test_prad_transport_is_unchanged_during_motion_confirmation(self):
        adapter = FrameTransportController()
        adapter._manual_axis_durations = {3:5000}
        adapter.last_motion_attempted_frames = []
        adapter.last_motion_sent_frames = []
        with mock.patch('time.sleep') as sleep:
            adapter._write_exact_locked(b'#003PRAD!')
        self.assertEqual(adapter.link.writes, [b'#003PRAD!'])
        self.assertEqual(adapter.last_motion_sent_frames, [])
        sleep.assert_not_called()

    def test_malformed_motion_sequence_is_rejected_before_any_frame_is_sent(self):
        adapter = FrameTransportController()
        adapter._manual_axis_durations = {3:5000}
        adapter.last_motion_attempted_frames = []
        adapter.last_motion_sent_frames = []
        with self.assertRaises(RuntimeError):
            adapter._write_exact_locked(b'{#003P0910T5000!garbage}')
        self.assertEqual(adapter.link.writes, [])

    def run_return_fixture(self, adapter):
        clock = TestClock()
        with mock.patch('time.sleep', side_effect=clock.sleep), \
             mock.patch('time.monotonic', side_effect=clock.monotonic):
            return self.run_quiet(adapter, grasp.build_plan(7., self.knots))

    def test_delayed_first_return_completes_after_two_fresh_strict_reads_without_resend(self):
        adapter = DelayedReturnController()
        result, events = self.run_return_fixture(adapter)
        self.assertTrue(result['ok'])
        self.assertEqual(result['steps_completed'], 15)
        self.assertEqual(len(adapter.link.writes), 90)
        returned = next(e for e in events if e['event'] == 'STEP_RESULT' and e['index'] == 9)
        trace = returned['arrival_confirmation']
        self.assertTrue(trace['confirmed'])
        self.assertEqual(trace['initial_readback']['pwms']['1'], 704)
        self.assertEqual([row['pwms']['1'] for row in trace['readbacks']], [714, 715])
        self.assertEqual(tuple(adapter.link.current.values()), (1500,2299,2450,910,1500,1700))

    def test_persistent_return_error_and_one_isolated_good_read_both_stop_without_resend(self):
        for deviations in ((-40,), (-40, -30, -40)):
            adapter = DelayedReturnController(deviations=deviations)
            with self.assertRaisesRegex(RuntimeError, 'RETRACT'):
                self.run_return_fixture(adapter)
            self.assertEqual(len(adapter.link.writes), 54)
            self.assertFalse(adapter.arrival_confirmation['confirmed'])
            self.assertGreater(adapter.confirmation_reads, 2)

    def test_missing_reply_during_confirmation_stops_without_more_motion(self):
        adapter = DelayedReturnController(missing=True)
        with self.assertRaisesRegex(RuntimeError, 'missing required'):
            self.run_return_fixture(adapter)
        self.assertEqual(len(adapter.link.writes), 54)
        self.assertEqual(adapter.confirmation_reads, 2)

    def test_out_of_range_gripper_is_not_treated_as_delayed_shoulder_arrival(self):
        adapter = DelayedReturnController(gripper_error=True)
        with self.assertRaisesRegex(RuntimeError, 'RETRACT'):
            self.run_return_fixture(adapter)
        self.assertEqual(len(adapter.link.writes), 54)
        self.assertEqual(adapter.confirmation_reads, 1)
        self.assertIsNone(adapter.arrival_confirmation)

    def test_same_snapshot_cannot_count_as_two_new_arrival_reads(self):
        adapter = DelayedReturnController(reused=True)
        with self.assertRaisesRegex(RuntimeError, 'reused readback'):
            self.run_return_fixture(adapter)
        self.assertEqual(len(adapter.link.writes), 54)
        self.assertEqual(adapter.confirmation_reads, 2)

    def test_observed_shoulder_return_errors_complete_cycle_without_resend(self):
        for error in (-23, -25, -27, -35, 35):
            with self.subTest(error=error):
                adapter = DelayedReturnController(deviations=(error,))
                result, events = self.run_return_fixture(adapter)
                self.assertTrue(result['ok'])
                self.assertEqual(result['steps_completed'], 15)
                self.assertEqual(len(adapter.link.writes), 90)
                returned = next(e for e in events if e['event']=='STEP_RESULT' and e['index']==9)
                self.assertEqual(returned['readback']['pwms']['1'], 744+error)
                self.assertEqual(returned['tolerance_acceptance']['original_mismatches'][1]['delta_pwm'], abs(error))
                self.assertIsNone(returned['arrival_confirmation'])

    def test_shoulder_36_error_still_stops_full_cycle(self):
        for error in (-36, 36):
            adapter = DelayedReturnController(deviations=(error,))
            with self.assertRaisesRegex(RuntimeError, 'RETRACT'):
                self.run_return_fixture(adapter)
            self.assertEqual(len(adapter.link.writes), 54)

    def test_remaining_axis_and_gripper_thresholds_are_preserved(self):
        for axis,delta in ((0,1),(2,36),(3,21),(4,1),(5,11)):
            values=dict(enumerate(grasp.NEAR))
            values[axis]+=delta
            snap=PWMReadbackSnapshot(values,time.monotonic(),attempts=1,simulated=False)
            with self.subTest(axis=axis), self.assertRaises(RuntimeError):
                grasp.check_snapshot(snap,grasp.NEAR,dry_run=False)

    def test_auto_search_from_upright_and_nonsearch_poses_then_original_cycle(self):
        for initial in ((1500,)*6, (1321,1914,1968,597,1500,1112),
                        (1500,738,2120,2163,1500,1700), (1600,1500,1500,1500,1600,1400)):
            with self.subTest(initial=initial), mock.patch('time.sleep'):
                adapter=FrameTransportController()
                adapter.link.current=dict(enumerate(initial))
                events=[]
                confirm=mock.Mock(return_value=True)
                grasp.restore_search(adapter,events.append,confirm)
                plan=grasp.build_plan(5.25,self.knots)
                result,_=self.run_quiet(adapter,plan)
                self.assertTrue(result['ok'])
                self.assertEqual(len(adapter.link.writes),6*(len(plan)+1))
                confirm.assert_called_once_with(initial)
                self.assertEqual(tuple(adapter.link.current.values()),(1500,2299,2450,910,1500,1700))
                self.assertEqual(len([e for e in events if e['event']=='RESTORE_CONFIRMED']),1)
                first_targets={int(a):int(p) for frame in adapter.link.writes[:6]
                               for a,p in re.findall(rb'#(\d{3})P(\d{4})T\d{4}!',frame)}
                self.assertEqual(first_targets,dict(enumerate(grasp.SEARCH)))

    def test_auto_search_skips_ready_pose_without_extra_motion_or_prompt(self):
        adapter=FrameTransportController()
        confirm=mock.Mock(side_effect=AssertionError('unnecessary confirmation'))
        events=[]
        grasp.restore_search(adapter,events.append,confirm)
        self.assertEqual(adapter.link.writes,[])
        self.assertEqual(events[-1]['event'],'RESTORE_SKIPPED')

    def test_auto_search_declined_or_missing_confirmation_never_opens_held_gripper(self):
        for confirm in (None, lambda actual:False):
            adapter=FrameTransportController()
            adapter.link.current=dict(enumerate(grasp.with_gripper(grasp.NEAR,grasp.CLOSED)))
            with self.assertRaisesRegex(RuntimeError,'未获现场确认'):
                grasp.restore_search(adapter,lambda e:None,confirm)
            self.assertEqual(adapter.link.writes,[])
            self.assertEqual(adapter.link.current[5],1700)

    def test_auto_search_failed_arrival_or_write_stops_before_grasp(self):
        for fail_at in (1,4):
            with mock.patch('time.sleep'):
                adapter=FrameTransportController(short_at=fail_at)
                adapter.link.current=dict(enumerate((1500,)*6))
                with self.assertRaisesRegex(RuntimeError,'检索恢复未到位'):
                    grasp.restore_search(adapter,lambda e:None,lambda a:True)
                self.assertEqual(len(adapter.link.writes),fail_at)
        adapter=RecordingAdapter(initial=(1500,)*6,fail_at=1)
        with self.assertRaisesRegex(RuntimeError,'检索恢复未到位'):
            grasp.restore_search(adapter,lambda e:None)
        self.assertEqual(len(adapter.moves),1)

    def test_auto_search_missing_stale_or_out_of_range_readback_never_moves(self):
        for fault in ('missing','stale','out_of_range','simulated'):
            adapter=FrameTransportController()
            snapshot=PWMReadbackSnapshot(dict(enumerate((1500,)*6)),time.monotonic(),1,False)
            if fault=='missing':
                snapshot=replace(snapshot,pwms={0:1500})
            elif fault=='stale':
                snapshot=replace(snapshot,monotonic_timestamp=time.monotonic()-5)
            elif fault=='out_of_range':
                snapshot=replace(snapshot,pwms=dict(enumerate((1500,499,1500,1500,1500,1500))))
            else:
                snapshot=replace(snapshot,simulated=True)
            adapter.read_required_pwms=mock.Mock(return_value=snapshot)
            with self.subTest(fault=fault),self.assertRaises(RuntimeError):
                grasp.restore_search(adapter,lambda e:None,lambda a:True)
            self.assertEqual(adapter.link.writes,[])

    def test_auto_search_rereads_after_confirmation_and_rejects_changed_pose(self):
        adapter=FrameTransportController()
        adapter.link.current=dict(enumerate((1500,)*6))
        def changed(actual):
            adapter.link.current[2]=1700
            return True
        with self.assertRaises(RuntimeError):
            grasp.restore_search(adapter,lambda e:None,changed)
        self.assertEqual(adapter.link.writes,[])

    def test_cli_automatically_prepares_nonsearch_pose_and_reports_preparation(self):
        adapter=RecordingAdapter(initial=(1500,)*6)
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(grasp,'ManualDistanceArmAdapter',return_value=adapter), \
             contextlib.redirect_stdout(io.StringIO()):
            run=Path(directory)/'run'
            self.assertEqual(grasp.main(['5.25','--dry_run','--save_dir',str(run)]),0)
            summary=json.loads((run/'summary.json').read_text())
            self.assertEqual(summary['preparation_steps_completed'],1)
            self.assertTrue(summary['ok'])
            self.assertEqual(adapter.moves[0][0],dict(enumerate(grasp.SEARCH)))

    def test_execute_cli_requires_yes_for_restoration_before_original_cycle(self):
        for answer in ('yes','no'):
            adapter=FrameTransportController()
            adapter.link.current=dict(enumerate((1500,)*6))
            with tempfile.TemporaryDirectory() as directory, \
                 mock.patch.object(grasp,'ManualDistanceArmAdapter',return_value=adapter), \
                 mock.patch.object(grasp,'require_free_port'), \
                 mock.patch.object(adapter,'close'), \
                 mock.patch('builtins.input',return_value=answer) as prompt, \
                 mock.patch('time.sleep'), contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                run=Path(directory)/'run'
                result=grasp.main(['5.25','--execute','--save_dir',str(run)])
                prompt.assert_called_once()
                summary=json.loads((run/'summary.json').read_text())
                self.assertEqual(result,0 if answer=='yes' else 2)
                self.assertEqual(summary['preparation_steps_completed'],1 if answer=='yes' else 0)
                self.assertEqual(len(adapter.link.writes),84 if answer=='yes' else 0)

    def test_transform_speed_changes_only_three_fold_stages_and_keeps_grasp_route(self):
        for distance in (0,5.25,10.5):
            fast=grasp.build_plan(distance,self.knots)
            slow=grasp.build_plan(distance,self.knots,5000)
            self.assertEqual([s.pwms for s in fast],[s.pwms for s in slow])
            for a,b in zip(fast,slow):
                if a.stage in ('NEAR_OPEN','RETURN_CLOSED'):
                    self.assertEqual((a.duration_ms,b.duration_ms),(3000,5000))
                else:
                    self.assertEqual(a.duration_ms,b.duration_ms)
            for duration in (3000,5000):
                adapter=RecordingAdapter(initial=(1500,)*6)
                grasp.restore_search(adapter,lambda e:None,transform_ms=duration)
                self.assertEqual(adapter.moves[0][1],duration)

    def test_cli_legacy_speed_sets_restore_plan_and_fold_frames_to_five_seconds(self):
        adapter=RecordingAdapter(initial=(1500,)*6)
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(grasp,'ManualDistanceArmAdapter',return_value=adapter), \
             contextlib.redirect_stdout(io.StringIO()):
            run=Path(directory)/'run'
            self.assertEqual(grasp.main(['5.25','--dry_run','--transform_ms','5000','--save_dir',str(run)]),0)
            summary=json.loads((run/'summary.json').read_text())
            self.assertEqual(summary['transform_duration_ms'],5000)
            self.assertEqual(adapter.moves[0][1],5000)
            self.assertEqual(adapter.moves[1][1],5000)
            self.assertEqual(adapter.moves[-1][1],5000)

    def test_sector_plan_rotates_folded_arm_and_preserves_each_radial_route(self):
        for base in (800,1200,1500,1900,2400):
            for distance in (0,5.25,10.5):
                plan=grasp.build_plan(distance,self.knots,base_pwm=base)
                radial=[s for s in plan if s.stage not in ('BASE_TURN_OPEN','BASE_RECENTER_CLOSED')]
                center=grasp.build_plan(distance,self.knots)
                self.assertEqual([s.pwms[1:] for s in radial],[s.pwms[1:] for s in center])
                self.assertEqual([s.duration_ms for s in radial],[s.duration_ms for s in center])
                self.assertTrue(all(s.pwms[0]==base for s in radial))
                self.assertEqual(radial[0].pwms,grasp.with_base(grasp.NEAR,base))
                self.assertEqual(plan[-1].pwms,grasp.with_gripper(grasp.SEARCH,grasp.CLOSED))
                previous=grasp.SEARCH
                for step in plan:
                    if step.stage.startswith('BASE_'):
                        expected=grasp.SEARCH if step.stage=='BASE_TURN_OPEN' else grasp.with_gripper(grasp.SEARCH,grasp.CLOSED)
                        self.assertEqual(step.pwms[1:],expected[1:])
                        self.assertEqual(step.command_axes,(0,))
                        self.assertLessEqual(abs(step.pwms[0]-previous[0]),100)
                        self.assertGreaterEqual(step.duration_ms,600)
                        self.assertTrue(step.bounded_step)
                    previous=step.pwms

    def test_sector_complete_frame_transport_sends_only_axis_zero_when_turning(self):
        for base in (800,1500,2400):
            for distance in (0,5.25,10.5):
                with self.subTest(base=base,distance=distance),mock.patch('time.sleep'):
                    adapter=FrameTransportController()
                    plan=grasp.build_plan(distance,self.knots,base_pwm=base)
                    result,events=self.run_quiet(adapter,plan)
                    self.assertTrue(result['ok'])
                    self.assertEqual(len(adapter.link.writes),sum(len(s.command_axes) for s in plan))
                    self.assertEqual(tuple(adapter.link.current.values()),(1500,2299,2450,910,1500,1700))
                    for event in events:
                        if event['event']=='STEP_RESULT' and event['stage'].startswith('BASE_'):
                            self.assertEqual(len(event['sent_frames']),1)
                            self.assertTrue(event['sent_frames'][0].startswith('#000P'))

    def test_sector_rejects_out_of_range_or_noninteger_direction_without_hardware(self):
        for value in (799,2401,-1,1500.5,True,None,'800.5','nan'):
            with self.subTest(value=value),self.assertRaises((ValueError,TypeError)):
                grasp.build_plan(5.25,self.knots,base_pwm=value)

    def test_sector_axis_zero_arrival_error_or_short_write_stops_before_unfolding(self):
        for mode in ('position','short_write'):
            adapter=FrameTransportController(short_at=1 if mode=='short_write' else None)
            if mode=='position':
                original=adapter.read_pwm
                def drift(axis,timeout_s=.8):
                    value=original(axis,timeout_s)
                    return value+21 if axis==0 and adapter.link.writes else value
                adapter.read_pwm=drift
            events=[]
            with mock.patch('time.sleep'),self.assertRaisesRegex(RuntimeError,'BASE_TURN_OPEN'):
                grasp.run_cycle(adapter,grasp.build_plan(5.25,self.knots,base_pwm=800),events.append)
            self.assertEqual(len(adapter.link.writes),1)
            self.assertFalse(any(e.get('stage')=='NEAR_OPEN' for e in events))
            self.assertIsNone(adapter.arrival_confirmation)

    def test_sector_base_tolerance_is_twenty_but_center_and_wrist_roll_stay_exact(self):
        target=grasp.with_base(grasp.NEAR,1200)
        for axis,delta,allowed in ((0,20,True),(0,21,False),(4,1,False)):
            values=dict(enumerate(target));values[axis]+=delta
            snapshot=PWMReadbackSnapshot(values,time.monotonic(),1,False)
            if allowed:
                self.assertEqual(grasp.check_snapshot(snapshot,target,dry_run=False)[axis],values[axis])
            else:
                with self.assertRaises(RuntimeError):grasp.check_snapshot(snapshot,target,dry_run=False)
        snapshot=PWMReadbackSnapshot(dict(enumerate((1501,800,2400,2400,1500,1112))),time.monotonic(),1,False)
        with self.assertRaises(RuntimeError):grasp.check_snapshot(snapshot,grasp.NEAR,dry_run=False)

    def test_sector_cli_preview_and_full_simulation_record_direction_and_recenter(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(grasp.main(['5.25','--base_pwm','2400']),0)
        line=next(line for line in stream.getvalue().splitlines() if line.startswith('DISTANCE_PLAN '))
        preview=json.loads(line.split(' ',1)[1])
        self.assertEqual(preview['target_open'][0],2400)
        self.assertFalse(preview['sector_cartesian_calibration_confirmed'])
        with tempfile.TemporaryDirectory() as directory,contextlib.redirect_stdout(io.StringIO()):
            run=Path(directory)/'run'
            self.assertEqual(grasp.main(['5.25','--base_pwm','800','--dry_run','--save_dir',str(run)]),0)
            summary=json.loads((run/'summary.json').read_text())
            self.assertTrue(summary['ok'])
            self.assertEqual(summary['base_pwm'],800)
            self.assertEqual(summary['final_pwms'],[1500,2299,2450,910,1500,1700])

    def test_actual_trial_elbow_error_is_accepted_without_hiding_raw_feedback(self):
        target=(1200,788,2312,2331,1500,1112)
        for error in (25,27):
            adapter=ElbowOffsetController(error)
            adapter.link.current=dict(enumerate((1200,791,2400,2383,1500,1112)))
            adapter.set_motion_reference(adapter.read_required_pwms(range(6)))
            with mock.patch('time.sleep'):
                result=adapter.send_and_wait_readback(dict(enumerate(target)),1250,
                                                       required_ids=range(6),tolerance_pwm=20)
            self.assertTrue(result.ok)
            self.assertEqual(result.snapshot.pwms[2],2312+error)
            self.assertEqual(adapter.tolerance_acceptance['original_mismatches'][2]['delta_pwm'],error)
            self.assertEqual(len(adapter.link.writes),6)
            self.assertIsNone(adapter.arrival_confirmation)

    def test_smaller_radial_steps_complete_with_elbow_35_and_keep_120_actual_limit(self):
        for distance in (5.25,10.5):
            adapter=ElbowOffsetController(35)
            plan=grasp.build_plan(distance,self.knots,base_pwm=1200)
            with mock.patch('time.sleep'):
                result,events=self.run_quiet(adapter,plan)
            self.assertTrue(result['ok'])
            self.assertEqual(len(adapter.link.writes),sum(len(s.command_axes) for s in plan))
            for event in events:
                if event['event']=='STEP_START' and event['bounded_step']:
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(event['before_pwms'],event['pwms'])),120)
            self.assertEqual(tuple(adapter.link.current.values()),(1500,2299,2450,910,1500,1700))

    def test_elbow_36_still_stops_before_later_approach_or_close(self):
        adapter=ElbowOffsetController(36)
        clock=TestClock()
        events=[]
        with mock.patch('time.sleep',side_effect=clock.sleep), \
             mock.patch('time.monotonic',side_effect=clock.monotonic), \
             self.assertRaisesRegex(RuntimeError,'APPROACH'):
            grasp.run_cycle(adapter,grasp.build_plan(5.25,self.knots,base_pwm=1200),events.append)
        self.assertEqual(len(adapter.link.writes),15) # three yaw frames, NEAR and first APPROACH.
        self.assertFalse(any(e.get('stage')=='CLOSE' for e in events))

    def test_interactive_direction_and_distance_match_explicit_verified_plan(self):
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch('builtins.input',side_effect=['1200','5.25']) as prompt, \
             contextlib.redirect_stdout(io.StringIO()):
            run=Path(directory)/'run'
            self.assertEqual(grasp.main(['--dry_run','--save_dir',str(run)]),0)
            self.assertEqual(prompt.call_count,2)
            self.assertIn('方向',prompt.call_args_list[0].args[0])
            self.assertIn('距离',prompt.call_args_list[1].args[0])
            plan=json.loads((run/'plan.json').read_text())
            expected=grasp.build_plan(5.25,self.knots,base_pwm=1200)
            self.assertEqual([tuple(s['pwms']) for s in plan['steps']],[s.pwms for s in expected])
            summary=json.loads((run/'summary.json').read_text())
            self.assertTrue(summary['ok'])
            self.assertEqual(summary['base_pwm'],1200)
            self.assertEqual(summary['distance_cm'],5.25)
            self.assertEqual(summary['steps_completed'],19)

    def test_interactive_blank_direction_defaults_to_center_and_preview_has_no_transport(self):
        with mock.patch('builtins.input',side_effect=['','0']), \
             mock.patch.object(grasp,'ManualDistanceArmAdapter') as factory, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(grasp.main([]),0)
        factory.assert_not_called()
        line=next(line for line in output.getvalue().splitlines() if line.startswith('DISTANCE_PLAN '))
        plan=json.loads(line.split(' ',1)[1])
        self.assertEqual(plan['base_pwm'],1500)
        self.assertEqual(plan['distance_cm'],0)

    def test_interactive_invalid_values_retry_before_any_transport_is_constructed(self):
        with mock.patch('builtins.input',side_effect=['799','bad','1200','10.6','nan','5.25']) as prompt, \
             mock.patch.object(grasp,'ManualDistanceArmAdapter') as factory, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(grasp.main([]),0)
        factory.assert_not_called()
        self.assertEqual(prompt.call_count,6)
        self.assertEqual(output.getvalue().count('输入无效'),4)

    def test_explicit_direction_prompts_only_distance_and_explicit_distance_stays_center(self):
        with mock.patch('builtins.input',return_value='5.25') as prompt, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(grasp.main(['--base_pwm','1200']),0)
            prompt.assert_called_once()
            self.assertIn('距离',prompt.call_args.args[0])
        with mock.patch('builtins.input',side_effect=AssertionError('no prompt')), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(grasp.main(['5.25']),0)
        line=next(line for line in output.getvalue().splitlines() if line.startswith('DISTANCE_PLAN '))
        self.assertEqual(json.loads(line.split(' ',1)[1])['base_pwm'],1500)

    def test_interactive_eof_or_cancel_constructs_no_transport(self):
        for fault in (EOFError(),KeyboardInterrupt()):
            for prefix in ([],['1200']):
                with mock.patch('builtins.input',side_effect=prefix+[fault]), \
                     mock.patch.object(grasp,'ManualDistanceArmAdapter') as factory, \
                     self.assertRaises(type(fault)):
                    grasp.main(['--execute'])
                factory.assert_not_called()

    def test_interactive_execute_uses_verified_cycle_in_isolated_transport(self):
        adapter=FrameTransportController()
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(grasp,'ManualDistanceArmAdapter',return_value=adapter), \
             mock.patch.object(grasp,'require_free_port'), \
             mock.patch.object(adapter,'close'), \
             mock.patch('builtins.input',side_effect=['1200','5.25']) as prompt, \
             mock.patch('time.sleep'),contextlib.redirect_stdout(io.StringIO()):
            run=Path(directory)/'run'
            self.assertEqual(grasp.main(['--execute','--save_dir',str(run)]),0)
            self.assertEqual(prompt.call_count,2)
            self.assertEqual(len(adapter.link.writes),84)
            self.assertEqual(tuple(adapter.link.current.values()),(1500,2299,2450,910,1500,1700))

    def test_closed_readback_range_is_asymmetric_and_open_tolerance_stays_ten(self):
        self.assertEqual(grasp.axis_readback_bounds(5,1700),(1620,1710))
        self.assertEqual(grasp.axis_readback_bounds(5,1112),(1102,1122))
        for target,values in ((1700,(1620,1632,1642,1700,1710)),(1112,(1102,1112,1122))):
            for value in values:
                pose=list(grasp.NEAR);pose[5]=target
                raw=dict(enumerate(pose));raw[5]=value
                snapshot=PWMReadbackSnapshot(raw,time.monotonic(),1,False)
                actual=grasp.check_snapshot(snapshot,pose,dry_run=False)
                self.assertEqual(actual[5],value)
                self.assertEqual(snapshot.pwms[5],value)

    def test_outside_closed_bounds_and_open_errors_still_fail(self):
        for target,value in ((1700,1619),(1700,1711),(1112,1101),(1112,1123)):
            pose=list(grasp.NEAR);pose[5]=target
            raw=dict(enumerate(pose));raw[5]=value
            with self.subTest(target=target,value=value),self.assertRaisesRegex(RuntimeError,'Servo005'):
                grasp.check_snapshot(PWMReadbackSnapshot(raw,time.monotonic(),1,False),pose,dry_run=False)

    def test_observed_loaded_closure_completes_return_without_replay_or_fake_feedback(self):
        for distance in (0.,5.,10.5):
            for base in (1500,1200):
                for actual_gripper in (1620,1632,1640,1642,1700,1710):
                    with self.subTest(distance=distance,base=base,gripper=actual_gripper),mock.patch('time.sleep'):
                        adapter=BottleContactController(actual_gripper)
                        plan=grasp.build_plan(distance,self.knots,base_pwm=base)
                        result,events=self.run_quiet(adapter,plan)
                    self.assertTrue(result['ok'])
                    self.assertFalse(result['grasp_success_confirmed'])
                    self.assertEqual(result['final_pwms'][5],actual_gripper)
                    self.assertEqual(result['final_target_pwms'][5],1700)
                    self.assertEqual(len(adapter.link.writes),sum(len(s.command_axes) for s in plan))
                    for event in events:
                        if event.get('event')=='STEP_START' and event['bounded_step']:
                            self.assertLessEqual(max(abs(a-b) for a,b in zip(event['before_pwms'],event['pwms'])),120)
                    close=next(e for e in events if e.get('event')=='STEP_RESULT' and e.get('stage')=='CLOSE')
                    self.assertEqual(close['readback']['pwms']['5'],actual_gripper)
                    if actual_gripper<1680:
                        accepted=close['tolerance_acceptance']
                        self.assertEqual(accepted['original_mismatches'][5]['actual_pwm'],actual_gripper)
                        self.assertEqual(accepted['readback_bounds_by_axis'][5],(1620,1710))

    def test_too_little_closure_overshoot_or_missing_gripper_stops_before_retraction(self):
        for value,missing in ((1619,False),(1711,False),(1642,True)):
            adapter=BottleContactController(value,missing)
            events=[];plan=grasp.build_plan(5.,self.knots)
            with mock.patch('time.sleep'),contextlib.redirect_stdout(io.StringIO()),self.assertRaises(RuntimeError):
                grasp.run_cycle(adapter,plan,events.append)
            self.assertFalse(any(e.get('stage')=='RETRACT' for e in events))
            self.assertEqual(next(e for e in reversed(events) if e.get('event')=='STEP_RESULT')['stage'],'CLOSE')
            self.assertEqual(len(adapter.link.writes),6*6)

    def test_allowed_closed_shortfall_does_not_block_delayed_shoulder_confirmation(self):
        adapter=DelayedReturnController(gripper_shortfall_pwm=58)
        result,events=self.run_return_fixture(adapter)
        self.assertTrue(result['ok'])
        returned=next(e for e in events if e.get('event')=='STEP_RESULT' and e.get('index')==9)
        self.assertTrue(returned['arrival_confirmation']['confirmed'])
        self.assertTrue(all(r['pwms']['5']==1642 for r in returned['arrival_confirmation']['readbacks']))
        self.assertEqual(len(adapter.link.writes),90)

    def test_hold_shortfall_does_not_relax_missing_stale_or_other_axis_checks(self):
        target=grasp.with_gripper(grasp.NEAR,grasp.CLOSED)
        raw=dict(enumerate(target));raw[5]=1642
        for axis,delta in ((0,1),(1,36),(2,36),(3,21),(4,1)):
            values=dict(raw);values[axis]+=delta
            with self.subTest(axis=axis),self.assertRaises(RuntimeError):
                grasp.check_snapshot(PWMReadbackSnapshot(values,time.monotonic(),1,False),target,dry_run=False)
        for values,stamp in (({k:v for k,v in raw.items() if k!=5},time.monotonic()),
                             (raw,time.monotonic()-2)):
            with self.assertRaises(RuntimeError):
                grasp.check_snapshot(PWMReadbackSnapshot(values,stamp,1,False),target,dry_run=False)

    def test_close_range_is_reported_without_opening_hardware_in_preview(self):
        with mock.patch.object(grasp,'ManualDistanceArmAdapter') as factory,contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(grasp.main(['5']),0)
        factory.assert_not_called()
        line=next(s for s in out.getvalue().splitlines() if s.startswith('DISTANCE_PLAN '))
        self.assertEqual(json.loads(line.split(' ',1)[1])['gripper_closed_readback_range_pwm'],[1620,1710])


if __name__ == '__main__':
    unittest.main()
