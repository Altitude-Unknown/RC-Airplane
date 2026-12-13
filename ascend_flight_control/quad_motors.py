#!/usr/bin/env python3
"""
Quad (ArduCopter) motor logic for the Quad tab: motor layout, motor-test
commands and the motor spin values. No UI here; see quad_view.py.

ArduCopter checks it all on the flight controller side:

- Motor test: MAV_CMD_DO_MOTOR_TEST. param1 is the motor's place in the test
  order (A, B, C, D = 1..4: clockwise from the front right), param2 = 0 means
  param3 is a throttle percentage of the MOT_PWM_MIN..MOT_PWM_MAX range,
  param4 is seconds per motor, param5 the number of motors to run one after
  another. The FC refuses while armed, flying or with uncalibrated RC and says
  why in a "Motor Test: ..." STATUSTEXT.
- ESC calibration: ESC_CALIBRATION = 3 makes the next power-up send full
  throttle for 5 s and then zero until the board restarts; the FC sets the
  parameter back to 0 itself.
- Spin: MOT_SPIN_ARM and MOT_SPIN_MIN are fractions of the same output range
  the motor test percentage uses, so the percentage at which every motor spins
  reliably is MOT_SPIN_ARM, and MOT_SPIN_MIN is a little above it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

os.environ.setdefault("MAVLINK20", "1")
from pymavlink import mavutil  # noqa: E402

mavlink = mavutil.mavlink
CMD_MOTOR_TEST = mavlink.MAV_CMD_DO_MOTOR_TEST
THROTTLE_PERCENT = mavlink.MOTOR_TEST_THROTTLE_PERCENT

TEST_PERCENT_MAX = 30  # the bench test never needs more; props must be off anyway
TEST_SECONDS_MAX = 5
SPIN_MIN_MARGIN = 0.03  # ArduPilot's advice: MOT_SPIN_MIN about 0.03 above MOT_SPIN_ARM
SPIN_ARM_MAX = 0.20  # MOT_SPIN_ARM range on this firmware
SPIN_MIN_MAX = 0.25  # MOT_SPIN_MIN range

ESC_CAL_NORMAL = 0
ESC_CAL_AUTO = 3  # "Start-up and automatically calibrate ESCs"


@dataclass(frozen=True)
class Motor:
    letter: str  # motor-test order, A = 1
    number: int  # ArduCopter motor number = FC output
    place: str
    x: int  # -1 left, +1 right
    y: int  # -1 front, +1 rear
    spin: str  # "CW" or "CCW", seen from above

    @property
    def order(self) -> int:
        return ord(self.letter) - ord("A") + 1


# ArduCopter quad X (FRAME_CLASS 1, FRAME_TYPE 1), in test order.
QUAD_X = (
    Motor("A", 1, "front right", 1, -1, "CCW"),
    Motor("B", 4, "rear right", 1, 1, "CW"),
    Motor("C", 2, "rear left", -1, 1, "CCW"),
    Motor("D", 3, "front left", -1, -1, "CW"),
)


def is_quad_x(frame_class: float | None, frame_type: float | None) -> bool:
    return frame_class is not None and frame_type is not None and int(frame_class) == 1 and int(frame_type) == 1


def motor_test_params(order: int, percent: float, seconds: float, count: int = 1) -> tuple[float, ...]:
    """COMMAND_LONG params 1-7 for a motor test, clamped to safe bench values."""
    if not 1 <= order <= len(QUAD_X):
        raise ValueError(f"Motor order must be 1-{len(QUAD_X)}")
    if not 1 <= count <= len(QUAD_X) - order + 1:
        raise ValueError("Motor count runs past the last motor")
    percent = max(0.0, min(float(TEST_PERCENT_MAX), float(percent)))
    seconds = max(0.5, min(float(TEST_SECONDS_MAX), float(seconds)))
    return (float(order), float(THROTTLE_PERCENT), percent, seconds, float(count), 0.0, 0.0)


def motor_stop_params() -> tuple[float, ...]:
    """A zero-length test: the FC stops any motor test at its next update."""
    return (1.0, float(THROTTLE_PERCENT), 0.0, 0.0, 1.0, 0.0, 0.0)


def test_duration(seconds: float, count: int) -> float:
    """How long a run of `count` motors lasts: each spins, then pauses half its time."""
    seconds = max(0.5, min(float(TEST_SECONDS_MAX), float(seconds)))
    return seconds * count + seconds * 0.5 * (count - 1)


def motor_at(elapsed: float, seconds: float, first: int, count: int) -> int | None:
    """Which motor order is spinning `elapsed` seconds into a run (None in a pause or after)."""
    step = seconds * 1.5
    index = int(elapsed // step)
    if index >= count or elapsed < 0:
        return None
    if elapsed - index * step >= seconds:
        return None
    return first + index


def spin_values(percent: float) -> tuple[float, float]:
    """(MOT_SPIN_ARM, MOT_SPIN_MIN) for the lowest test percentage at which every motor spins reliably."""
    arm = round(max(0.0, min(SPIN_ARM_MAX, percent / 100.0)), 3)
    spin_min = round(min(SPIN_MIN_MAX, arm + SPIN_MIN_MARGIN), 3)
    return arm, spin_min
