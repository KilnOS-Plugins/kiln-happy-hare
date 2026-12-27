#!/usr/bin/env python3
"""RESUME after a runout (plugin/extras/ifs_feed.py) on a simulated slot: the
old strand, held by the extruder, its tail somewhere past the inlet; the new
strand's end behind it."""
import importlib
import io
import os
import sys
import types
import unittest

# extras is a package in Klipper only
extras = types.ModuleType('extras')
extras.__path__ = [os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'plugin', 'extras')]
sys.modules['extras'] = extras
fd = importlib.import_module('extras.ifs_feed')

GEAR, WHEEL, HEAD = 40., 85., 640.      # mm past the inlet


class Sim:
    """tail: the old strand's end. new: the new strand's (None: no spool).
    push_at: the gear-only step at which a hand pushes it into the gear"""

    def __init__(self, tail=5., new=0., push_at=0, spool_stuck=False):
        self.tail, self.new, self.push_at = tail, new, push_at
        self.spool_stuck, self.turned, self.gears = spool_stuck, 0., 0
        self.extruded, self.log = 0., []

    def say(self, msg):
        self.log.append(msg)

    def inlet(self, n):
        return self.new is not None

    def tube(self, n):
        return 600.

    def head(self):
        return self.tail < HEAD or (self.new or 0.) >= HEAD

    def feed_to_head(self, mm):
        done = 0.
        while done < mm and not self.head():
            self.move(5., 'gear')
            done += 5.
        return done, self.head()

    def wheels(self):
        return [self.turned, 0., 0., 0.]

    def move(self, mm, motor):
        if motor == 'both':
            self.extruded += mm
            on = self.tail < WHEEL
            self.tail += mm
            if on:
                self.turned += mm
        else:
            self.gears += 1
            if self.push_at is not None and self.gears >= self.push_at \
                    and self.new is not None and self.new < GEAR:
                self.new = min(GEAR, self.tail)
        if self.new is None or self.new < GEAR or self.spool_stuck:
            return
        go = min(mm, self.tail - self.new)
        if self.new + go >= WHEEL and not (motor == 'both' and on):
            self.turned += go
        self.new += go


def feed(**kw):
    sim = Sim(**kw)
    fd.Feed(sim, 0).run()
    return sim


class AfterARunout(unittest.TestCase):
    def test_new_end_pushed_in_later(self):
        for push_at in (1, 5, 30):
            sim = feed(push_at=push_at)
            self.assertLess(sim.tail - sim.new, 1.)
            self.assertIn("feeds", sim.log[-1])

    def test_old_end_already_past_the_wheel(self):
        sim = feed(tail=160., push_at=8)
        self.assertLess(sim.tail - sim.new, 1.)

    def test_new_end_right_behind_the_old(self):
        sim = feed(tail=45., new=44.)
        self.assertEqual(sim.gears, 0)
        self.assertLessEqual(sim.extruded, fd.PASSED + fd.PROVE)

    def test_the_toolhead_ran_dry(self):
        for push_at in (1, 12):
            sim = feed(tail=645., push_at=push_at)
            self.assertGreaterEqual(sim.new, HEAD)
            self.assertLessEqual(sim.extruded, fd.PROVE)

    def test_dry_and_the_new_end_already_on_its_way(self):
        sim = feed(tail=645., new=300.)
        self.assertGreaterEqual(sim.new, HEAD)

    def test_dry_and_stuck_in_the_tube(self):
        sim = Sim(tail=645., push_at=1)
        sim.feed_to_head = lambda mm: (mm, False)
        with self.assertRaisesRegex(fd.FeedError, "didn't reach"):
            fd.Feed(sim, 0).run()

    def test_no_spool(self):
        with self.assertRaisesRegex(fd.FeedError, "is empty"):
            feed(new=None)

    def test_never_taken(self):
        with self.assertRaisesRegex(fd.FeedError, "didn't take"):
            feed(push_at=None)

    def test_doesnt_follow(self):
        sim = Sim(push_at=1)
        move = sim.move

        def sticks(mm, motor):
            sim.spool_stuck = sim.spool_stuck or (
                motor == 'both' and sim.gears > 0)
            move(mm, motor)
        sim.move = sticks
        with self.assertRaisesRegex(fd.FeedError, "doesn't follow"):
            fd.Feed(sim, 0).run()


class OtherSlots(unittest.TestCase):
    MOVES = b'G1 X100.123 Y50.456 E.0123\n' * 9000    # several chunks

    def one(self, *parts):
        return fd.one_tool(io.BytesIO(self.MOVES.join(parts)), 0,
                           lambda: None)

    def test_one_slot(self):
        self.assertTrue(self.one(b'', b''))
        self.assertTrue(self.one(b'T0\n', b'T0 ; again\n', b'M104 S0 T1\n',
                                 b'TIMELAPSE_TAKE_FRAME\n; T1\n'))

    def test_several(self):
        for line in (b'T1\n', b'  T2 ; red\n', b'M600\n', b'T3',
                     b'T1\r\n', b'MMU_CHANGE_TOOL TOOL=1\n'):
            self.assertFalse(self.one(b'T0\n', b'', line), line)


class OneFeedAtATime(unittest.TestCase):
    """2026-12-24, printer 1: a feed of 80 s, and 13 RESUMEs behind it"""
    def poller(self, resume):
        f = fd.IfsFeed.__new__(fd.IfsFeed)
        f.slot, f.tail, f.failed, f.started = 0, True, False, False
        self.callbacks = []
        error = type('error', (Exception,), {})
        ns = types.SimpleNamespace
        f.printer = ns(command_error=error)
        f.reactor = ns(monotonic=lambda: 0.,
                       register_callback=self.callbacks.append)
        f.mmu = ns(is_paused=lambda: True, sensor_manager=ns(
            check_gate_sensor=lambda name, n: True))
        f._waiting = lambda: f.slot
        f._head = lambda: False
        f.gcode = ns(run_script=lambda script: resume(f, error),
                     respond_raw=lambda msg: None)
        return f

    def test_polls_during_a_feed(self):
        def resume(f, error):
            for _ in range(20):
                f._poll(0.)
        f = self.poller(resume)
        f._poll(0.)
        f._poll(0.)
        self.assertEqual(len(self.callbacks), 1)
        self.callbacks.pop()(0.)
        self.assertEqual(self.callbacks, [])

    def test_a_failed_feed_isnt_repeated(self):
        def resume(f, error):
            f._poll(0.)
            raise error("doesn't follow")
        f = self.poller(resume)
        f._poll(0.)
        self.callbacks.pop()(0.)
        self.assertTrue(f.failed)
        f._poll(0.)
        self.assertEqual(self.callbacks, [])


class TheGapAtTheToolhead(unittest.TestCase):
    """The new end follows some mm behind the old one: the toolhead's sensor
    sees that too"""
    def sensor(self, gap, joined=(0, 700.)):
        ns = types.SimpleNamespace
        f = fd.IfsFeed.__new__(fd.IfsFeed)
        self.at = 100.
        def pause(until):
            self.at += .5
        self.paused = []
        self.helper = ns(_runout_event_handler=self.paused.append,
                         min_event_systime=0., event_delay=3.)
        objects = {
            'filament_switch_sensor toolhead': ns(runout_helper=self.helper),
            'toolhead': ns(get_position=lambda: [0., 0., 0., self.at])}
        f.printer = ns(lookup_object=lambda name, default=None:
                       objects.get(name, default))
        f.reactor = ns(monotonic=lambda: 50., pause=pause)
        f.mmu = ns(gate_selected=0, filament_pos=fd.FILAMENT_POS_LOADED,
                   is_in_print=lambda: True, is_paused=lambda: False)
        f._head = lambda: self.at >= 100. + gap
        f.joined = joined
        f._watch_head()
        self.helper._runout_event_handler(50.)
        return f

    def test_a_short_gap_passes(self):
        f = self.sensor(gap=2.)
        self.assertEqual(self.paused, [])
        self.assertIsNone(f.joined)
        self.assertEqual(self.helper.min_event_systime, 53.)

    def test_a_long_one_pauses(self):
        f = self.sensor(gap=50.)
        self.assertEqual(len(self.paused), 1)
        self.assertLessEqual(self.at - 100., fd.GAP)
        self.assertIsNone(f.joined)

    def test_without_a_refill_it_pauses_at_once(self):
        self.sensor(gap=2., joined=None)
        self.assertEqual(self.paused, [50.])
        self.assertEqual(self.at, 100.)

    def test_long_after_the_refill_too(self):
        self.sensor(gap=2., joined=(0, 90.))
        self.assertEqual(len(self.paused), 1)
        self.assertEqual(self.at, 100.)


if __name__ == '__main__':
    unittest.main()
