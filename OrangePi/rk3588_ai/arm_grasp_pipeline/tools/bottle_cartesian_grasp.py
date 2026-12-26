#!/usr/bin/env python3
"""Bottle tracking -> stable XYZ -> reachable Cartesian waypoints -> close/hold.

Adapt the sequence and pitch search from car_vision, using this arm's recorded
geometry, PWM limits, measured PRAD and existing RGB/depth guards. No ROS imports.
"""
from dataclasses import replace
import copy
import math
import sys

import numpy as np

from bottle_depth_grasp import TrackingBottleGraspDemo, main as run_grasp
from arm_grasp_pipeline.bottle_demo import BottleDemoStop, BottleDemoVision
from arm_grasp_pipeline.grasp_planner import plan_pregrasp
from arm_grasp_pipeline.target_depth import BBox, observe_depth_in_bbox


class CartesianBottleVision(BottleDemoVision):
    """Reject ROI depth that does not represent the projected centre pixel."""
    def _observe_depth(self, frame, bbox):
        depth = super()._observe_depth(frame, bbox)
        if not depth.ok:
            return depth
        u, v = (int(round(value)) for value in depth.pixel_xy)
        patch = frame.depth_m[max(0, v-6):v+6, max(0, u-6):u+6]
        height, width = patch.shape
        gates = {key: self.depth_cfg[key] for key in (
            'min_valid_count', 'min_valid_ratio', 'max_mad_m', 'max_iqr_m',
            'min_depth_m', 'max_depth_m') if key in self.depth_cfg}
        local = observe_depth_in_bbox(patch, BBox(0, 0, width, height),
                                     inner_ratio=1., mode='median', **gates)
        if not local.ok:
            return replace(depth, depth_m=None, quality_ok=False,
                           reason='target pixel depth rejected: '+local.reason)
        if abs(local.depth_m-depth.depth_m) > .015:
            return replace(depth, depth_m=None, quality_ok=False, reason=(
                'ROI depth does not represent target pixel: {:.3f} vs {:.3f} m'
                .format(depth.depth_m, local.depth_m)))
        return depth


def select_pitch_profile(controller, lock, pwms):
    """Search a complete path before motion; never relax pose/step limits."""
    demo, frames, arm = controller.demo, controller.frames, controller.arm
    current = frames.base_tcp(arm.kin.forward_wrist_matrix_from_pwm(pwms[:4]), 'closed')
    first = plan_pregrasp(current, lock.grasp_point_base, lock.approach_direction_base,
        frames.T_wrist_tcp_closed, arm.kin,
        replace(controller.grasp, pregrasp_pitch_deg=demo.observable_pregrasp_pitch_deg),
        pwms, demo.observable_pregrasp_standoff_m, tcp_name='closed')
    # One state per pitch: the IK solver produces the same quantised pose
    # regardless of the incoming state. Keep its least-cost predecessor.
    states = [(0., first, ())]
    maximum_pitch = math.floor(demo.observable_pregrasp_pitch_deg)
    joint_bound = int(controller.config['closed_loop']['max_joint_pwm_step'])
    profile = demo.approach_profile_standoff_pitch
    if controller.max_stage == 'pregrasp':
        return profile
    for index, (standoff, preferred_pitch) in enumerate(profile):
        next_states = []
        # Future candidate FK is a prediction. Execution still reads new PRAD.
        predicted_positions = {previous.pitch_deg: frames.base_tcp(
            arm.kin.forward_wrist_matrix_from_pwm(previous.servo_pwms[:4]), 'closed')[:3, 3]
            for cost, previous, path in states}
        pitches = [0] if standoff <= demo.horizontal_only_from_standoff_m else range(maximum_pitch+1)
        for pitch in pitches:
            try:
                candidate = plan_pregrasp(current, lock.grasp_point_base,
                    lock.approach_direction_base, frames.T_wrist_tcp_closed, arm.kin,
                    replace(controller.grasp, pregrasp_pitch_deg=float(pitch)), pwms,
                    standoff, duration_ms=demo.near_step_duration_ms, tcp_name='closed')
            except ValueError:
                continue
            predecessors = []
            for cost, previous, path in states:
                previous_requested_pitch = path[-1][1] if path else demo.observable_pregrasp_pitch_deg
                if not 0 <= previous_requested_pitch-pitch <= 5:
                    continue
                delta = max(abs(candidate.servo_pwms[j]-previous.servo_pwms[j]) for j in range(4))
                if delta > joint_bound:
                    continue
                advance = np.asarray(candidate.xyz_m)-predicted_positions[previous.pitch_deg]
                if not demo.near_min_step_m <= np.linalg.norm(advance) <= .010+1e-9:
                    continue
                if standoff <= demo.horizontal_only_from_standoff_m and abs(advance[2]) > .001:
                    continue
                # Retain the old profile wherever it is reachable; search
                # alternatives only to avoid its IK/quantisation discontinuity.
                score = cost+(pitch-preferred_pitch)**2+delta*.0001
                predecessors.append((score, candidate, path+((standoff, float(pitch)),)))
            if predecessors:
                next_states.append(min(predecessors, key=lambda item: item[0]))
        if not next_states:
            raise BottleDemoStop('Cartesian pitch search has no complete path at step {} '
                                 '(standoff {:.3f} m)'.format(index+1, standoff))
        states = next_states
    return min(states, key=lambda item: item[0])[2]


class CartesianBottleGraspDemo(TrackingBottleGraspDemo):
    """Use the accepted tracker and guarded execution with a reachable profile."""
    def _center(self):
        # The close, tall bottle overshot with 60 PWM / 1.2 PWM-per-pixel.
        # Reuse the tracker with bounded gains in this grasp stage only.
        original = self.config
        self.config = copy.deepcopy(original)
        center = self.config['visual_centering']
        center['max_pwm_step'] = min(center['max_pwm_step'], 20)
        center['pitch_pwm_per_px'] = min(center['pitch_pwm_per_px'], .3)
        try:
            return super()._center()
        finally:
            self.config = original

    def _preflight_profile(self, lock):
        snapshot = self._snapshot()
        profile = select_pitch_profile(self, lock, snapshot.ordered())
        self.demo = replace(self.demo, approach_profile_standoff_pitch=tuple(profile))
        # Include the last insertion and all old limits before the first move.
        super()._preflight_profile(lock)
        self._log('cartesian_profile_selected', source='car_vision sequence/pitch search',
                  approach_profile=list(profile), real_motion_sent=False)


def main(argv=None):
    return run_grasp(argv, controller_type=CartesianBottleGraspDemo,
                     vision_type=CartesianBottleVision,
                     max_stages=('center', 'pregrasp', 'approach', 'close'))


if __name__ == '__main__':
    raise SystemExit(main())
