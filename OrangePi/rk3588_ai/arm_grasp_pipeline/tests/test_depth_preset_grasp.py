from dataclasses import replace
import math
from pathlib import Path
import time
import unittest
from unittest import mock

import numpy as np

from arm_grasp_pipeline import depth_preset_grasp as presets
from arm_grasp_pipeline import visual_manual_grasp as vision
from arm_grasp_pipeline.serial_servo_adapter import PWMReadbackSnapshot
from arm_grasp_pipeline.tools import manual_distance_grasp as manual
from arm_grasp_pipeline.target_depth import BBox


def snapshot(pose=presets.OBSERVATION):
    return PWMReadbackSnapshot(dict(enumerate(pose)), time.monotonic(), 1, True)


class PresetTests(unittest.TestCase):
    def setUp(self):
        self.policy = presets.DepthPresets()
        self.knots = manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')

    def test_taught_bands_and_continuous_bridge(self):
        for z,distance in ((.23,5.25),(.235,5.25),(.24,5.25),
                            (.245,6.5625),(.25,7.875),(.255,9.1875),
                            (.26,10.5),(.264,10.5),(.268,10.5)):
            estimate=self.policy.estimate([0,0,z])
            self.assertAlmostEqual(estimate.distance_cm,distance)
            self.assertTrue(estimate.in_range)
        for z in (.17,.20,.2299999,.2680001,.274,.28,.30,.35,.8):
            estimate=self.policy.estimate([0,0,z])
            self.assertFalse(estimate.in_range)
            self.assertTrue(math.isnan(estimate.distance_cm))
        for point in ([0,0,.169],[0,0,float('nan')],[0,0,float('inf')],[.3]):
            with self.assertRaises(ValueError):
                self.policy.estimate(point)

    def test_old_near_and_gripper_closed_are_not_observation(self):
        for pose in (manual.NEAR,presets.OBSERVATION[:5]+(1700,)):
            with self.assertRaises(RuntimeError):
                self.policy.check_pose(snapshot(pose),True)
        self.assertEqual(self.policy.check_pose(snapshot(presets.observation_pose(1200)),True)[0],1200)

    def test_side_mapping_uses_symmetric_pre_correction_yaw_and_own_upper_limit(self):
        for offset, correction, limit in ((0, 0., .268), (50, 0., .268),
                                          (150, 1.25, .2805), (250, 2.5, .293),
                                          (700, 2.5, .293)):
            for base in (1500-offset, 1500+offset):
                with self.subTest(base=base):
                    near = self.policy.estimate([0, 0, .23], base)
                    self.assertEqual(near.distance_cm, 5.25)
                    self.assertEqual(near.side_reduction_cm, 0.)
                    self.assertFalse(self.policy.estimate([0, 0, .22999], base).in_range)
                    mid = self.policy.estimate([0, 0, .25], base)
                    self.assertAlmostEqual(mid.distance_cm, 7.875-correction)
                    self.assertAlmostEqual(mid.max_depth_cm, limit*100)
                    far = self.policy.estimate([0, 0, limit], base)
                    self.assertTrue(far.in_range)
                    self.assertAlmostEqual(far.distance_cm, 10.5)
                    self.assertFalse(self.policy.estimate([0, 0, limit+.000001], base).in_range)

    def test_side_depth_is_monotonic_through_old_limit_and_shortens_existing_targets(self):
        for base in (1200, 1350, 1450, 1650, 1800):
            previous = 5.25
            for tick in range(2300, 2931):
                z = tick / 10000.
                estimate = self.policy.estimate([0, 0, z], base)
                if not estimate.in_range:
                    self.assertGreater(z, .268)
                    continue
                self.assertTrue(previous <= estimate.distance_cm <= 10.5)
                self.assertLess(estimate.distance_cm-previous, .027)
                if z <= .268:
                    self.assertLessEqual(estimate.distance_cm, self.policy.estimate([0, 0, z]).distance_cm)
                previous = estimate.distance_cm
        for z, expected in ((.26, 8.), (.268, 8.), (.28, 9.2), (.293, 10.5)):
            self.assertAlmostEqual(self.policy.estimate([0, 0, z], 1200).distance_cm, expected)

    def test_side_settings_are_bounded_and_can_restore_center_mapping(self):
        disabled = presets.DepthPresets(side_correction_cm=0.)
        for z in (.23, .245, .25, .268, .269, .293):
            center = self.policy.estimate([0, 0, z])
            side = disabled.estimate([0, 0, z], 1800)
            self.assertEqual(side.in_range, center.in_range)
            if side.in_range:
                self.assertEqual(side.distance_cm, center.distance_cm)
        for settings in (dict(side_correction_cm=float('nan')), dict(side_correction_cm=3.1),
                         dict(side_correction_cm=-1), dict(side_start_pwm=-1),
                         dict(side_full_pwm=50), dict(side_full_pwm=701)):
            with self.assertRaises(ValueError):
                presets.DepthPresets(**settings)
        for pwm in (799, 2401, 1500.1):
            with self.assertRaises(ValueError):
                self.policy.estimate([0, 0, .25], pwm)

    def test_float32_depth_from_sensor_includes_last_millimetre_only(self):
        for base, last_mm in ((1500, 268), (1200, 293), (1800, 293)):
            z, outside = np.array([last_mm, last_mm+1], dtype=np.float32) * .001
            accepted = self.policy.estimate([0, 0, z], base)
            self.assertTrue(accepted.in_range)
            self.assertEqual(accepted.point_on_path[2], float(z))
            self.assertFalse(self.policy.estimate([0, 0, outside], base).in_range)

    def test_extra_reach_adds_half_cm_without_extending_the_taught_limit(self):
        for identified,executed in ((5.25,5.75),(7.875,8.375),(9.,9.5),(9.5,10.),(10.,10.5),(10.25,10.5),(10.5,10.5)):
            self.assertEqual(presets.execution_distance(identified),executed)
        for invalid in (-1.,5.24999,10.50001,11.5,float('nan'),float('inf')):
            with self.assertRaises(ValueError):presets.execution_distance(invalid)

    def test_extra_reach_is_not_applied_again_inside_the_plan_builder(self):
        final_distance=presets.execution_distance(8.)
        plan=presets.grasp_plan(final_distance,1200,self.knots)
        close=next(s for s in plan if s.stage=='CLOSE')
        expected=manual.with_gripper(manual.with_base(manual.target_pose(8.5,self.knots),1233),1700)
        self.assertEqual(close.pwms,expected)

    def test_entire_camera_interval_has_no_gaps_and_is_monotonic(self):
        distances=[]
        for tick in range(2300,2681):
            estimate=self.policy.estimate([0,0,tick/10000.])
            self.assertTrue(estimate.in_range)
            self.assertTrue(5.25<=estimate.distance_cm<=10.5)
            distances.append(estimate.distance_cm)
        self.assertEqual(distances,sorted(distances))
        self.assertEqual((distances[0],distances[-1]),(5.25,10.5))

    def test_recorded_successful_restore_is_accepted_by_both_gates(self):
        # Real 2026-10-25 10:14 restore: Servo001 was 1903 vs target 1909.
        pose=(1500,1903,1968,620,1500,1112)
        state=snapshot(pose)
        self.assertEqual(manual.check_snapshot(state,presets.OBSERVATION,dry_run=True),pose)
        self.assertEqual(self.policy.check_pose(state,True),pose)

    def test_manual_arrival_boundaries_are_preserved_exactly(self):
        for axis in (1,2,3,4,5):
            target=presets.OBSERVATION[axis]
            low,high=manual.axis_readback_bounds(axis,target)
            for value in (low,high):
                pose=list(presets.OBSERVATION); pose[axis]=value
                self.assertEqual(self.policy.check_pose(snapshot(pose),True),tuple(pose))
            for value in (low-1,high+1):
                pose=list(presets.OBSERVATION); pose[axis]=value
                with self.assertRaises(RuntimeError):
                    self.policy.check_pose(snapshot(pose),True)

    def test_stale_incomplete_and_simulated_feedback_rejected(self):
        for state,dry in ((replace(snapshot(),monotonic_timestamp=time.monotonic()-2),True),
                          (replace(snapshot(),pwms={0:1500}),True),(snapshot(),False)):
            with self.assertRaises(RuntimeError):
                self.policy.check_pose(state,dry)

    def test_observation_validator_does_not_expand_manual_limits(self):
        self.assertEqual(presets.validate_observation_pose(presets.OBSERVATION),presets.OBSERVATION)
        for pose in (manual.NEAR,presets.OBSERVATION[:3]+(621,1500,1112),
                     (799,)+presets.OBSERVATION[1:]):
            with self.assertRaises(ValueError):
                presets.validate_observation_pose(pose)
        with self.assertRaises(ValueError):
            manual.validate_pose(presets.OBSERVATION)

    def test_plan_keeps_manual_approach_then_uses_held_waypoint_at_every_direction(self):
        for distance in (5.25,5.5,6.5625,7.875,9.1875,10.5):
            for base in (800,1200,1500,2367):
                grasp_base=base+33
                original = tuple(replace(s,duration_ms=presets.fast_duration(s.duration_ms)) for s in
                                 manual.build_plan(distance,self.knots,5000,grasp_base))
                first = next(i for i,s in enumerate(original) if s.stage=='NEAR_OPEN')
                close = next(i for i,s in enumerate(original) if s.stage=='CLOSE')
                folded = next(i for i,s in enumerate(original) if s.stage=='RETURN_CLOSED')
                plan = presets.grasp_plan(distance,base,self.knots)
                self.assertEqual(plan[0].stage,'YAW_COMPENSATE_OPEN')
                self.assertEqual(plan[0].command_axes,(0,))
                self.assertEqual(plan[0].pwms,presets.observation_pose(grasp_base))
                self.assertEqual(plan[1].pwms,manual.with_base(manual.SEARCH,grasp_base))
                via_index=next(i for i,s in enumerate(plan) if s.stage=='RETURN_VIA_CLOSED')
                self.assertEqual(plan[2:via_index],original[first:close+1])
                self.assertEqual(plan[via_index].pwms,(grasp_base,1386,2000,1200,1500,1700))
                self.assertEqual(plan[via_index].duration_ms,2500)
                self.assertFalse(plan[via_index].bounded_step)  # Taught transform, like SEARCH/NEAR.
                self.assertEqual(plan[via_index+1:],original[folded:])
                self.assertFalse(any(s.stage=='RETRACT' for s in plan))
                self.assertTrue(any(s.stage=='RETRACT' for s in original))  # Manual route stays.
                for step in plan[via_index:]:
                    self.assertEqual(step.pwms[5],1700)
                    if step.stage!='BASE_RECENTER_CLOSED':self.assertEqual(step.pwms[0],grasp_base)
                    manual.validate_pose(step.pwms)
                self.assertEqual(plan[-1].pwms,manual.with_gripper(manual.SEARCH,1700))

    def test_outside_continuous_grasp_range_rejected(self):
        for distance in (0.,5.24999,10.50001,11.,float('nan'),float('inf')):
            with self.assertRaises(ValueError):
                presets.grasp_plan(distance,1500,self.knots)

    def test_user_waypoint_readback_1653_preserves_closed_1700_target(self):
        expected=manual.with_base(presets.RETURN_VIA_CLOSED,1233)
        actual=expected[:5]+(1653,)
        self.assertEqual(presets.check_return_snapshot(snapshot(actual),expected,dry_run=True),actual)
        self.assertEqual(manual.check_snapshot(snapshot(actual),expected,dry_run=True),actual)
        plan=presets.grasp_plan(5.25,1200,self.knots)
        close=next(i for i,s in enumerate(plan) if s.stage=='CLOSE')
        self.assertEqual(plan[close+1].pwms,expected)
        self.assertTrue(all(s.pwms[5]==1700 for s in plan[close:]))

    def test_identity_loss_during_fold_does_not_abort_latched_plan(self):
        guard=vision.IdentityGuard()
        guard.update(1,time.monotonic(),True,[0,0,.28])
        events=[]
        adapter=manual.ManualDistanceArmAdapter(dry_run=True,initial_pwms=presets.OBSERVATION)
        def emit(event):
            events.append(event)
            if event['event']=='STEP_CONFIRMED':
                guard.update(1,time.monotonic(),False)
        try:
            with mock.patch.object(guard,'require',wraps=guard.require) as require:
                result=presets.run_grasp(adapter,presets.grasp_plan(5.25,1500,self.knots),1500,
                    emit,guard,1,reference_point=[0,0,.28],
                    start_validator=lambda s:self.policy.check_pose(s,True))
                self.assertEqual(require.call_count,1)
                self.assertTrue(result['ok'])
        finally:
            adapter.close()
        stages=[e['stage'] for e in events if e['event']=='STEP_START']
        self.assertEqual(stages[:3],['YAW_COMPENSATE_OPEN','OBSERVATION_TO_SEARCH_OPEN','NEAR_OPEN'])
        self.assertEqual(stages.count('CLOSE'),1)
        self.assertEqual(result['final_pwms'],list(manual.with_gripper(manual.SEARCH,1700)))

    def test_depth_and_identity_changes_after_latch_do_not_change_selected_plan(self):
        guard=vision.IdentityGuard(); guard.update(1,time.monotonic(),True,[0,0,.28])
        events=[]
        adapter=manual.ManualDistanceArmAdapter(dry_run=True,initial_pwms=presets.OBSERVATION)
        def emit(event):
            events.append(event)
            if event['event']=='STEP_CONFIRMED':
                guard.update(99,time.monotonic(),False,[0,0,.8])
        try:
            with mock.patch.object(presets.DepthPresets,'estimate',side_effect=AssertionError('depth refreshed')):
                result=presets.run_grasp(adapter,presets.grasp_plan(5.25,1500,self.knots),1500,
                                        emit,guard,1,reference_point=[0,0,.28])
        finally:
            adapter.close()
        self.assertTrue(result['ok'])
        close=next(e for e in events if e['event']=='STEP_START' and e['stage']=='CLOSE')
        self.assertEqual(tuple(close['pwms']),manual.with_gripper(
            manual.with_base(manual.target_pose(5.25,self.knots),1533),1700))

    def test_stop_and_missing_identity_send_no_motion(self):
        for stopped in (lambda:True,lambda:False):
            events=[]
            adapter=manual.ManualDistanceArmAdapter(dry_run=True,initial_pwms=presets.OBSERVATION)
            try:
                with self.assertRaises(RuntimeError):
                    presets.run_grasp(adapter,presets.grasp_plan(10.5,1500,self.knots),1500,
                                      events.append,vision.IdentityGuard(),1,stopped)
            finally:
                adapter.close()
            self.assertFalse(any(e['event']=='STEP_START' for e in events))

    def test_every_motion_failure_stops_without_retry_or_next_step(self):
        class FaultArm(manual.ManualDistanceArmAdapter):
            def __init__(self,fail_at):
                super().__init__(dry_run=True,initial_pwms=presets.OBSERVATION)
                self.calls=0
                self.fail_at=fail_at
            def send_and_wait_readback(self,*args,**kwargs):
                self.calls+=1
                result=super().send_and_wait_readback(*args,**kwargs)
                return replace(result,readback_reached=False,reason='injected') if self.calls==self.fail_at else result
        plan=presets.grasp_plan(5.25,1500,self.knots)
        for fail_at in range(1,len(plan)+1):
            arm=FaultArm(fail_at)
            guard=vision.IdentityGuard()
            guard.update(1,time.monotonic(),True,[0,0,.28])
            try:
                with self.assertRaisesRegex(RuntimeError,'injected'):
                    presets.run_grasp(arm,plan,1500,lambda e:None,guard,1,reference_point=[0,0,.28])
                self.assertEqual(arm.calls,fail_at)
            finally:
                arm.close()


class YawCompensationTests(unittest.TestCase):
    def test_left_direction_and_delta_match_frozen_measured_configuration(self):
        import json
        cfg=json.loads((Path(manual.__file__).parents[1]/'config/arm_grasp_default.json').read_text())
        cal=cfg['joint_pwm_calibration']
        self.assertEqual(cal['pwm_signs'][0],1)
        self.assertIn('left/CCW',cal['positive_directions'][0])
        self.assertAlmostEqual(cal['pwm_per_deg_by_joint'][0],presets.BASE_PWM_PER_DEG)
        self.assertEqual(presets.YAW_COMPENSATION_PWM,33)

    def test_boundaries_reject_incomplete_compensation_instead_of_clamping(self):
        self.assertEqual(presets.compensated_base(800),833)
        self.assertEqual(presets.compensated_base(2367),2400)
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        for base in (799,2368,2390,2400):
            with self.assertRaises(ValueError):presets.grasp_plan(5.25,base,knots)

    def test_only_base_moves_and_strict_arrival_rejects_a_skipped_correction(self):
        class OffsetArm(manual.ManualDistanceArmAdapter):
            calls=0
            def send_and_wait_readback(inner,assignments,*args,**kwargs):
                inner.calls+=1
                result=super().send_and_wait_readback(assignments,*args,**kwargs)
                self.assertEqual(assignments,{0:1533})
                pose=dict(result.snapshot.pwms);pose[0]+=offset
                return replace(result,snapshot=replace(result.snapshot,pwms=pose))
        for offset in (-33,-3,-2,0,2,3):
            arm=OffsetArm(dry_run=True,initial_pwms=presets.OBSERVATION)
            step=manual.Step('YAW_COMPENSATE_OPEN',presets.observation_pose(1533),50,True,(0,))
            try:
                if abs(offset)>2:
                    with self.assertRaises(RuntimeError):
                        presets.execute_grasp_step(arm,step,presets.OBSERVATION,lambda e:None)
                else:
                    state=presets.execute_grasp_step(arm,step,presets.OBSERVATION,lambda e:None)
                    self.assertEqual(state.ordered()[1:],presets.OBSERVATION[1:])
                self.assertEqual(arm.calls,1)
            finally:arm.close()

    def test_stop_after_compensation_prevents_fold_approach_and_close(self):
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        arm=manual.ManualDistanceArmAdapter(dry_run=True,initial_pwms=presets.OBSERVATION)
        guard=vision.IdentityGuard();guard.update(1,time.monotonic(),True,[0,0,.237])
        events=[];stopped=False
        def emit(event):
            nonlocal stopped
            events.append(event)
            if event['event']=='STEP_CONFIRMED':stopped=True
        try:
            with self.assertRaisesRegex(RuntimeError,'operator_stop'):
                presets.run_grasp(arm,presets.grasp_plan(5.25,1500,knots),1500,emit,guard,1,
                                  lambda:stopped,reference_point=[0,0,.237])
            self.assertEqual([e['stage'] for e in events if e['event']=='STEP_START'],['YAW_COMPENSATE_OPEN'])
        finally:arm.close()

    def test_compensation_cannot_change_other_axes_or_skip_bounded_step(self):
        step=manual.Step('YAW_COMPENSATE_OPEN',presets.observation_pose(1533),50,True,(0,))
        arm=manual.ManualDistanceArmAdapter(dry_run=True,initial_pwms=presets.OBSERVATION)
        try:
            with mock.patch.object(arm,'send_and_wait_readback',wraps=arm.send_and_wait_readback) as send:
                for bad in (replace(step,command_axes=(0,1)),replace(step,bounded_step=False),
                            replace(step,duration_ms=101),replace(step,pwms=presets.observation_pose(1532))):
                    with self.assertRaises(ValueError):
                        presets.execute_grasp_step(arm,bad,presets.OBSERVATION,lambda e:None)
                send.assert_not_called()
        finally:arm.close()


class MotionSpeedTests(unittest.TestCase):
    def test_actual_servo_frames_are_halved_including_shortened_small_joint_moves(self):
        import re
        cases=((manual.SEARCH,dict(enumerate(manual.NEAR)),5000),
               (manual.NEAR,{0:1500,1:750,2:2050,3:2125,4:1500,5:1112},1000),
               (presets.OBSERVATION,{0:1533},100),
               (presets.OBSERVATION,{0:1501},100),
               (manual.SEARCH,{0:1600},1667))
        def command(adapter_type,initial,assignments,duration):
            arm=adapter_type(dry_run=True,initial_pwms=initial)
            try:
                arm.set_motion_reference(snapshot(initial))
                result=arm.send_and_wait_readback(assignments,duration,required_ids=range(6))
                self.assertTrue(result.ok)
                times={int(a):int(t) for a,t in re.findall(r'#(\d{3})P\d{4}T(\d{4})!',result.command)}
                self.assertEqual(times,arm.last_axis_durations)
                return times
            finally:arm.close()
        for initial,assignments,original_ms in cases:
            with self.subTest(assignments=assignments,duration=original_ms):
                old=command(manual.ManualDistanceArmAdapter,initial,assignments,original_ms)
                fast=command(presets.SpeedArmAdapter,initial,assignments,max(20,original_ms//2))
                self.assertEqual(fast,{axis:max(20,ms//2) for axis,ms in old.items()})
        self.assertEqual(presets.INITIAL_RESTORE_MS,2500)
        self.assertEqual(presets.RETURN_VIA_MS,2500)
        self.assertEqual((presets.YAW_COMPENSATION_MS,presets.YAW_FOLLOW_MS),(50,50))

    def test_transport_wait_is_halved_but_frame_gaps_and_readback_are_preserved(self):
        from types import SimpleNamespace
        packets=[];reads=[]
        arm=presets.SpeedArmAdapter(dry_run=False,motion_settle_s=.2)
        arm._ser=SimpleNamespace(write=lambda data:(packets.append(bytes(data)) or len(data)),
                                 flush=lambda:None,close=lambda:None)
        state=replace(snapshot(manual.SEARCH),simulated=False)
        def read(*a,**k):
            reads.append(True)
            return replace(snapshot(manual.NEAR),simulated=False)
        try:
            arm.set_motion_reference(state)
            with mock.patch.object(arm,'read_required_pwms',side_effect=read),mock.patch('time.sleep') as sleep:
                result=arm.send_and_wait_readback(dict(enumerate(manual.NEAR)),2500,required_ids=range(6))
            self.assertTrue(result.ok)
            self.assertEqual(len(packets),6)
            self.assertEqual(len(reads),1)
            self.assertEqual([call.args[0] for call in sleep.call_args_list],[.04]*5+[2.7])
            self.assertIn(b'#002P2400T0330!',packets)
        finally:arm.close()


class ExtraReachSlowTests(unittest.TestCase):
    def setUp(self):
        self.knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')

    def test_only_additional_reach_is_split_after_the_exact_nominal_target(self):
        for estimated in (5.25,7.875,10.,10.25,10.5):
            for base in (800,1500,2367):
                final=presets.execution_distance(estimated)
                old=presets.grasp_plan(final,base,self.knots)
                plan=presets.grasp_plan(final,base,self.knots,estimated_distance_cm=estimated)
                extra=[s for s in plan if s.stage==presets.EXTRA_REACH_STAGE]
                if estimated==final:
                    self.assertEqual(plan,old)
                    self.assertEqual(extra,[])
                    continue
                self.assertEqual(len(extra),1)
                index=plan.index(extra[0])
                nominal=manual.with_base(manual.target_pose(estimated,self.knots),base+33)
                self.assertEqual(plan[index-1].pwms,nominal)
                self.assertEqual(extra[-1].pwms,manual.with_base(manual.target_pose(final,self.knots),base+33))
                self.assertEqual(extra[0].duration_ms,2*extra[0].normal_duration_ms)
                self.assertTrue(extra[0].bounded_step)
                ordinary=[s for s in plan if s.stage=='APPROACH']
                original=[s for s in old if s.stage=='APPROACH']
                self.assertEqual(ordinary[:-1],original[:len(ordinary)-1])
                self.assertEqual(ordinary[-1].duration_ms,original[-1].duration_ms)
                close=next(i for i,s in enumerate(plan) if s.stage=='CLOSE')
                old_close=next(i for i,s in enumerate(old) if s.stage=='CLOSE')
                self.assertEqual(plan[close:],old[old_close:])
                previous=manual.with_base(manual.NEAR,base+33)
                for step in [s for s in plan if s.stage in ('APPROACH',presets.EXTRA_REACH_STAGE)]:
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(previous,step.pwms)),85)
                    self.assertEqual(step.pwms[5],1112)
                    previous=step.pwms

    def test_inconsistent_locked_and_execution_distances_are_rejected(self):
        for final,estimated in ((10.5,5.25),(5.75,8.),(10.5,float('nan'))):
            with self.assertRaises(ValueError):
                presets.grasp_plan(final,1500,self.knots,estimated_distance_cm=estimated)

    def test_extra_servo_t_values_double_and_the_next_close_is_not_slowed(self):
        for estimated in (5.25,10.25):
            plan=presets.grasp_plan(presets.execution_distance(estimated),1500,self.knots,
                                   estimated_distance_cm=estimated)
            extra=next(s for s in plan if s.stage==presets.EXTRA_REACH_STAGE)
            nominal=manual.with_base(manual.target_pose(estimated,self.knots),1533)
            normal=manual.Step('APPROACH',extra.pwms,extra.normal_duration_ms,True)
            close=next(s for s in plan if s.stage=='CLOSE')
            a=presets.SpeedArmAdapter(dry_run=True,initial_pwms=nominal)
            b=presets.SpeedArmAdapter(dry_run=True,initial_pwms=nominal)
            try:
                presets.execute_grasp_step(a,normal,nominal,lambda e:None)
                normal_times=dict(a.last_axis_durations)
                presets.execute_grasp_step(b,extra,nominal,lambda e:None)
                self.assertEqual(b.last_axis_durations,{axis:ms*2 for axis,ms in normal_times.items()})
                self.assertIsNone(b._extra_reach_normal_ms)
                presets.execute_grasp_step(a,close,extra.pwms,lambda e:None)
                presets.execute_grasp_step(b,close,extra.pwms,lambda e:None)
                self.assertEqual(a.last_axis_durations,b.last_axis_durations)
            finally:a.close();b.close()

    def test_failed_extra_reach_stops_before_close_and_clears_slow_context(self):
        class FaultArm(presets.SpeedArmAdapter):
            def send_and_wait_readback(inner,*a,**k):
                slow=getattr(inner,'_extra_reach_normal_ms',None) is not None
                result=super().send_and_wait_readback(*a,**k)
                return replace(result,readback_reached=False,reason='extra reach failure') if slow else result
        arm=FaultArm(dry_run=True,initial_pwms=presets.OBSERVATION)
        events=[];guard=vision.IdentityGuard();guard.update(1,time.monotonic(),True,[0,0,.237])
        try:
            with self.assertRaisesRegex(RuntimeError,'extra reach failure'):
                presets.run_grasp(arm,presets.grasp_plan(5.75,1500,self.knots,estimated_distance_cm=5.25),
                                  1500,events.append,guard,1,reference_point=[0,0,.237])
            starts=[e['stage'] for e in events if e['event']=='STEP_START']
            self.assertEqual(starts[-1],presets.EXTRA_REACH_STAGE)
            self.assertEqual(starts.count(presets.EXTRA_REACH_STAGE),1)
            self.assertNotIn('CLOSE',starts)
            self.assertIsNone(arm._extra_reach_normal_ms)
        finally:arm.close()


class PresetStationaryTests(unittest.TestCase):
    def test_transparent_bottom_jitter_uses_real_top_width_and_depth(self):
        stable=presets.StationaryWindow()
        old=vision.StationaryWindow()
        for i in range(22):
            box=BBox(244,27+(i%2),390,380 if i%2 else 435,.9,'bottle')
            point=[.002,box.center[1]*.0004,.237]
            ready=stable.add(1,10+i*.1,point,box,1489)
            old_ready=old.add(1,10+i*.1,point,box,1489)
        self.assertTrue(ready)
        self.assertFalse(old_ready)
        self.assertFalse(stable.evidence()['bbox_bottom_used_for_stationarity'])
        self.assertGreater(stable.evidence()['max_jitter_m'],.004)  # Preserve raw evidence.

    def test_real_motion_or_base_drift_cannot_pass(self):
        for kind in ('top','x','depth','width','base'):
            stable=presets.StationaryWindow()
            for i in range(30):
                box=BBox(244+(i if kind=='x' else 0),27+(i if kind=='top' else 0),
                         390+(i if kind=='x' else 2*i if kind=='width' else 0),435,.9,'bottle')
                ready=stable.add(1,10+i*.1,[.002,0,.237+(i*.001 if kind=='depth' else 0)],
                                 box,1489+(i if kind=='base' else 0))
                self.assertFalse(ready,kind)

    def test_identity_gap_and_nonfinite_reset(self):
        stable=presets.StationaryWindow(); box=BBox(244,27,390,435,.9,'bottle')
        for i in range(10): stable.add(1,10+i*.1,[0,0,.237],box,1489)
        self.assertFalse(stable.add(2,11,[0,0,.237],box,1489))
        self.assertEqual(len(stable.rows),1)
        self.assertFalse(stable.add(2,12,[0,0,.237],box,1489))
        self.assertEqual(len(stable.rows),1)
        self.assertFalse(stable.add(2,12.1,[0,0,float('nan')],box,1489))
        self.assertEqual(stable.rows,[])


class HeldReturnToleranceTests(unittest.TestCase):
    expected=(1489,770,2190,2235,1500,1700)
    target=(1489,780,2260,2290,1500,1700)

    def test_wrist_boundaries_preserve_other_manual_bounds(self):
        for delta in (-25,-21,21,25):
            pose=list(self.expected); pose[3]+=delta
            self.assertEqual(presets.check_return_snapshot(snapshot(pose),self.expected,dry_run=True),tuple(pose))
        for delta in (-26,26):
            pose=list(self.expected); pose[3]+=delta
            with self.assertRaises(RuntimeError):
                presets.check_return_snapshot(snapshot(pose),self.expected,dry_run=True)
        for axis in (0,1,2,4,5):
            low,high=manual.axis_readback_bounds(axis,self.expected[axis])
            for value in (low-1,high+1):
                pose=list(self.expected); pose[axis]=value
                with self.assertRaises(RuntimeError):
                    presets.check_return_snapshot(snapshot(pose),self.expected,dry_run=True)
        pose=list(self.expected); pose[0]=1501
        with self.assertRaises(RuntimeError):
            presets.check_return_snapshot(snapshot(pose),(1500,)+self.expected[1:],dry_run=True)

    def test_invalid_feedback_and_open_target_rejected(self):
        for state,dry in ((replace(snapshot(self.expected),pwms={0:1489}),True),
                (replace(snapshot(self.expected),monotonic_timestamp=time.monotonic()-2),True),
                (snapshot(self.expected),False)):
            with self.assertRaises(RuntimeError):
                presets.check_return_snapshot(state,self.expected,dry_run=dry)
        with self.assertRaises(ValueError):
            presets.check_return_snapshot(snapshot(self.expected),self.expected[:5]+(1112,),dry_run=True)

    def arm(self,delta=-21):
        class OffsetArm(manual.ManualDistanceArmAdapter):
            def __init__(inner):
                pose=list(self.expected); pose[3]-=21; pose[5]=1638
                super().__init__(dry_run=True,initial_pwms=pose)
                inner.calls=0
            def send_and_wait_readback(inner,*args,**kwargs):
                inner.calls+=1
                result=super().send_and_wait_readback(*args,**kwargs)
                pose=dict(result.snapshot.pwms); expected_wrist=pose[3]; pose[3]+=delta
                inner._dry_run_pwms.update(pose)
                state=replace(result.snapshot,pwms=pose)
                return replace(result,snapshot=state,readback_reached=False,
                    mismatches={3:dict(expected_pwm=expected_wrist,actual_pwm=pose[3],delta_pwm=abs(delta))},
                    reason='injected PRAD wrist mismatch')
        return OffsetArm()

    def test_recorded_preflight_and_post_motion_21_pwm_both_pass_only_return(self):
        arm=self.arm(); events=[]
        step=manual.Step('RETRACT',self.target,1000,True)
        try:
            final=presets.execute_grasp_step(arm,step,self.expected,events.append)
            self.assertEqual(final.pwms[3],self.target[3]-21)
            self.assertEqual(arm.calls,1)
        finally: arm.close()
        accepted=next(e for e in events if e['event']=='ENTRY_TOLERANCE_ACCEPTED')
        self.assertEqual(accepted['actual_pwm'],2269)
        self.assertEqual(accepted['tolerance_pwm'],25)
        strict=self.arm()
        try:
            with self.assertRaises(RuntimeError):
                vision.execute_step(strict,step,self.expected,lambda e:None)
            self.assertEqual(strict.calls,0)  # Old/manual/NEAR policy stays +/-20.
        finally: strict.close()

    def test_26_pwm_after_motion_stops_without_retry(self):
        arm=self.arm(-26)
        try:
            with self.assertRaises(RuntimeError):
                presets.execute_grasp_step(arm,manual.Step('RETRACT',self.target,1000,True),
                                           self.expected,lambda e:None)
            self.assertEqual(arm.calls,1)
        finally: arm.close()

    def test_complete_grasp_return_fold_and_recenter_share_the_scoped_policy(self):
        class ReturnOffsetArm(manual.ManualDistanceArmAdapter):
            stage=''; goal=None
            def send_and_wait_readback(inner,*args,**kwargs):
                result=super().send_and_wait_readback(*args,**kwargs)
                if inner.stage not in presets.HELD_RETURN_STAGES:
                    return result
                pose=dict(result.snapshot.pwms); pose[3]=inner.goal[3]-25
                inner._dry_run_pwms.update(pose)
                return replace(result,snapshot=replace(result.snapshot,pwms=pose),readback_reached=False,
                    mismatches={3:dict(expected_pwm=inner.goal[3],actual_pwm=pose[3],delta_pwm=25)},
                    reason='simulated held-return wrist offset')
        knots=manual.load_knots(Path(manual.__file__).parents[1]/'config/manual_distance_grasp.json')
        for base,cm in ((1200,5.25),(1500,7.875),(2367,10.5)):
            arm=ReturnOffsetArm(dry_run=True,initial_pwms=presets.observation_pose(base)); events=[]
            guard=vision.IdentityGuard(); guard.update(1,time.monotonic(),True,[0,0,.28])
            def emit(event):
                events.append(event)
                if event['event']=='STEP_START': arm.stage=event['stage']; arm.goal=event['pwms']
            try:
                result=presets.run_grasp(arm,presets.grasp_plan(cm,base,knots),base,emit,guard,1,
                                        reference_point=[0,0,.28])
                self.assertTrue(result['ok'])
                self.assertEqual(result['final_pwms'][0],1500)
                self.assertEqual(result['final_pwms'][3],manual.SEARCH[3]-25)
                self.assertEqual(result['final_pwms'][5],1700)
                accepted={e['stage'] for e in events if e['event']=='ENTRY_TOLERANCE_ACCEPTED'}
                self.assertEqual(accepted,{'RETURN_VIA_CLOSED','RETURN_CLOSED','BASE_RECENTER_CLOSED'})
            finally: arm.close()

    def test_write_fault_or_missing_feedback_is_never_promoted(self):
        from arm_grasp_pipeline.serial_servo_adapter import ServoCommandResult
        pose=list(self.target); pose[3]-=21
        result=ServoCommandResult('MOCK',True,True,False,False,time.monotonic(),
            replace(snapshot(pose),simulated=False),{3:dict(delta_pwm=21)},'PRAD mismatch')
        accepted,details=presets.accept_return_result(result,self.target,dry_run=False)
        self.assertTrue(accepted.ok)
        self.assertIs(accepted.snapshot,result.snapshot)
        for bad in (replace(result,command_written=False),replace(result,command_packed=False),
                    replace(result,mismatches={},reason='write failed'),replace(result,snapshot=None)):
            actual,details=presets.accept_return_result(bad,self.target,dry_run=False)
            self.assertIs(actual,bad)
            self.assertIsNone(details)

    def test_nonreturn_and_open_gripper_never_use_new_policy(self):
        for stage,gripper in (('APPROACH',1112),('CLOSE',1700),('RETRACT',1112)):
            arm=self.arm(); expected=self.expected[:5]+(gripper,); target=self.target[:5]+(gripper,)
            arm._dry_run_pwms[5]=gripper
            try:
                with self.assertRaises(RuntimeError):
                    presets.execute_grasp_step(arm,manual.Step(stage,target,1000,True),expected,lambda e:None)
                self.assertEqual(arm.calls,0)
            finally: arm.close()

    def test_original_120_pwm_actual_step_bound_still_applies(self):
        arm=self.arm(); target=list(self.target); target[3]=self.expected[3]-21+121
        try:
            with self.assertRaisesRegex(RuntimeError,'120 PWM'):
                presets.execute_grasp_step(arm,manual.Step('RETRACT',tuple(target),1000,True),
                                           self.expected,lambda e:None)
            self.assertEqual(arm.calls,0)
        finally: arm.close()


if __name__ == '__main__':
    unittest.main()
