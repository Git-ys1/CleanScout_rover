#!/usr/bin/env python3
"""Interactive bus-servo tuner for the mechanical-arm tracking pose.

Examples:
  python3 tools/arm_servo_tune.py
  python3 tools/arm_servo_tune.py --read 0-5
  python3 tools/arm_servo_tune.py --set 2=1900,3=900 --duration_ms 1200
  python3 tools/arm_servo_tune.py --nudge 2=-50,3=20
  python3 tools/arm_servo_tune.py --save-start-pose --ids 0-5
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


POSITION_RE = re.compile(r"#(?P<id>\d{3})P(?P<pwm>\d{4})!")
DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "arm_track_config.yaml"


def environment_dry_run() -> bool:
    return os.environ.get("ROBOT_DRY_RUN", "").strip().lower() in ("1", "true", "yes", "on")


class DryRunSerial:
    """In-memory protocol simulation. Values are not hardware readback."""

    simulated = True

    def __init__(self, positions=None):
        self.positions = dict(positions or {})
        self._rx = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    @property
    def in_waiting(self):
        return len(self._rx)

    def reset_input_buffer(self):
        self._rx.clear()

    def write(self, payload):
        command = payload.decode("ascii")
        print("[DRY-RUN] simulated=true tx={}".format(command))
        query = re.fullmatch(r"#(\d{3})PRAD!", command)
        if query:
            servo_id = int(query.group(1))
            if servo_id in self.positions:
                self._rx.extend("#{:03d}P{:04d}!".format(servo_id, self.positions[servo_id]).encode("ascii"))
        else:
            for match in re.finditer(r"#(\d{3})P(\d{4})T\d{4}!", command):
                self.positions[int(match.group(1))] = int(match.group(2))
        return len(payload)

    def flush(self):
        pass

    def read(self, size):
        data = bytes(self._rx[:size])
        del self._rx[:size]
        return data


def open_transport(args):
    if args.dry_run or environment_dry_run():
        driver = (load_yaml(Path(args.config).expanduser()) or {}).get("driver", {})
        positions = dict(enumerate(driver.get("hold_servo_pwms", [])))
        positions.update({int(k): int(v) for k, v in driver.get("tracking_pose_pwms", {}).items()})
        return DryRunSerial(positions)
    return open_serial(args.serial_port, args.baudrate, args.timeout)


def parse_ids(text: str) -> List[int]:
    result: List[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text, 10)
            end = int(end_text, 10)
            step = 1 if end >= start else -1
            result.extend(range(start, end + step, step))
        else:
            result.append(int(part, 10))
    for servo_id in result:
        if servo_id < 0 or servo_id > 253:
            raise ValueError("servo id out of range: {}".format(servo_id))
    return result


def parse_assignments(text: str) -> Dict[int, int]:
    result: Dict[int, int] = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError("assignment must look like 2=2000")
        key, value = part.split("=", 1)
        servo_id = int(key.strip(), 10)
        pwm = int(value.strip(), 10)
        if servo_id < 0 or servo_id > 253:
            raise ValueError("servo id out of range: {}".format(servo_id))
        if pwm < 500 or pwm > 2500:
            raise ValueError("pwm out of safe tuning range 500..2500: {}".format(pwm))
        result[servo_id] = pwm
    if not result:
        raise ValueError("no assignments found")
    return result


def parse_deltas(text: str) -> Dict[int, int]:
    """Parse signed PWM increments used by the nudge command."""
    result: Dict[int, int] = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError("delta must look like 2=-50")
        key, value = part.split("=", 1)
        servo_id = int(key.strip(), 10)
        delta = int(value.strip(), 10)
        if servo_id < 0 or servo_id > 253:
            raise ValueError("servo id out of range: {}".format(servo_id))
        if delta < -1000 or delta > 1000:
            raise ValueError("nudge delta out of safe range -1000..1000: {}".format(delta))
        result[servo_id] = delta
    if not result:
        raise ValueError("no deltas found")
    return result


def apply_delta(base_pwm: int, delta: int) -> int:
    target = int(base_pwm) + int(delta)
    if target < 500 or target > 2500:
        raise ValueError("nudged pwm out of safe tuning range 500..2500: {}".format(target))
    return target


def hex_bytes(payload: bytes) -> str:
    return " ".join("{:02x}".format(byte) for byte in payload)


def read_response(serial_obj, timeout_s: float = 0.8, idle_s: float = 0.08) -> bytes:
    end_time = time.time() + timeout_s
    last_rx = time.time()
    chunks = []
    while time.time() < end_time:
        waiting = int(getattr(serial_obj, "in_waiting", 0))
        if waiting:
            chunks.append(serial_obj.read(waiting))
            last_rx = time.time()
        elif chunks and time.time() - last_rx >= idle_s:
            break
        else:
            time.sleep(0.01)
    return b"".join(chunks)


def open_serial(port: str, baudrate: int, timeout_s: float):
    if environment_dry_run():
        raise RuntimeError("ROBOT_DRY_RUN forbids opening hardware serial; use open_transport")
    try:
        import serial  # type: ignore
    except Exception as exc:
        raise SystemExit(
            "pyserial missing. Install with: "
            "~/rk3588_ai/rknn_lite_env/bin/python3 -m pip install pyserial"
        ) from exc

    options = {
        "port": port,
        "baudrate": baudrate,
        "timeout": timeout_s,
        "write_timeout": timeout_s,
    }
    if os.name == "posix":
        options["exclusive"] = True
    return serial.Serial(**options)


def transact(serial_obj, command: str, timeout_s: float = 0.8, delay_s: float = 0.05) -> str:
    payload = command.encode("ascii")
    written = serial_obj.write(payload)
    if written != len(payload):
        raise RuntimeError("short serial write: {}/{}; command will not be retried".format(written, len(payload)))
    serial_obj.flush()
    if getattr(serial_obj, "simulated", False):
        return serial_obj.read(serial_obj.in_waiting).decode("ascii")
    time.sleep(delay_s)
    response = read_response(serial_obj, timeout_s=timeout_s)
    return response.decode("ascii", errors="replace")


def read_positions(serial_obj, ids: Iterable[int], timeout_s: float = 0.8) -> Dict[int, Optional[int]]:
    positions: Dict[int, Optional[int]] = {}
    for servo_id in ids:
        serial_obj.reset_input_buffer()
        response = transact(serial_obj, "#{:03d}PRAD!".format(int(servo_id)), timeout_s=timeout_s)
        matches = [m for m in POSITION_RE.finditer(response) if int(m.group("id")) == int(servo_id)]
        pwm = int(matches[-1].group("pwm")) if matches else None
        positions[int(servo_id)] = pwm if pwm is not None and 500 <= pwm <= 2500 else None
    return positions


def pack_move(assignments: Dict[int, int], duration_ms: int) -> str:
    commands = [
        "#{:03d}P{:04d}T{:04d}!".format(servo_id, pwm, int(duration_ms))
        for servo_id, pwm in sorted(assignments.items())
    ]
    return commands[0] if len(commands) == 1 else "{" + "".join(commands) + "}"


def move_servos(serial_obj, assignments: Dict[int, int], duration_ms: int, timeout_s: float) -> str:
    command = pack_move(assignments, duration_ms)
    response = transact(serial_obj, command, timeout_s=timeout_s)
    print(
        json.dumps(
            {
                "tx_ascii": command,
                "tx_hex": hex_bytes(command.encode("ascii")),
                "rx_ascii": response,
                "assignments": assignments,
                "duration_ms": duration_ms,
            },
            ensure_ascii=False,
        )
    )
    return response


def wait_for_motion(duration_ms: int, settle_s: float) -> None:
    time.sleep(max(0.0, float(duration_ms) / 1000.0) + max(0.0, float(settle_s)))


def warn_position_mismatch(targets: Dict[int, int], positions: Dict[int, int], tolerance: int) -> None:
    mismatches = {}
    for servo_id, target_pwm in targets.items():
        actual_pwm = positions.get(servo_id)
        if actual_pwm is None:
            continue
        delta = int(actual_pwm) - int(target_pwm)
        if abs(delta) > tolerance:
            mismatches[int(servo_id)] = {
                "target": int(target_pwm),
                "actual": int(actual_pwm),
                "delta": int(delta),
            }
    if mismatches:
        print(
            json.dumps(
                {
                    "warning": "readback differs from requested target; check load, direction, or pose suitability",
                    "tolerance_pwm": int(tolerance),
                    "mismatches": mismatches,
                },
                ensure_ascii=False,
            )
        )


def load_yaml(path: Path):
    try:
        import yaml  # type: ignore
    except Exception as exc:
        raise SystemExit("PyYAML is required in this environment") from exc
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def dump_yaml(path: Path, data) -> None:
    import yaml  # type: ignore

    with path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, allow_unicode=True, sort_keys=False)


def build_tracking_stages(positions: Dict[int, int], duration_ms: int) -> List[Dict[str, object]]:
    stage_main = {key: positions[key] for key in sorted(positions) if key in (1, 2)}
    stage_end = {key: positions[key] for key in sorted(positions) if key not in (1, 2)}
    stages: List[Dict[str, object]] = []
    if stage_main:
        stages.append({"pwms": stage_main, "duration_ms": max(duration_ms, 3000), "settle_s": 1.0})
    if stage_end:
        stages.append({"pwms": stage_end, "duration_ms": max(min(duration_ms, 3000), 1500), "settle_s": 0.8})
    return stages


def save_start_pose(config_path: Path, positions: Dict[int, int], duration_ms: int, dry_run: bool = False) -> None:
    config_path = config_path.resolve()
    if dry_run or environment_dry_run():
        print("[DRY-RUN] save_start_pose config={} positions={} duration_ms={} config_written=false".format(
            config_path, positions, duration_ms))
        return
    data = load_yaml(config_path)
    driver = data.setdefault("driver", {})
    tracking_pose = {int(key): int(value) for key, value in sorted(positions.items())}

    driver["prepare_tracking_pose"] = True
    driver["tracking_pose_pwms"] = tracking_pose
    driver["tracking_pose_duration_ms"] = int(duration_ms)
    driver["tracking_pose_settle_s"] = float(driver.get("tracking_pose_settle_s", 4.0))
    driver["tracking_pose_stages"] = build_tracking_stages(tracking_pose, int(duration_ms))

    hold_pwms = list(driver.get("hold_servo_pwms", [1500] * 6))
    if len(hold_pwms) < 6:
        hold_pwms.extend([1500] * (6 - len(hold_pwms)))
    for servo_id, pwm in tracking_pose.items():
        if 0 <= servo_id < len(hold_pwms):
            hold_pwms[servo_id] = int(pwm)
    driver["hold_servo_pwms"] = hold_pwms

    if 0 in tracking_pose:
        driver["yaw_pwm_neutral"] = int(tracking_pose[0])
    if 1 in tracking_pose:
        driver["lift_pwm_neutral"] = int(tracking_pose[1])
    if 3 in tracking_pose:
        driver["pitch_pwm_neutral"] = int(tracking_pose[3])

    backup_path = config_path.with_suffix(config_path.suffix + ".bak")
    shutil.copy2(str(config_path), str(backup_path))
    dump_yaml(config_path, data)
    print(
        json.dumps(
            {
                "saved_config": str(config_path),
                "backup": str(backup_path),
                "tracking_pose_pwms": tracking_pose,
                "tracking_pose_stages": driver["tracking_pose_stages"],
                "yaw_pwm_neutral": driver.get("yaw_pwm_neutral"),
                "lift_pwm_neutral": driver.get("lift_pwm_neutral"),
                "pitch_pwm_neutral": driver.get("pitch_pwm_neutral"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def print_positions(positions: Dict[int, Optional[int]]) -> None:
    print(json.dumps({"positions": positions}, ensure_ascii=False, indent=2))


def interactive(args) -> int:
    with open_transport(args) as serial_obj:
        known_positions: Dict[int, int] = {}
        print("Arm servo tuner connected: {} @ {}".format(args.serial_port, args.baudrate))
        print("Commands: read [0-5] | set 2=2000,3=1480 [ms] | nudge 2=-50 [ms] | save [1-3] | quit")
        while True:
            try:
                line = input("servo> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not line:
                continue
            if line in ("q", "quit", "exit"):
                return 0
            try:
                parts = line.split()
                command = parts[0].lower()
                if command in ("r", "read"):
                    ids = parse_ids(parts[1] if len(parts) > 1 else args.ids)
                    current = read_positions(serial_obj, ids, timeout_s=args.timeout)
                    known_positions.update({servo_id: pwm for servo_id, pwm in current.items() if pwm is not None})
                    print_positions(current)
                elif command in ("s", "set"):
                    if len(parts) < 2:
                        print("usage: set 2=2000,3=1480 [duration_ms]")
                        continue
                    duration_ms = int(parts[2]) if len(parts) > 2 else args.duration_ms
                    assignments = parse_assignments(parts[1])
                    move_servos(serial_obj, assignments, duration_ms, args.timeout)
                    known_positions.update(assignments)
                elif command in ("n", "nudge"):
                    if len(parts) < 2:
                        print("usage: nudge 2=-50,3=20 [duration_ms]")
                        continue
                    duration_ms = int(parts[2]) if len(parts) > 2 else args.duration_ms
                    deltas = parse_deltas(parts[1])
                    current = read_positions(serial_obj, deltas.keys(), timeout_s=args.timeout)
                    known_positions.update({servo_id: pwm for servo_id, pwm in current.items() if pwm is not None})
                    assignments = {}
                    for servo_id, delta in deltas.items():
                        base = current[servo_id]
                        if base is None:
                            raise RuntimeError("cannot read current position for servo {}".format(servo_id))
                        assignments[servo_id] = apply_delta(base, delta)
                    move_servos(serial_obj, assignments, duration_ms, args.timeout)
                    known_positions.update(assignments)
                elif command == "save":
                    ids = parse_ids(parts[1] if len(parts) > 1 else args.ids)
                    current = read_positions(serial_obj, ids, timeout_s=args.timeout)
                    positions = {}
                    for servo_id, pwm in current.items():
                        if pwm is not None:
                            positions[servo_id] = pwm
                    if len(positions) != len(set(ids)):
                        print("incomplete current PRAD; not saving (cached/commanded values are not readback)")
                        continue
                    save_start_pose(Path(args.config), positions, args.duration_ms, args.dry_run)
                else:
                    print("unknown command: {}".format(command))
            except Exception as exc:
                print("ERR: {}".format(exc))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Tune and save mechanical-arm bus-servo positions.")
    parser.add_argument("--serial_port", default="/dev/ttyUSB0")
    parser.add_argument("--baudrate", type=int, default=115200)
    parser.add_argument("--timeout", type=float, default=0.8)
    parser.add_argument("--duration_ms", type=int, default=1500)
    parser.add_argument("--settle_s", type=float, default=0.5)
    parser.add_argument("--save_tolerance_pwm", type=int, default=30)
    parser.add_argument("--ids", default="1-3")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--dry-run", "--dry_run", action="store_true", help="simulate serial and configuration saves; never open hardware")
    parser.add_argument("--read", nargs="?", const="1-3", help="read positions, for example --read 0-5")
    parser.add_argument("--set", dest="set_values", help="set positions, for example --set 2=1900,3=900")
    parser.add_argument("--nudge", help="nudge positions relative to current, for example --nudge 2=-50")
    parser.add_argument("--save-start-pose", action="store_true", help="read --ids and save them as startup pose")
    parser.add_argument("--values", help="save explicit startup values, for example --values 0=1500,1=1907,2=1900,3=900,4=1500,5=1500")
    args = parser.parse_args(argv)
    args.dry_run = args.dry_run or environment_dry_run()
    print(json.dumps({"tool": "arm_servo_tune", "python": sys.version.split()[0],
                      "config": str(Path(args.config).expanduser().resolve()),
                      "dry_run": args.dry_run, "simulated": args.dry_run}, ensure_ascii=False))

    if args.duration_ms < 100 or args.duration_ms > 10000:
        raise SystemExit("--duration_ms must be 100..10000")

    if not any((args.read, args.set_values, args.nudge, args.save_start_pose, args.values)):
        return interactive(args)

    known_positions: Dict[int, int] = parse_assignments(args.values) if args.values else {}

    if args.values and not any((args.read, args.set_values, args.nudge)):
        if not args.save_start_pose:
            raise SystemExit("--values is only useful with --save-start-pose")
        save_start_pose(Path(args.config), known_positions, args.duration_ms, args.dry_run)
        return 0

    with open_transport(args) as serial_obj:
        last_targets: Dict[int, int] = {}
        if args.read:
            current = read_positions(serial_obj, parse_ids(args.read), timeout_s=args.timeout)
            known_positions.update({servo_id: pwm for servo_id, pwm in current.items() if pwm is not None})
            print_positions(current)
        if args.set_values:
            assignments = parse_assignments(args.set_values)
            move_servos(serial_obj, assignments, args.duration_ms, args.timeout)
            last_targets.update(assignments)
            known_positions.update(assignments)
        if args.nudge:
            deltas = parse_deltas(args.nudge)
            current = read_positions(serial_obj, deltas.keys(), timeout_s=args.timeout)
            known_positions.update({servo_id: pwm for servo_id, pwm in current.items() if pwm is not None})
            assignments = {}
            for servo_id, delta in deltas.items():
                base = current[servo_id]
                if base is None:
                    raise SystemExit("cannot read current position for servo {}".format(servo_id))
                assignments[servo_id] = apply_delta(base, delta)
            move_servos(serial_obj, assignments, args.duration_ms, args.timeout)
            last_targets.update(assignments)
            known_positions.update(assignments)
        if args.save_start_pose:
            if last_targets and not args.dry_run:
                wait_for_motion(args.duration_ms, args.settle_s)
            current = read_positions(serial_obj, parse_ids(args.ids), timeout_s=args.timeout)
            positions = {}
            for servo_id, pwm in current.items():
                if pwm is not None:
                    positions[servo_id] = pwm
            if len(positions) != len(set(parse_ids(args.ids))):
                raise SystemExit("incomplete current PRAD; not saving (cached/commanded values are not readback)")
            if last_targets:
                warn_position_mismatch(last_targets, positions, args.save_tolerance_pwm)
            save_start_pose(Path(args.config), positions, args.duration_ms, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
