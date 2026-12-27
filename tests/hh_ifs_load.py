#!/usr/bin/env python3
"""IFS_LOAD on Happy Hare's own code, in its test harness (the fork's
test/hh): the slot asked for is the one that ends up loaded.

usage, in a Happy Hare fork checkout with its venv:
  HH=<fork> <fork>/venv/bin/python tests/hh_ifs_load.py
"""
import configparser
import logging
import os
import sys
import unittest

import jinja2

HERE = os.path.dirname(os.path.abspath(__file__))
HH = os.environ.get('HH', os.path.expanduser('~/workspace/hh-v014'))
sys.path.insert(0, HH)
os.chdir(HH)
from test.hh import session  # noqa: E402
from test.test_mmu_park_at_toolhead_preload import PROFILE  # noqa: E402

logging.getLogger().setLevel(logging.CRITICAL)
cp = configparser.RawConfigParser(strict=False)
cp.read(os.path.join(HERE, '..', 'plugin', 'mmu-flashforge-ifs.cfg'))
MACRO = jinja2.Environment('{%', '%}', '{', '}').from_string(
    cp.get('gcode_macro IFS_LOAD', 'gcode'))


class Refused(Exception):
    pass


def refuse(msg):
    raise Refused(msg)


class OnHappyHare(unittest.TestCase):
    def setUp(self):
        self.hh = session(PROFILE)
        self.addCleanup(self.hh.close)
        self.hh.build()
        self.hh.boot(calibrate=True)
        self.mmu = self.hh.mmu
        # As the IFS: no sensor before the toolhead's, parked 70 mm above it
        for opt in ('gate_homing_endstop=none', 'gate_parking_distance=0',
                    'park_at_toolhead=1'):
            self.hh.run_gcode('MMU_TEST_CONFIG UNIT=0 ' + opt)
        sensor = self.hh.filament().layout['toolhead']
        for g in range(4):
            self.hh.place_filament(g, position=sensor - 70.)
            self.mmu.gate_parked_at_toolhead[g] = True
            self.hh.run_gcode('MMU_GATE_MAP GATE=%d AVAILABLE=1' % (g,))
        self.assertEqual(self.hh.errors, [])

    def load(self, **params):
        st = self.mmu.get_status(0.)
        for line in MACRO.render(printer={'mmu': st}, params=params,
                                 action_raise_error=refuse).splitlines():
            if line.strip():
                self.hh.run_gcode(line.strip())

    def errors(self):
        return [e for e in self.hh.errors if 'heating extruder' not in e]

    def loaded(self):
        """The slot in the nozzle, 0 none"""
        from extras.mmu.mmu_constants import FILAMENT_POS_LOADED
        return (self.mmu.gate_selected + 1
                if self.mmu.filament_pos == FILAMENT_POS_LOADED else 0)

    def test_the_slot_asked_for(self):
        self.hh.run_gcode('MMU_SELECT GATE=0')
        self.load(CHANNEL='3')
        self.assertEqual((self.errors(), self.loaded()), ([], 3))

    def test_another_slot_loaded(self):
        self.load(CHANNEL='1')
        self.load(SLOT='4')
        self.assertEqual((self.errors(), self.loaded()), ([], 4))

    def test_selected_but_not_loaded(self):
        self.hh.run_gcode('MMU_SELECT GATE=1')
        self.load(CHANNEL='2')
        self.assertEqual((self.errors(), self.loaded()), ([], 2))

    def test_loaded_already(self):
        self.load(CHANNEL='2')
        self.load(CHANNEL='2')
        self.assertEqual((self.errors(), self.loaded()), ([], 2))

    def test_tools_on_another_slot(self):
        # T0 prints from slot 2, as after EndlessSpool: the slot counts
        self.hh.run_gcode('MMU_TTG_MAP TOOL=0 GATE=1')
        self.load(CHANNEL='2')
        self.assertEqual((self.errors(), self.loaded()), ([], 2))

    def test_no_slot_named(self):
        self.hh.run_gcode('MMU_SELECT GATE=2')
        self.load()
        self.assertEqual((self.errors(), self.loaded()), ([], 3))

    def test_not_a_slot(self):
        for v in ('0', '5', 'x', '1.5', ''):
            with self.assertRaises(Refused):
                self.load(CHANNEL=v)
        self.assertEqual(self.loaded(), 0)


if __name__ == '__main__':
    unittest.main()
