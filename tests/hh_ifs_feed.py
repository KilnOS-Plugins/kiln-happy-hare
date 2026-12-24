#!/usr/bin/env python3
"""A runout (plugin/extras/ifs_feed.py) on Happy Hare's own code, in its test
harness (the fork's test/hh): the print goes on, stops when the toolhead is
dry, takes the new spool and goes on. What strands do is
tests/test_ifs_feed.py's.

usage, in a Happy Hare fork checkout with its venv:
  HH=<fork> <fork>/venv/bin/python tests/hh_ifs_feed.py
"""
import importlib
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hh_ifs_recover as base  # noqa: E402
pkg = types.ModuleType('kilnextras')
pkg.__path__ = [os.path.join(HERE, '..', 'plugin', 'extras')]
sys.modules['kilnextras'] = pkg
ifs_feed = importlib.import_module('kilnextras.ifs_feed')


class Runout(base.OnHappyHare):
    # Not the base's own tests again
    test_all_slots_end_parked = test_empty_slots_and_state_unknown = None
    test_print_start_stops_without_its_tool = None

    def printing(self, gcode):
        p = self.hh.printer
        self.file = tempfile.NamedTemporaryFile('w', suffix='.gcode')
        self.addCleanup(self.file.close)
        self.file.write(gcode)
        self.file.flush()
        sd = p.lookup_object('virtual_sdcard')
        sd.get_status = lambda et: {'file_path': self.file.name,
                                    'file_position': 0}
        self.feed = ifs_feed.IfsFeed(base.Config(p))
        self.feed._connect()
        self.feed._ready()
        for g in range(4):
            self.hh.place_filament(g, position=self.sensor - 70.)
            self.mmu.set_gate_parked_at_toolhead(g, True)
        self.hh.run_gcode('MMU_CHANGE_TOOL TOOL=0')
        p.lookup_object('print_stats').set_state('printing')
        p.lookup_object('idle_timeout').set_state('Printing')
        self.hh.run_gcode('MMU_PRINT_START')
        self.hh.settle(3.)
        self.no_errors()
        self.assertEqual(self.mmu.filament_pos, 10)

    def no_errors(self):
        self.assertEqual([e for e in self.hh.errors
                          if 'Automatically heating' not in e], [])
        self.hh.errors.clear()

    def run_out(self):
        self.fil.exhaust(0, at=-20.)
        self.hh.settle(3.)

    def dry(self):
        self.fil.exhaust(0, at=self.sensor + 5.)
        self.hh.settle(8.)

    def new_spool(self):
        self.fil.refill(0, sync=False)
        self.fil.place(0, -5.)
        self.hh.settle(20.)

    def test_one_slot_prints_on_and_takes_the_new_spool(self):
        self.printing('G1 X10 E1\nT0\nG1 X20 E1\n')
        self.run_out()
        self.assertFalse(self.mmu.is_paused())
        self.assertTrue(self.feed.tail)
        self.dry()
        self.assertTrue(self.mmu.is_paused())
        self.assertEqual(self.feed.slot, 0)
        with self.assertRaisesRegex(Exception, 'is empty'):
            self.hh.run_gcode('RESUME')     # no spool yet
        self.assertTrue(self.mmu.is_paused())
        self.hh.errors.clear()
        self.new_spool()
        self.no_errors()
        self.assertFalse(self.mmu.is_paused())
        self.assertGreater(self.fil.tip[0], self.sensor + 13.)
        self.assertEqual((self.feed.slot, self.feed.tail), (None, False))
        self.assertEqual(self.mmu.gate_status[0], 1)
        self.assertEqual(self.mmu.filament_pos, 10)

    def test_several_slots_pause_at_the_inlet(self):
        self.printing('G1 X10 E1\nT1\nG1 X20 E1\n')
        self.run_out()
        self.assertTrue(self.mmu.is_paused())
        self.assertEqual((self.feed.slot, self.feed.tail), (0, False))

    def test_an_idle_slot_running_out(self):
        self.printing('G1 X10 E1\n')
        self.fil.exhaust(1, at=-20.)
        self.hh.settle(3.)
        self.assertEqual((self.feed.slot, self.feed.tail), (None, False))


if __name__ == '__main__':
    unittest.main()
