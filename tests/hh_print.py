#!/usr/bin/env python3
"""A sliced multi-color print on Happy Hare's own code (the fork's test/hh):
every line that extrudes must move the filament of its tool's slot, through
the nozzle. The plugin's T<n>, _MMU_PRINT_START and IFS_LOAD run as written;
X/Y/Z, heat and the purge box don't exist here, and the cut is the harness's.

usage, in a Happy Hare fork checkout with its venv:
  HH=<fork> <fork>/venv/bin/python tests/hh_print.py [FILE.gcode ...]
Without a file: the harness's small built-in print.
"""
import configparser
import logging
import os
import re
import sys

import jinja2

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = [os.path.abspath(f) for f in sys.argv[1:]]
HH = os.environ.get('HH', os.path.expanduser('~/workspace/hh-v014'))
sys.path.insert(0, HH)
os.chdir(HH)
from test.hh import session  # noqa: E402
from test.test_mmu_park_at_toolhead_preload import PROFILE  # noqa: E402

logging.getLogger().setLevel(logging.CRITICAL)
cp = configparser.RawConfigParser(strict=False)
cp.read(os.environ.get('CFG', os.path.join(
    HERE, '..', 'plugin', 'mmu-flashforge-ifs.cfg')))
ENV = jinja2.Environment('{%', '%}', '{', '}')
MACROS = {n: ENV.from_string(cp.get('gcode_macro ' + n, 'gcode'))
          for n in ('T0', 'T1', 'T2', 'T3', '_MMU_PRINT_START', 'IFS_LOAD')}
FILAMENT_POS_LOADED = 10     # mmu_constants, only there after session()
NOT_HERE = ('_KILN_PRINT_START', '_MMU_START_CHECK', 'M104', 'M109')


class Wrong(Exception):
    pass


def refuse(msg):
    raise Wrong(msg)


class Print:
    def __init__(self, ttg=None):
        self.hh = session(PROFILE)
        self.hh.build()
        self.hh.boot(calibrate=True)
        self.mmu = self.hh.mmu
        # No sensor before the toolhead's; the rest as the plugin sets it
        for opt in ('gate_preload_endstop=none',
                    'gate_preload_parking_distance=0'):
            self.hh.run_gcode('MMU_TEST_CONFIG UNIT=0 ' + opt)
        for sec, names in (
                ('mmu_unit_parameters ifs', (
                    'park_at_toolhead', 'gate_homing_endstop',
                    'gate_parking_distance', 'toolhead_unload_safety_margin',
                    'sync_to_extruder', 'sync_form_tip', 'sync_purge')),
                ('mmu_parameters', ('force_form_tip_standalone',
                                    'force_purge_standalone'))):
            for n in names:
                self.hh.run_gcode('MMU_TEST_CONFIG UNIT=0 %s=%s' % (
                    n, cp.get(sec, n)))
        self.fil = self.hh.filament()
        sensor = self.fil.layout['toolhead']
        for g in range(4):
            self.hh.place_filament(g, position=sensor - 70.)
            self.mmu.gate_parked_at_toolhead[g] = True
            self.hh.run_gcode('MMU_GATE_MAP GATE=%d AVAILABLE=1 MATERIAL=PETG'
                              ' TEMP=240' % (g,))
        self.ttg = ttg or [0, 1, 2, 3]
        for t, g in enumerate(self.ttg):
            self.hh.run_gcode('MMU_TTG_MAP TOOL=%d GATE=%d' % (t, g))
        self.hh.heat_extruder(240)
        self.moved, self.printed, self.changes = {}, [0.] * 4, 0
        self.nozzle, self.known = None, 0
        advance = self.fil.advance

        def seen(gate, delta, reason=''):
            out = advance(gate, delta, reason)
            if reason == 'toolhead extrusion':
                self.moved[gate] = self.moved.get(gate, 0.) + delta
                # Printed plastic is gone: the strand ends at the nozzle
                # (the harness lets it grow past it)
                if self.nozzle and self.fil.tip[gate] > self.nozzle:
                    self.fil.tip[gate] = self.nozzle
            return out
        self.fil.advance = seen
        self.hh.run_gcode('M83')
        self.check_errors()
        self.expect = None

    def state(self, state):
        """As virtual_sdcard: Happy Hare sees the print start"""
        self.hh.printer.lookup_object('print_stats').set_state(state)
        self.hh.printer.lookup_object('idle_timeout').set_state('Printing')
        self.hh.reactor.advance(0.)

    def check_errors(self):
        bad = [e for e in self.hh.errors[self.known:]
               if 'heating extruder' not in e]
        if bad:
            raise Wrong(bad[0])

    def macro(self, name, **params):
        raw = ' '.join('%s=%s' % kv for kv in params.items())
        out = MACROS[name].render(
            printer={'mmu': self.mmu.get_status(0.),
                     'extruder': {'target': 240.}},
            params=params, rawparams=raw, action_raise_error=refuse)
        for line in out.splitlines():
            if line.strip() and not line.strip().startswith(NOT_HERE):
                self.hh.run_gcode(line.strip())
        self.check_errors()

    def tool(self, t):
        self.macro('T%d' % (t,))
        self.expect = self.ttg[t]
        self.changes += 1
        self.in_nozzle()

    def in_nozzle(self):
        if (self.mmu.filament_pos != FILAMENT_POS_LOADED
                or self.mmu.gate_selected != self.expect):
            raise Wrong("slot %d wanted, slot %d selected, position %d" % (
                self.expect + 1, self.mmu.gate_selected + 1,
                self.mmu.filament_pos))
        if self.nozzle is None:
            self.nozzle = self.fil.tip[self.expect]     # the first load
        in_head = [g for g in range(4)
                   if self.fil.tip[g] >= self.fil.layout['toolhead']]
        if in_head != [self.expect] or self.fil.tip[self.expect] < self.nozzle - 1.:
            raise Wrong("slot %d wanted, in the toolhead: %s" % (
                self.expect + 1, [g + 1 for g in in_head]))

    def extrude(self, e):
        self.moved.clear()
        self.hh.gcode.run_script('G1 E%.5f F1500' % (e,))
        got = {g: d for g, d in self.moved.items() if abs(d) > 1e-6}
        if set(got) != {self.expect} or abs(got[self.expect] - e) > 1e-3:
            raise Wrong("slot %d should move %.3f mm, moved: %s" % (
                self.expect + 1, e, {g + 1: round(d, 3)
                                     for g, d in got.items()}))
        self.printed[self.expect] += e

    def play(self, path, lump=0., at=None):
        """at: {change number: function} run after that tool change; lump:
        extrusion collected up to this many mm (long files)"""
        rel, last, owed, lines = True, 0., 0., 0
        want = [0.] * 4
        started = False
        for line in open(path, encoding='utf-8', errors='replace'):
            line = line.split(';', 1)[0].strip()
            if not line:
                continue
            word = line.split(None, 1)[0].upper()
            tool = re.match(r'T(\d+)$', word)
            if word == 'PRINT_START' or (tool and not started):
                started = True
                self.state('printing')
                first = (re.search(r'\bTOOL=(\d+)', line) or tool)
                if first:
                    self.macro('_MMU_PRINT_START', TOOL=first.group(1),
                               EXTRUDER=240)
                    self.expect = self.ttg[int(first.group(1))]
                    self.in_nozzle()
                if not tool:
                    continue
            if word in ('M82', 'M83'):
                rel = word == 'M83'
            elif word == 'G92' and 'E' in line:
                last = 0.
            elif tool:
                if owed:
                    self.extrude(owed)
                    owed = 0.
                self.tool(int(tool.group(1)))
                if at and self.changes in at:
                    at[self.changes](self)
            elif word in ('G0', 'G1', 'G2', 'G3'):
                m = re.search(r'\bE(-?[\d.]+)', line)
                if not m or self.expect is None:
                    continue
                v = float(m.group(1))
                e, last = (v, last) if rel else (v - last, v)
                lines += 1
                want[self.expect] += e
                owed += e
                if abs(owed) > lump and owed:
                    self.extrude(owed)
                    owed = 0.
        if owed:
            self.extrude(owed)
        self.check_errors()
        for g in range(4):
            if abs(want[g] - self.printed[g]) > .01:
                raise Wrong("slot %d: %.2f mm in the file, %.2f printed" % (
                    g + 1, want[g], self.printed[g]))
        return lines

    def report(self, name, lines):
        print("ok   %s: %d tool changes, %d extruding lines, mm per slot %s"
              % (name, self.changes, lines,
                 [round(v, 1) for v in self.printed]), flush=True)


def swapped_in_pause(p):
    """Paused, another slot loaded by hand with IFS_LOAD and the print's own
    put back, as when a spool is changed"""
    own = p.expect
    p.hh.run_gcode('MMU_PAUSE FORCE_IN_PRINT=1')
    if not p.mmu.is_paused():
        raise Wrong('not paused')
    p.known = len(p.hh.errors)      # the pause itself
    for g in ((own + 2) % 4, own):
        p.macro('IFS_LOAD', CHANNEL=str(g + 1))
        p.expect = g
        p.in_nozzle()
    p.hh.run_gcode('RESUME')
    p.state('printing')
    p.check_errors()


def main():
    from test.hh.print_job import BUILTIN_JOB
    failed = 0
    for path in FILES or [BUILTIN_JOB]:
        name = os.path.basename(path)
        lump = 50. if os.path.getsize(path) > 5e6 else 0.
        runs = [("as sliced", None, None),
                ("slots swapped by hand in a pause, IFS_LOAD", None,
                 {2: swapped_in_pause}),
                ("T0-T3 on slots 4 3 2 1", [3, 2, 1, 0], None)]
        for what, ttg, at in runs[:1] if lump else runs:
            p = Print(ttg)
            try:
                p.report("%s, %s" % (name, what), p.play(path, lump, at))
            except Wrong as e:
                failed += 1
                print("FAIL %s, %s, tool change %d: %s" % (
                    name, what, p.changes, e), flush=True)
            finally:
                p.hh.close()
    return failed


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
