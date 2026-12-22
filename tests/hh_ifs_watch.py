#!/usr/bin/env python3
"""The direction (plugin/extras/ifs_watch.py) on a recording: gear
moves of a slot on an AD5X, through Happy Hare's own counter. Each move is
played as a hand's after the gear's before it: the watch must tell how far,
and which way or that it can't.

usage: HH=<fork> <fork>/venv/bin/python tests/hh_ifs_watch.py
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HH = os.environ.get('HH', os.path.expanduser('~/workspace/hh-v014'))
sys.path.insert(0, HH)
sys.path.insert(0, os.path.join(HERE, '..', 'plugin', 'extras'))
os.chdir(HH)
from test import test_mmu_analog_encoder as ta  # noqa: E402
import ifs_watch  # noqa: E402

RESOLUTION = 5.263
PAUSE = 5.


def play(readings, moves, hand):
    """The moves up to 'hand' by the gear, that one by a hand PAUSE later"""
    case = ta.CounterTestCase()
    c = case.make(analog_interpolate=1, analog_min=.505, analog_max=.835)
    wheel = ifs_watch.Wheel()
    start, end = moves[hand][:2]

    def gear(t):
        # .5 s of rest at each end of a recorded move
        return sum(mm * min(max((t - a - .5) / max(b - a - 1., .1), 0.), 1.)
                   for a, b, mm in moves[:hand])
    before = 0.
    for t, v in readings:
        if t > end:
            break
        case.adc().callback([(t, v)])
        driven = abs(gear(t) - before) > .05
        before = gear(t)
        wheel.readings([(t + (PAUSE if t > start else 0.), v)], gear,
                       c.position * RESOLUTION, c.trough, c.peak, driven)
    return wheel.ended(end + PAUSE + 3.)


class Recorded(unittest.TestCase):
    def test_distance_and_direction(self):
        with open(os.path.join(HERE, 'ifs_wheel_moves.json')) as f:
            d = json.load(f)
        told = unknown = 0
        for i in range(1, len(d['moves'])):
            mm = d['moves'][i][2]
            seen = play(d['readings'], d['moves'], i)
            if abs(mm) < ifs_watch.NOTICE * 1.6:
                continue
            self.assertIsNotNone(seen, "move %d: %s mm" % (i, mm))
            # Short of it by the slack at a reversal and the 4 Hz recording
            self.assertTrue(.6 < seen[0] / abs(mm) < 1.1, "move %d: %s mm, %s"
                            % (i, mm, seen))
            if seen[1]:
                self.assertEqual(seen[1] > 0, mm > 0, "move %d: %s mm, %s"
                                 % (i, mm, seen))
                told += 1
            else:
                unknown += 1
        print("direction told %d, unknown %d" % (told, unknown))
        self.assertGreater(told, unknown)


if __name__ == '__main__':
    unittest.main()
