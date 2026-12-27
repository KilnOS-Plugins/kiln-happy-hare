# Says when a slot's strand moved without the IFS moving it.
#
# Each slot's hall wheel counts whether or not the slot is selected. A parked
# strand whose wheel turns while its gear doesn't drive it was moved by hand
# (or dragged along), and isn't at its parked position any more: a notice, and
# printer.ifs_watch for a screen. Happy Hare's own parked mark stays: with it,
# a load looks for the strand further back; without it, Happy Hare would feed
# the tube's whole length blind.
#
# Which way: one hall sensor reads the same for a wheel turning either way, so
# the direction is only known against the last gear move. That one says whether
# the reading rises or falls going forward from where the wheel stands. Within
# EDGE of the top or bottom of the wave the reading may turn round first, so
# there it is unknown, and the notice doesn't say. It is the direction the
# movement began in. tests/hh_ifs_watch.py plays a recording of 46 moves.
#
# During a print a strand that isn't the printing one has no business moving at
# all: STRAY mm in total, however slowly, stops the print. That is a selector
# on the wrong slot (its gear pushes the strand into the 4-to-1, where it blocks
# the printing one), strands caught in each other, or a hand. In 11 h of prints
# on printer 1 the idle wheels showed 0.0 mm; the strand that jammed one on
# 2026-12-23 had moved 1.1 mm.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

NUM_SLOTS = 4
NOTICE = 5.         # mm in one go; the wheel resolves about 0.3
STRAY = 1.          # mm in all during a print, by a slot that isn't printing
STILL = 2.          # s without movement: it ended
SETTLE = 1.         # s after a gear move the strand may still give a little
POLL = .5
EDGE = .12          # of the wave's height
RISE = .012         # a change of the reading, of full scale (its noise: .0013)
FILAMENT_POS_UNLOADED = 0       # Happy Hare's


class Wheel:
    """One slot's wheel, from its readings. ended() gives a finished movement
    nothing here drove, as (mm, direction): 1 forward, -1 back, 0 not known"""

    def __init__(self):
        self.ref = self.ref_gear = None     # the last reading RISE from before
        self.slope = 0          # going forward the reading 1: rises, -1: falls
        self.mm = self.rest = self.base = None
        self.first = 0          # the first change since it stood, 1 or -1
        self.driven_at = -1e9
        self.moved_at = None

    def readings(self, samples, gear, mm, lo, hi, driven):
        """samples [(print time, reading)]; gear(print time): mm the gear has
        turned, None when it isn't on this slot; mm travelled up to the last
        sample, either way; lo, hi: the wave; driven: something may move it"""
        now = samples[-1][0]
        if driven:
            self.driven_at = now
        ours = now - self.driven_at < SETTLE
        for t, v in samples:
            if self.ref is None:
                self.ref, self.ref_gear = v, gear(t) if gear else None
            if abs(v - self.ref) <= RISE:
                continue
            change = 1 if v > self.ref else -1
            if not ours:
                self.first = self.first or change
            elif gear is not None:
                g = gear(t)
                if self.ref_gear is not None and abs(g - self.ref_gear) > .1:
                    self.slope = change if g > self.ref_gear else -change
                self.ref_gear = g
            self.ref = v
        if self.mm is None or mm < self.mm or ours:     # or it was reset
            self.moved_at = None
            self.base = mm
            self._stand(mm, v, lo, hi)
        elif mm > self.mm:
            self.moved_at = now
        self.mm = mm

    def total(self):
        """mm since the last restart(), or since something here moved it"""
        return 0. if self.mm is None else self.mm - self.base

    def restart(self):
        self.base = self.mm

    def _stand(self, mm, v, lo, hi):
        self.rest, self.first = mm, 0
        self.known = lo is not None and hi is not None and hi > lo \
            and EDGE < (v - lo) / (hi - lo) < 1. - EDGE

    def ended(self, now):
        if self.moved_at is None or now - self.moved_at < STILL:
            return None
        mm = self.mm - self.rest
        way = self.first * self.slope if self.known else 0
        self.moved_at = None
        self.rest, self.first = self.mm, 0
        # Until the gear moves it again nothing says which way is which
        self.slope = 0
        return (mm, way) if mm >= NOTICE else None


class IfsWatch:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.wheels = [Wheel() for _ in range(NUM_SLOTS)]
        self.moved = [None] * NUM_SLOTS     # {'mm':, 'direction':}
        self.mmu = None
        self.gear_at = (None, 0.)
        self.failed = False
        self.print_key = None
        self.printer.register_event_handler('klippy:ready', self._ready)

    def _ready(self):
        self.mmu = self.printer.lookup_object('mmu', None)
        if self.mmu is None:
            return
        self.mcu = self.printer.lookup_object('mcu')
        self.stepper = self.mmu.drive().mmu_gear_stepper.stepper
        for n in range(NUM_SLOTS):
            encoder = self.mmu.mmu_unit(0).encoder_for(n)
            encoder.counter.add_sample_listener(
                lambda samples, n=n, e=encoder: self._readings(n, e, samples))
        self.reactor.register_timer(self._poll, self.reactor.monotonic() + 5.)

    def get_status(self, eventtime):
        return {'moved': [dict(m) if m else None for m in self.moved]}

    def _gear(self, print_time):
        return self.stepper.get_past_mcu_position(print_time) \
            * self.stepper.get_step_dist()

    def _readings(self, n, encoder, samples):
        if self.failed:
            return
        try:
            gear, driven = None, False
            if self.mmu.gate_selected == n:
                gear, at = self._gear, self._gear(samples[-1][0])
                turned = self.gear_at[0] == n \
                    and abs(at - self.gear_at[1]) > .05
                self.gear_at = (n, at)
                if turned:
                    self.moved[n] = None    # the IFS has it again
                driven = turned \
                    or self.mmu.filament_pos != FILAMENT_POS_UNLOADED
            c = encoder.counter
            self.wheels[n].readings(
                samples, gear, c.position * encoder.get_resolution(),
                c.trough, c.peak, driven)
        except Exception:
            logging.exception("ifs_watch")
            self.failed = True

    def _poll(self, eventtime):
        now = self.mcu.estimated_print_time(eventtime)
        if self._check_stray():
            return eventtime + POLL
        for n, wheel in enumerate(self.wheels):
            seen = wheel.ended(now)
            if seen is not None:
                self._notice(n, *seen)
        return eventtime + POLL

    def _parked(self, n):
        # Pulled out, or never parked: there is no position to have lost, and
        # filament may be on its way in
        return self.mmu.gate_parked_at_toolhead[n] and \
            self.mmu.sensor_manager.check_gate_sensor(
                'mmu_entry', n) is not False

    def _check_stray(self):
        """True when a print was stopped for a strand that isn't printing"""
        mmu = self.mmu
        key = (mmu.gate_selected if mmu.is_printing()
               and not mmu.is_printer_paused() else None)
        if key is None or key != self.print_key:
            # A start, a resume or another slot: count from here
            self.print_key = key
            for wheel in self.wheels:
                wheel.restart()
            return False
        for n, wheel in enumerate(self.wheels):
            if n == key or wheel.total() < STRAY or not self._parked(n):
                continue
            mm = wheel.total()
            self.print_key = None
            self.moved[n] = {'mm': round(mm, 1), 'direction': 'unknown'}
            logging.info("ifs_watch: slot %d moved %.1f mm while slot %d prints",
                         n + 1, mm, key + 1)
            msg = ("Slot %d (T%d): its filament moved while slot %d (T%d) is"
                   " printing" % (n + 1, n, key + 1, key))
            self.reactor.register_callback(
                lambda e: self.gcode.run_script('MMU_PAUSE MSG="%s"' % (msg,)))
            return True
        return False

    def _notice(self, n, mm, way):
        if not self._parked(n):
            return
        before = self.moved[n]
        self.moved[n] = {'mm': round(mm + (before['mm'] if before else 0.)),
                         'direction': ('back', 'unknown', 'forward')[way + 1]
                         if before is None else 'unknown'}
        msg = ("Slot %d (T%d): its filament moved about %.0f mm%s without the"
               " IFS moving it. It isn't at its parked position any more."
               " IFS_RECOVER parks it again" % (
                   n + 1, n, mm, {1: " forward", -1: " back", 0: ""}[way]))
        self.gcode.respond_raw("!! " + msg)
        self.gcode.respond_raw("// action:notify " + msg)   # HelixScreen


def load_config(config):
    return IfsWatch(config)
