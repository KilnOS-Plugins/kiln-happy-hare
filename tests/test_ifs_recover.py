#!/usr/bin/env python3
"""IFS_RECOVER (plugin/extras/ifs_recover.py) on a simulated filament path.

A strand is the position of its end, mm past its gear: the wheel, the 4-to-1,
the toolhead sensor, the extruder's gears, the blade, the nozzle. The gear
moves it when the cam is on its slot and nothing holds it.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'plugin', 'extras'))
import ifs_recover as ir  # noqa: E402

WHEEL, SENSOR = 45., 600.
COMBINER, GEARS = SENSOR - 40., SENSOR + 13.
BLADE, NOZZLE = SENSOR + 43., SENSOR + 85.
PARKED = SENSOR - 70.


class Sim:
    """ends: each slot's end (None: empty). gone: slots whose gear lost it"""

    def __init__(self, *ends, piece=False, bad_homes=0, cam_off=0,
                 spool_held=(), cuts=True, frees_hot=True, slack=0.,
                 hand=None, slips_at=None):
        self.ends = list(ends) + [None] * (4 - len(ends))
        self.piece, self.bad_homes, self.cam_off = piece, bad_homes, cam_off
        self.spool_held, self.cuts = spool_held, cuts
        self.frees_hot = frees_hot
        # (slot, mm, times): a hand moves that strand each time another slot
        # is fed after it was parked; slips_at: the selection from which the
        # cam is a slot off
        self.hand, self.slips_at, self.selects = hand, slips_at, 0
        # What a strand held at its end still moves at the gear: the slack
        # in its tube, now pushed all the way forward
        self.slack = slack
        self.taken = [0.] * 4
        self.frozen = {n for n, e in enumerate(self.ends)
                       if e is not None and e > BLADE}
        self.turned = [0.] * 4
        self.sel = None
        self.hot = False
        self.gone = set()
        self.log, self.park, self.homes, self.cutcount = [], set(), 0, 0
        self.ground = [0.] * 4

    def say(self, msg):
        self.log.append(msg)

    def inlet(self, n):
        return self.ends[n] is not None

    def head(self):
        return self.piece or any(e is not None and e >= SENSOR
                                 for e in self.ends)

    def wheels(self):
        return list(self.turned)

    def tube(self, n):
        return 600.

    def home(self):
        self.homes += 1
        self.sel = None

    def select(self, n):
        self.sel = n
        self.selects += 1
        if self.selects == self.slips_at:
            self.cam_off = 1

    def _gripped(self):
        if self.homes <= self.bad_homes:
            return None
        n = self.sel + self.cam_off
        if n > 3 or self.ends[n] is None or n in self.gone:
            return None
        return n

    def _shift(self, n, mm, extruder=False):
        """Move slot n's end; returns the mm it moved"""
        end = self.ends[n]
        if mm > 0:
            # The extruder's gears stop an end when they don't turn
            stop = NOZZLE if extruder else GEARS
            for o, e in enumerate(self.ends):
                if o != n and e is not None and e > COMBINER:
                    stop = min(stop, COMBINER)
            if self.piece:
                stop = min(stop, SENSOR)
            mm = max(0., min(mm, stop - end))
        new = end + mm
        self.turned[n] += max(0., max(end, new) - max(WHEEL, min(end, new)))
        self.ends[n] = new
        if new <= 0:
            self.gone.add(n)
        return abs(mm)

    def move(self, mm, motor):
        n = self._gripped()
        both = motor == 'both'
        held = lambda i: i in self.frozen and not self.hot  # noqa: E731
        moved = None
        if both:
            for i, e in enumerate(self.ends):
                if e is not None and e >= GEARS:
                    if held(i) or i in self.spool_held:
                        self.ground[i] += abs(mm)
                    else:
                        self._shift(i, mm, True)
                        moved = i
                    if self.hot and self.frees_hot:
                        self.frozen.discard(i)
        if n is None or n == moved:
            return
        end = self.ends[n]
        if held(n) or n in self.spool_held or end > GEARS:
            # The gear takes up the slack, then slips: the extruder or the
            # plug holds the end
            new = max(-self.slack, min(0., self.taken[n] + mm))
            self.turned[n] += abs(new - self.taken[n])
            self.taken[n] = new
            return
        self._shift(n, mm)

    def feed_to_head(self, mm):
        if self.hand and self.hand[2] and self.hand[0] in self.park \
                and self.sel != self.hand[0]:
            n, by, times = self.hand
            self.hand = (n, by, times - 1)
            self._shift(n, by)
        if self.head():
            return 0., True
        n = self._gripped()
        for i in range(int(mm)):
            if n is not None and n not in self.spool_held:
                self._shift(n, 1.)
            if self.head():
                return float(i + 1), True
        return float(mm), False

    def cut(self):
        self.cutcount += 1
        if self.cuts:
            for i, e in enumerate(self.ends):
                if e is not None and e > BLADE:
                    self.ends[i] = BLADE
                    self.frozen.discard(i)

    def heat(self, n):
        self.hot = True

    def parked(self, n):
        self.park.add(n)

    def unparked(self, n):
        self.park.discard(n)


def run(sim, **kw):
    r = ir.Recovery(sim, **kw)
    r.run()
    return [s.result for s in r.slots]


class Recover(unittest.TestCase):
    def ok(self, sim, *want, **kw):
        got = run(sim, **kw)
        for n, (g, w) in enumerate(zip(got, want)):
            self.assertEqual(g if w in ('parked', 'empty') else 'other',
                             w if w in ('parked', 'empty') else 'other',
                             "slot %d: %s\n%s" % (n, g, "\n".join(sim.log)))
            if w == 'parked':
                self.assertAlmostEqual(sim.ends[n], PARKED, delta=2.)
        self.assertEqual(sim.gone, set(), "a strand left its gear")
        self.assertLessEqual(max(sim.ground), 40.)
        return got

    def test_all_parked(self):
        sim = Sim(PARKED, PARKED, PARKED, PARKED)
        self.ok(sim, *['parked'] * 4)
        self.assertEqual((sim.cutcount, sim.homes, sim.hot), (0, 1, False))

    def test_loaded_normally_is_cut_cold_and_parked(self):
        sim = Sim(PARKED, PARKED, PARKED, NOZZLE)
        self.ok(sim, *['parked'] * 4, first=3)
        self.assertEqual((sim.cutcount, sim.hot), (1, False))

    def test_only_strand_loaded(self):
        self.ok(Sim(None, None, None, NOZZLE), 'empty', 'empty', 'empty',
                'parked')

    def test_end_short_of_the_extruder(self):
        # printer 1, 2026-12-22: on the sensor, not in the gears, and the
        # first home left the cam nowhere
        sim = Sim(SENSOR + 6, PARKED, PARKED, PARKED, bad_homes=1)
        self.ok(sim, *['parked'] * 4, first=0)
        self.assertEqual((sim.homes, sim.cutcount), (2, 0))

    def test_end_against_the_extruder(self):
        self.ok(Sim(GEARS, PARKED, PARKED, PARKED), *['parked'] * 4, first=0)

    def test_every_single_end(self):
        # One strand's end anywhere from just past its gear to the nozzle,
        # the others parked: never lost, always parked
        for mm in range(5, int(NOZZLE) + 1, 3):
            with self.subTest(end=mm):
                self.ok(Sim(float(mm), PARKED, PARKED, PARKED),
                        *['parked'] * 4, first=2)

    def test_every_pair(self):
        for a in range(5, int(NOZZLE) + 1, 11):
            for b in range(5, int(NOZZLE) + 1, 11):
                if a > COMBINER and b > COMBINER and min(a, b) > GEARS:
                    continue    # two can't both be in the extruder
                with self.subTest(a=a, b=b):
                    self.ok(Sim(float(a), PARKED, float(b), None), 'parked',
                            'parked', 'parked', 'empty')

    def test_slack_in_the_tube_is_not_a_free_strand(self):
        # printer 2, 2026-12-22: T1 held in the extruder, the nudge only took
        # up its slack
        for slack in (6., 12., 25., 60.):
            for end in (GEARS + 4., BLADE, NOZZLE):
                for first in (None, 1, 3):
                    with self.subTest(slack=slack, end=end, first=first):
                        sim = Sim(PARKED, end, None, PARKED, slack=slack)
                        self.ok(sim, 'parked', 'parked', 'empty', 'parked',
                                first=first)
                        self.assertFalse(sim.hot)

    def test_held_strand_before_one_not_in_its_gear(self):
        # printer 2, 2026-12-22, second run: T0 not in its gear, T3 held
        sim = Sim(PARKED, PARKED, None, GEARS + 8., slack=12.)
        sim.gone.add(0)
        got = run(sim)
        self.assertEqual(got[1:], ['parked', 'empty', 'parked'])
        self.assertIn("push it in", got[0])
        self.assertEqual(sim.cutcount, 1)
        self.assertFalse(any("Slot 1" in m and "pulling" in m
                             for m in sim.log), sim.log)

    def test_saved_slot_wrong(self):
        self.ok(Sim(PARKED, SENSOR + 6, PARKED, PARKED), *['parked'] * 4,
                first=3)

    def test_two_in_the_combiner(self):
        self.ok(Sim(COMBINER + 20, SENSOR + 5, 300., PARKED),
                *['parked'] * 4)

    def test_pulled_back_by_hand(self):
        self.ok(Sim(SENSOR - 300, WHEEL + 100, PARKED, None), 'parked',
                'parked', 'parked', 'empty')

    def test_end_at_and_behind_the_wheel(self):
        self.ok(Sim(WHEEL, WHEEL - 15, PARKED, PARKED), *['parked'] * 4)

    def test_uncut_strand_stops_without_heat(self):
        sim = Sim(NOZZLE, PARKED, None, None, cuts=False)
        with self.assertRaisesRegex(ir.RecoverError, "HEAT=1"):
            run(sim, first=0)
        self.assertFalse(sim.hot)
        self.assertLessEqual(max(sim.ground), 24.)

    def test_uncut_strand_comes_out_hot_and_wants_a_trim(self):
        sim = Sim(NOZZLE, PARKED, None, None, cuts=False)
        got = self.ok(sim, 'other', 'parked', 'empty', 'empty', first=0,
                      heat=True)
        self.assertIn("cut its end", got[0])
        self.assertLess(sim.ends[0], COMBINER)

    def test_loose_piece(self):
        sim = Sim(PARKED, PARKED, PARKED, PARKED, piece=True)
        with self.assertRaisesRegex(ir.RecoverError, "loose piece"):
            run(sim, heat=True)
        self.assertEqual((sim.cutcount, sim.hot), (0, False))

    def test_piece_and_no_strands(self):
        with self.assertRaisesRegex(ir.RecoverError, "piece is left"):
            run(Sim(piece=True))

    def test_gear_drives_nothing(self):
        sim = Sim(PARKED, PARKED, PARKED, PARKED, bad_homes=9)
        with self.assertRaisesRegex(ir.RecoverError, "isn't moving any"):
            run(sim)
        self.assertEqual(sim.homes, 2)

    def test_cam_one_slot_off(self):
        with self.assertRaisesRegex(ir.RecoverError, "selector is off"):
            run(Sim(PARKED, PARKED, PARKED, PARKED, cam_off=1))

    def test_selector_slips_on_the_way(self):
        # Selections 1-4 are the nudges; from a later one the cam is off
        for at in (5, 6, 7, 9, 10):
            with self.subTest(at=at):
                sim = Sim(PARKED, PARKED, PARKED, PARKED, slips_at=at)
                with self.assertRaisesRegex(ir.RecoverError,
                                            "selector is off"):
                    run(sim)
                self.assertEqual(sim.gone, set())

    def test_moved_by_hand_after_it_was_parked(self):
        for by in (-200., -40., -8., 8., 25.):
            with self.subTest(by=by):
                sim = Sim(PARKED, PARKED, PARKED, PARKED, hand=(0, by, 1))
                self.ok(sim, *['parked'] * 4)
                self.assertTrue(any("moved after" in m for m in sim.log))
                self.assertEqual(sim.park, {0, 1, 2, 3})

    def test_keeps_being_moved(self):
        sim = Sim(PARKED, PARKED, PARKED, PARKED)
        r = ir.Recovery(sim)
        moved = r._moved_since
        r._moved_since = lambda: (sim._shift(0, -40.), moved())[1]
        r.run()
        self.assertIn("keeps moving", r.slots[0].result)
        self.assertNotIn(0, sim.park)

    def test_spool_held(self):
        got = self.ok(Sim(PARKED, PARKED, PARKED, PARKED, spool_held=(2,)),
                      'parked', 'parked', 'other', 'parked')
        self.assertIn("push it in", got[2])

    def test_all_empty(self):
        self.ok(Sim(), *['empty'] * 4)


if __name__ == '__main__':
    unittest.main()
