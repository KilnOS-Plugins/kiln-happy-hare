#!/usr/bin/env python3
"""IFS_RECOVER on Happy Hare's own code, in its test harness (the fork's
test/hh): that every call into Happy Hare is right and the state it leaves.
What strands do is tests/test_ifs_recover.py's.

usage, in a Happy Hare fork checkout with its venv:
  HH=<fork> <fork>/venv/bin/python tests/hh_ifs_recover.py
"""
import logging
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HH = os.environ.get('HH', os.path.expanduser('~/workspace/hh-v014'))
sys.path.insert(0, HH)
os.chdir(HH)
from test.hh import session  # noqa: E402
from test.test_mmu_park_at_toolhead_preload import PROFILE  # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..', 'plugin', 'extras'))
import hh_print_start  # noqa: E402
import ifs_recover  # noqa: E402

logging.getLogger().setLevel(logging.CRITICAL)


class Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


class OnHappyHare(unittest.TestCase):
    def setUp(self):
        def edit(fc):
            for g in range(10):     # Tradrack's
                name = 'mmu_encoder g%d' % g
                fc.add_section(name)
                fc.set(name, 'encoder_pin', 'unit0:PB%d' % (g,))
                fc.set(name, 'encoder_resolution', '1.0')
            fc.set('mmu_unit unit0', 'encoder',
                   ', '.join('g%d' % g for g in range(10)))
        self.hh = session(PROFILE, config_edit=edit)
        self.addCleanup(self.hh.close)
        self.hh.build()
        self.hh.boot(calibrate=True)
        for opt in ('gate_homing_endstop=none', 'gate_parking_distance=0',
                    'park_at_toolhead=1'):
            self.hh.run_gcode('MMU_TEST_CONFIG UNIT=0 ' + opt)
        self.mmu = self.hh.mmu
        self.fil = self.hh.filament()
        gcode = self.hh.printer.lookup_object('gcode')
        for name in ('SET_FILAMENT_SENSOR',):
            if name not in gcode.ready_gcode_handlers:
                gcode.register_command(name, lambda gcmd: None)
        ifs_recover.IfsRecover(Config(self.hh.printer))
        self.sensor = self.fil.layout['toolhead']
        self.assertEqual(self.hh.errors, [])

    def test_all_slots_end_parked(self):
        for g, back in enumerate((70., 20., 200., 110.)):
            self.hh.place_filament(g, position=self.sensor - back)
        self.hh.run_gcode('MMU_GATE_MAP GATE=2 MATERIAL=PETG COLOR=FFEB3B'
                          ' TEMP=245')
        self.hh.run_gcode('IFS_RECOVER')
        self.assertEqual(self.hh.errors, [])
        for g in range(4):
            self.assertAlmostEqual(self.fil.tip[g], self.sensor - 70.,
                                   delta=2.)
        self.assertEqual(list(self.mmu.gate_parked_at_toolhead)[:4],
                         [True] * 4)
        self.assertEqual(list(self.mmu.gate_status)[:4], [1] * 4)
        self.assertEqual((self.mmu.filament_pos, self.mmu.tool_selected),
                         (0, -1))
        self.assertEqual(self.mmu.gate_maps.gate_material[2], 'PETG')
        self.assertEqual(self.mmu.gate_maps.gate_temperature[2], 245)

    def test_empty_slots_and_state_unknown(self):
        self.hh.place_filament(1, position=self.sensor + 5.)
        self.hh.run_gcode('MMU_RECOVER GATE=3 TOOL=3 LOADED=1')
        self.hh.errors.clear()
        self.hh.run_gcode('IFS_RECOVER')
        self.assertEqual(self.hh.errors, [])
        self.assertAlmostEqual(self.fil.tip[1], self.sensor - 70., delta=2.)
        self.assertEqual(list(self.mmu.gate_parked_at_toolhead)[:4],
                         [False, True, False, False])

    def test_print_start_stops_without_its_tool(self):
        gcode = self.hh.printer.lookup_object('gcode')
        hps = hh_print_start.HhPrintStart.__new__(
            hh_print_start.HhPrintStart)
        hps.printer = self.hh.printer
        gcode.register_command('_MMU_START_CHECK', hps.cmd_check)
        self.hh.run_gcode('MMU_RECOVER GATE=0 TOOL=0 LOADED=1')
        self.hh.errors.clear()
        self.hh.run_gcode('_MMU_START_CHECK TOOL=0')
        self.assertEqual(self.hh.errors, [])
        class Gcmd:
            error = RuntimeError

            def get_int(self, name):
                return 3
        with self.assertRaisesRegex(RuntimeError, "T3 didn't load"):
            hps.cmd_check(Gcmd())


if __name__ == '__main__':
    unittest.main()
