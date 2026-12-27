#!/usr/bin/env python3
"""The homing interlock (plugin/extras/ifs_guard.py) on Happy Hare's own code,
in its test harness: the names it wraps are there, nothing moves before homing,
and a load works after it. The harness's selector is a rail, so the full turn
is left to tests/test_ifs_guard.py and the printer.

usage: HH=<fork> <fork>/venv/bin/python tests/hh_ifs_guard.py
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hh_ifs_recover as base  # noqa: E402
import ifs_guard  # noqa: E402


class Guarded(base.OnHappyHare):
    test_all_slots_end_parked = None

    def setUp(self):
        super().setUp()
        self.turns = []
        self.guard = ifs_guard.IfsGuard(base.Config(self.hh.printer))
        self.guard._check = lambda selector, cam: self.turns.append(1)
        hh = sys.modules[type(self.mmu).__module__]
        self.addCleanup(setattr, hh, 'BOOT_DELAY', hh.BOOT_DELAY)
        self.guard._connect()
        self.selector = self.mmu.mmu_unit(0).selector

    def test_boot_waits(self):
        hh = sys.modules[type(self.mmu).__module__]
        self.assertEqual(hh.BOOT_DELAY, ifs_guard.BOOT_DELAY)

    def test_refuses_then_homes(self):
        self.selector._session_homed = False
        gear = self.mmu.drive().mmu_gear_stepper
        for move in (lambda: gear.do_move(5., 10., 100.),
                     lambda: self.selector.selector_stepper.do_move(
                         5., 10., 100.)):
            with self.assertRaises(self.guard.error) as e:
                move()
            self.assertIn("isn't homed", str(e.exception))
        self.assertEqual(self.turns, [])
        self.hh.run_gcode('IFS_HOME')
        self.assertEqual((self.turns, self.hh.errors), ([1], []))
        self.assertTrue(self.guard.homed())
        gear.do_move(gear.get_mode_position() + 5., 10., 100.)

    def start_unknown(self, gate):
        """As at a start with the filament's position unknown, not homed"""
        self.mmu.gate_selected = gate
        self.mmu.set_filament_pos_state(-1)
        self.selector._session_homed = False
        del self.turns[:]
        self.fil.history.clear()
        self.mmu.recover_filament_pos(can_heat=False, message=True,
                                      silent=True)
        self.assertEqual(self.hh.errors, [])

    def test_fresh_install_start(self):
        # A strand in every slot's tube, none in the toolhead, no slot known
        for g in range(4):
            self.hh.place_filament(g, position=self.sensor - 70.)
        self.start_unknown(-1)
        self.assertEqual(self.mmu.filament_pos, 0)      # unloaded
        self.assertEqual([m for m in self.fil.history if m[1]], [])
        self.assertEqual(self.turns, [])

    def test_start_with_a_slot_known_homes_first(self):
        self.hh.place_filament(1, position=self.sensor - 70.)
        self.hh.run_gcode('MMU_SELECT GATE=1')
        self.start_unknown(1)
        self.assertEqual(self.turns, [1])
        self.assertTrue(self.guard.homed())

    def test_homes_loaded_and_keeps_the_slot(self):
        self.hh.run_gcode('MMU_SELECT GATE=2')
        self.mmu.set_filament_pos_state(10)     # loaded
        del self.turns[:]       # the selection homed first
        self.selector._session_homed = False
        self.guard.ensure()
        self.assertTrue(self.guard.homed())
        self.assertEqual((self.mmu.gate_selected, self.mmu.filament_pos),
                         (2, 10))
        self.guard.ensure()
        self.assertEqual(self.turns, [1])       # once


for name in [n for n in dir(Guarded) if n.startswith('test_')
             and n not in Guarded.__dict__]:
    setattr(Guarded, name, None)
del base.OnHappyHare

if __name__ == '__main__':
    unittest.main()
