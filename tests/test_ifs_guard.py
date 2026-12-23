#!/usr/bin/env python3
"""The IFS only moves once homed and checked (plugin/extras/ifs_guard.py), and
a strand that isn't printing stops the print (ifs_watch.py)"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'plugin', 'extras'))
import ifs_guard  # noqa: E402
import ifs_watch  # noqa: E402
from ifs_messages import plain  # noqa: E402

SYNCED = 3


class Motor:
    """A stepper; as the cam, its endstop comes at each multiple of turn"""
    def __init__(self, turn=ifs_guard.TURN):
        self.turn, self.pos, self.at, self.log = turn, 0., 0., []
        self.stepper = self

    def get_mcu_position(self):
        return round(self.at / .0025)

    def get_step_dist(self):
        return .0025

    def do_set_position(self, pos):
        self.pos = pos

    def do_move(self, pos, speed, accel, sync=True):
        self.log.append(pos)
        self.at += pos - self.pos
        self.pos = pos

    def do_homing_move(self, pos, speed, accel, probe_pos, triggered,
                       check_trigger, endstop_name=None):
        self.log.append('home')
        way = self.turn - self.at if self.turn else 1e9
        if way > pos - self.pos:
            raise Exception("No trigger")
        self.at += way
        self.pos += way


class Selector:
    def __init__(self, cam):
        self.selector_stepper = cam
        self.is_homed, self._session_homed = True, False    # as after a start
        self.p = types.SimpleNamespace(selector_homing_speed=5.,
                                       selector_accel=100.,
                                       selector_move_speed=10.)

    def _home_selector(self):
        self.selector_stepper.do_set_position(0.)
        self.is_homed = self._session_homed = True

    def _invalidate_persisted_position(self):
        self.is_homed = False


class Printer:
    def lookup_object(self, name, default=None):
        return default

    def register_event_handler(self, *a):
        pass


def rig(turn=ifs_guard.TURN):
    g = ifs_guard.IfsGuard(types.SimpleNamespace(get_printer=Printer))
    gear, sel = Motor(), Selector(Motor(turn))
    drive = types.SimpleNamespace(mmu_gear_stepper=gear, modes=[])
    drive.sync_mode = drive.modes.append
    g.guard(sel, [drive], SYNCED)
    return g, sel, gear, drive


class Guard(unittest.TestCase):
    def test_nothing_moves_before_homing(self):
        g, sel, gear, drive = rig()
        for move in (lambda: gear.do_move(5., 1., 1.),
                     lambda: gear.do_homing_move(5., 1., 1., False, True, True),
                     lambda: sel.selector_stepper.do_move(5., 1., 1.),
                     lambda: drive.sync_mode(SYNCED)):
            self.assertRaises(ifs_guard.NotHomed, move)
        self.assertEqual((gear.log, sel.selector_stepper.log, drive.modes),
                         ([], [], []))
        drive.sync_mode(0)      # letting go is always allowed
        self.assertEqual(drive.modes, [0])

    def test_homed_and_checked(self):
        g, sel, gear, drive = rig()
        sel._home_selector()
        self.assertTrue(g.homed())
        self.assertEqual(sel.selector_stepper.pos, 0.)
        gear.do_move(5., 1., 1.)
        drive.sync_mode(SYNCED)
        self.assertEqual((gear.log, drive.modes), ([5.], [SYNCED]))
        sel._session_homed = False      # MMU_MOTORS_OFF
        self.assertRaises(ifs_guard.NotHomed, gear.do_move, 5., 1., 1.)

    def test_a_bad_homing_does_not_count(self):
        for turn in (ifs_guard.TURN - ifs_guard.SLOT,
                     ifs_guard.TURN + 5., None):
            g, sel, gear, drive = rig(turn)
            with self.assertRaises(ifs_guard.NotHomed) as e:
                sel._home_selector()
            self.assertIn("selector", plain(str(e.exception))[0])
            self.assertFalse(g.homed())
            self.assertRaises(ifs_guard.NotHomed, gear.do_move, 5., 1., 1.)


class Mmu:
    def __init__(self):
        self.gate_selected, self.printing, self.paused = 3, True, False
        self.gate_parked_at_toolhead = [True] * 4
        self.entry = [True] * 4
        self.sensor_manager = types.SimpleNamespace(
            check_gate_sensor=lambda name, n: self.entry[n])

    def is_printing(self):
        return self.printing

    def is_printer_paused(self):
        return self.paused


class Stray(unittest.TestCase):
    def setUp(self):
        self.w = w = ifs_watch.IfsWatch.__new__(ifs_watch.IfsWatch)
        self.sent = []
        w.mmu, w.print_key, w.moved = Mmu(), None, [None] * 4
        w.wheels = [ifs_watch.Wheel() for _ in range(4)]
        w.reactor = types.SimpleNamespace(
            register_callback=lambda f: f(0.))
        w.gcode = types.SimpleNamespace(run_script=self.sent.append)
        for n in range(4):
            self.wheel(n, 0.)
        w._check_stray()

    def wheel(self, n, mm):
        w = self.w.wheels[n]
        self.t = getattr(self, 't', 10.) + 5.
        w.readings([(self.t, .6)], None, mm, .505, .835, False)
        w.ended(self.t + 4.)    # each little movement ends by itself

    def test_slow_creep_stops_the_print(self):
        for mm in (.3, .6, .9):
            self.wheel(1, mm)
            self.assertFalse(self.w._check_stray())
        self.wheel(1, 1.1)      # the blue strand of 2026-12-23
        self.assertTrue(self.w._check_stray())
        self.assertEqual(len(self.sent), 1)
        self.assertIn('Slot 2 (T1): its filament moved while slot 4 (T3)',
                      self.sent[0])
        what, todo = plain(self.sent[0].split('"')[1])
        self.assertTrue(what.startswith('Slot 2 (T1)'))
        self.assertIn('IFS_HOME', todo)

    def test_the_printing_slot_may(self):
        self.wheel(3, 500.)
        self.assertFalse(self.w._check_stray())

    def test_expected(self):
        self.w.mmu.entry[0] = False         # empty, or being filled
        self.wheel(0, 40.)
        self.assertFalse(self.w._check_stray())
        self.w.mmu.paused = True            # the owner's hands
        self.wheel(1, 40.)
        self.assertFalse(self.w._check_stray())
        self.w.mmu.paused = False           # counts from the resume
        self.assertFalse(self.w._check_stray())
        self.assertFalse(self.w._check_stray())
        self.w.mmu.gate_selected = 1        # a tool change
        self.wheel(3, 30.)
        self.assertFalse(self.w._check_stray())
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
