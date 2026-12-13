#!/usr/bin/env python3
"""Tests for the quad (ArduCopter) support: motor layout, motor-test commands,
spin values, quad missions and quad wording on the Calibration tab."""

from __future__ import annotations

import unittest

from calibration_view import for_quad
from fc_link import VehicleStatus
from mission_mavlink import items_to_mission, mission_to_items
from mission_schema import Mission, Waypoint, WaypointEvent
from quad_motors import (
    CMD_MOTOR_TEST,
    QUAD_X,
    THROTTLE_PERCENT,
    is_quad_x,
    mavlink,
    motor_at,
    motor_stop_params,
    motor_test_params,
    spin_values,
    test_duration,
)


class MotorLayoutTests(unittest.TestCase):
    def test_arducopter_quad_x(self):
        # ArduCopter quad X: M1 front-right CCW, M2 rear-left CCW, M3 front-left CW, M4 rear-right CW,
        # tested clockwise from the front right (A, B, C, D).
        by_number = {m.number: m for m in QUAD_X}
        self.assertEqual((by_number[1].place, by_number[1].spin), ("front right", "CCW"))
        self.assertEqual((by_number[2].place, by_number[2].spin), ("rear left", "CCW"))
        self.assertEqual((by_number[3].place, by_number[3].spin), ("front left", "CW"))
        self.assertEqual((by_number[4].place, by_number[4].spin), ("rear right", "CW"))
        self.assertEqual([m.letter for m in QUAD_X], ["A", "B", "C", "D"])
        self.assertEqual([m.order for m in QUAD_X], [1, 2, 3, 4])
        self.assertEqual([m.number for m in QUAD_X], [1, 4, 2, 3])
        # Diagonal motors share a spin direction.
        for m in QUAD_X:
            opposite = next(o for o in QUAD_X if (o.x, o.y) == (-m.x, -m.y))
            self.assertEqual(m.spin, opposite.spin)

    def test_frame_check(self):
        self.assertTrue(is_quad_x(1, 1))
        self.assertFalse(is_quad_x(1, 0))
        self.assertFalse(is_quad_x(None, None))


class MotorTestCommandTests(unittest.TestCase):
    def test_single_motor(self):
        self.assertEqual(CMD_MOTOR_TEST, mavlink.MAV_CMD_DO_MOTOR_TEST)
        self.assertEqual(motor_test_params(2, 7, 2), (2.0, float(THROTTLE_PERCENT), 7.0, 2.0, 1.0, 0.0, 0.0))

    def test_clamped_to_bench_values(self):
        params = motor_test_params(1, 90, 30, 4)
        self.assertEqual(params[2], 30.0)  # throttle capped
        self.assertEqual(params[3], 5.0)  # seconds capped
        self.assertEqual(params[4], 4.0)

    def test_rejects_bad_motor(self):
        with self.assertRaises(ValueError):
            motor_test_params(5, 5, 2)
        with self.assertRaises(ValueError):
            motor_test_params(3, 5, 2, count=3)

    def test_stop(self):
        self.assertEqual(motor_stop_params()[2:4], (0.0, 0.0))

    def test_timeline(self):
        # Each motor spins for `seconds`, then the FC pauses half that before the next.
        self.assertEqual(test_duration(2, 1), 2)
        self.assertEqual(test_duration(2, 4), 11)
        self.assertEqual(motor_at(0.5, 2, 1, 4), 1)
        self.assertIsNone(motor_at(2.5, 2, 1, 4))
        self.assertEqual(motor_at(3.1, 2, 1, 4), 2)
        self.assertEqual(motor_at(9.5, 2, 1, 4), 4)
        self.assertIsNone(motor_at(12, 2, 1, 4))


class SpinTests(unittest.TestCase):
    def test_spin_values(self):
        self.assertEqual(spin_values(8), (0.08, 0.11))
        self.assertEqual(spin_values(25), (0.2, 0.23))  # MOT_SPIN_ARM tops out at 0.2
        self.assertEqual(spin_values(0), (0.0, 0.03))


def quad_mission(first="takeoff"):
    mission = Mission(name="Quad")
    mission.home.lat, mission.home.lon = 40.0, -105.0
    mission.waypoints = [
        Waypoint(id=1, lat=40.0, lon=-105.0, altitude_m=10, speed_mps=15, action=first),
        Waypoint(id=2, lat=40.001, lon=-105.0, altitude_m=20, speed_mps=5,
                 event=WaypointEvent(hold_seconds=4)),
        Waypoint(id=3, lat=40.0, lon=-105.0, altitude_m=20, speed_mps=5, action="land"),
    ]
    return mission


class QuadMissionTests(unittest.TestCase):
    def test_quad_items(self):
        result = mission_to_items(quad_mission(), copter=True)
        self.assertEqual(result.errors, [])
        takeoff = result.items[1]
        self.assertEqual(takeoff.command, mavlink.MAV_CMD_NAV_TAKEOFF)
        self.assertEqual(takeoff.params[0], 0.0)  # no takeoff pitch for a quad
        speed = next(i for i in result.items if i.command == mavlink.MAV_CMD_DO_CHANGE_SPEED)
        self.assertEqual(speed.params[:2], (1, 5.0))  # ground speed
        hover = next(i for i in result.items if i.command == mavlink.MAV_CMD_NAV_WAYPOINT and i.source_wp == 2)
        self.assertEqual(hover.params[0], 4.0)  # hold time kept for a quad
        self.assertFalse(any("hold time" in w for w in result.warnings))

    def test_plane_items_unchanged(self):
        result = mission_to_items(quad_mission())
        self.assertEqual(result.items[1].params[0], 15.0)
        speed = next(i for i in result.items if i.command == mavlink.MAV_CMD_DO_CHANGE_SPEED)
        self.assertEqual(speed.params[0], 0)
        hover = next(i for i in result.items if i.command == mavlink.MAV_CMD_NAV_WAYPOINT and i.source_wp == 2)
        self.assertEqual(hover.params[0], 0.0)
        self.assertTrue(any("hold time" in w for w in result.warnings))

    def test_quad_without_takeoff_warns(self):
        result = mission_to_items(quad_mission(first="waypoint"), copter=True)
        self.assertTrue(any("quad on the ground" in w for w in result.warnings))

    def test_hold_survives_download(self):
        items = mission_to_items(quad_mission(), copter=True).items
        mission, notes = items_to_mission(items)
        self.assertEqual(mission.waypoints[1].event.hold_seconds, 4)


class VehicleTests(unittest.TestCase):
    def test_copter_types(self):
        st = VehicleStatus()
        self.assertFalse(st.is_copter)
        st.vehicle_type = mavlink.MAV_TYPE_QUADROTOR
        self.assertTrue(st.is_copter)
        st.vehicle_type = mavlink.MAV_TYPE_FIXED_WING
        self.assertFalse(st.is_copter)

    def test_quad_wording(self):
        self.assertEqual(for_quad("Keep the plane still."), "Keep the quad still.")
        self.assertEqual(for_quad("ArduPlane"), "ArduPlane")
        self.assertIn("landing gear", for_quad("Set the plane level, wheels down, as if sitting on the runway."))


if __name__ == "__main__":
    unittest.main()
