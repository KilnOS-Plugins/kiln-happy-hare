# After a runout: the new spool fed in behind the old strand.
#
# A slot's inlet reads empty about 60 cm before the nozzle does. Happy Hare
# paused there, with the old strand in the tube: too far in for the slot to
# pull out, too near for a load ("Filament is loaded"), and RESUME didn't
# check that anything feeds. 2026-12-24, printer 1: a new spool pushed in,
# RESUME, 20 mm later "a clog/tangle has been detected".
#
# A print with one slot now goes on until the toolhead's sensor reads empty
# (Kiln's own pause). Then, by itself once the slot has a new spool:
#   1. the gear alone, until it takes the new end (someone pushes it in)
#   2. the gear alone, up to the toolhead sensor
#   3. extruder and gear: the wheel must follow
# and the print resumes; the last of the old strand, below the sensor, is
# printed. While the old end is in the tube the slot's wheel stands still,
# so its clog check is off.
#
# A print with several slots pauses at the inlet as before: a tool change
# would need the slot's gear on the old strand. There RESUME feeds:
#   1. extruder and gear, until the old end has passed the wheel
#   2. the gear alone, until it takes the new end
#   3. the gear alone, until the new end meets the old one
#   4. extruder and gear: the wheel must follow
# The two ends don't quite touch, so later in the print the toolhead's
# sensor sees a gap: a short one doesn't pause.
#
# Feed is the routine; FeedRig is what it does to the printer
# (tests/test_ifs_feed.py has a simulated one).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import re

from . import ifs_recover

FILAMENT_POS_LOADED = 10    # Happy Hare's (extras/mmu/mmu_constants.py)

STEP = 10.          # mm
SMALL = 5.          # mm, once the new end moves: it may meet the old one
FOLLOW = .4         # the wheel must show this much of a move
STILL = 2           # steps in a row without the wheel: nothing moves it
PASSED = 200.       # mm with the wheel turning all along: longer than from
                    # the inlet past the wheel, so the new spool turns it
TAKE_TRIES = 40     # steps of the gear alone for it to take the new end:
                    # about a minute
PROVE = 40.         # mm, the last check
PURGE_SPEED = 4.    # mm/s through the nozzle
POLL = .5           # s
GAP = 6.            # mm between the old end and the new one that may pass the
                    # toolhead sensor; the extruder's gears are 13 mm past it


CHUNK = 32768       # bytes: some 40 ms on the AD5X
SWAPS = re.compile(
    rb'^[ \t]*(?:T(\d+)\s*(?:;|$)|(?:MMU_CHANGE_TOOL|MMU_LOAD|MMU_UNLOAD'
    rb'|MMU_SELECT|IFS_SWAP|IFS_LOAD|IFS_UNLOAD|IFS_SELECT|M600)\b)',
    re.MULTILINE | re.IGNORECASE)


def one_tool(f, tool, rest):
    """No change to another tool in what is left of f"""
    part = b''
    while True:
        data = f.read(CHUNK)
        text, nl, part = (part + data).rpartition(b'\n') if data \
            else (part, b'', b'')
        for m in SWAPS.finditer(text):
            if m.group(1) is None or int(m.group(1)) != tool:
                return False
        if not data:
            return True
        rest()


class FeedError(Exception):
    pass


class Feed:
    def __init__(self, rig, n):
        self.rig, self.n = rig, n
        self.slot = "Slot %d (T%d)" % (n + 1, n)

    def _step(self, mm, motor):
        """One move; True when the slot's wheel followed"""
        before = self.rig.wheels()[self.n]
        self.rig.move(mm, motor)
        return abs(self.rig.wheels()[self.n] - before) >= FOLLOW * mm

    def _old_end_past_wheel(self):
        """False when the wheel never stops: the new spool turns it"""
        still = 0
        for _ in range(int(PASSED / STEP)):
            still = 0 if self._step(STEP, 'both') else still + 1
            if still >= STILL:
                return True
        return False

    def _take(self):
        self.rig.say("%s: push the new filament in until the rollers pull"
                     " it" % (self.slot,))
        turned = 0
        for _ in range(TAKE_TRIES):
            turned = turned + 1 if self._step(STEP, 'gear') else 0
            # Twice: a push by hand turns the wheel too
            if turned >= 2:
                return
        raise FeedError(
            "%s: the rollers didn't take the new filament. Cut its end"
            " straight, push it in until it stops, then RESUME"
            % (self.slot,))

    def _close_gap(self):
        still = 0
        for _ in range(int((self.rig.tube(self.n) + 100.) / SMALL)):
            still = 0 if self._step(SMALL, 'gear') else still + 1
            if still >= STILL:
                return

    def run(self):
        if not self.rig.inlet(self.n):
            raise FeedError("%s is empty: push new filament in until it"
                            " stops, then RESUME" % (self.slot,))
        if not self.rig.head():
            self._take()
            _, homed = self.rig.feed_to_head(self.rig.tube(self.n) + 100.)
            if not homed:
                raise FeedError(
                    "%s: the new filament didn't reach the toolhead. Pull"
                    " it back out, cut its end straight, push it in, then"
                    " RESUME" % (self.slot,))
        elif self._old_end_past_wheel():
            self._take()
            self._close_gap()
        still = 0
        for _ in range(int(PROVE / STEP)):
            still += not self._step(STEP, 'both')
        if still >= STILL:
            raise FeedError(
                "%s: the new filament doesn't follow the extruder. Check"
                " that the spool turns freely, then RESUME" % (self.slot,))
        self.rig.say("%s: the new filament feeds, behind what is left of"
                     " the old" % (self.slot,))


class FeedRig(ifs_recover.Rig):
    def tube(self, n):
        # From the gear to the toolhead sensor, where that is known
        return max(super().tube(n) or 0., 600.)

    def say(self, msg):
        self.gcode.respond_info(msg)

    def move(self, mm, motor):
        both = motor == 'both'
        self.mmu.move_filament(
            "IFS_FEED", mm, wait=True, speed=PURGE_SPEED if both else None,
            motor='gear+extruder' if both else 'gear')


class IfsFeed:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.mmu = self.resume = None
        self.slot = None        # the slot that ran out, until one feeds
        self.tail = False       # printing on with what is left of it
        self.failed = False     # a feed on its own failed: RESUME tries again
        self.started = False    # _from_poll hasn't returned: a feed takes a
                                # minute or more, and a second RESUME would
                                # wait behind it and run after it
        self.joined = None      # a gap may still come: its slot, and the
                                # extruder's position when it must be through
        self.gcode.register_command('IFS_FEED', self.cmd_IFS_FEED,
                                    desc=self.cmd_IFS_FEED_help)
        self.printer.register_event_handler('klippy:connect', self._connect)
        # After Happy Hare's own RESUME is in place
        self.printer.register_event_handler('klippy:ready', self._ready)

    def _connect(self):
        self.mmu = mmu = self.printer.lookup_object('mmu', None)
        if mmu is None:
            return
        handle = mmu.handle_mmu_error

        def noted(reason, *args, **kwargs):
            # Loaded: Happy Hare hasn't unloaded for another spool
            if (mmu.is_handling_runout
                    and mmu.filament_pos == FILAMENT_POS_LOADED):
                self.slot = mmu.gate_selected
            return handle(reason, *args, **kwargs)
        mmu.handle_mmu_error = noted

    def _ready(self):
        if self.mmu is None or self.resume is not None:
            return
        self.resume = self.gcode.register_command('RESUME', None)
        if self.resume is not None:
            self.gcode.register_command('RESUME', self.cmd_RESUME)
        for n in range(ifs_recover.NUM_SLOTS):
            self._watch_inlet(n)
            self._watch_wheel(n)
        self._watch_head()
        self.reactor.register_timer(self._poll, self.reactor.NOW)

    # Happy Hare pauses from these two before its own runout command runs, so
    # that is where printing on has to be decided
    def _watch_inlet(self, n):
        sensor = self.mmu.sensor_manager.all_sensors_map.get(
            'mmu_entry_%d' % (n,))
        if sensor is None:
            return
        helper = sensor.runout_helper
        handler = helper._runout_event_handler

        def event(eventtime, event_type):
            if event_type == 'runout' and self._print_on(n):
                helper.min_event_systime = (self.reactor.monotonic()
                                            + helper.event_delay)
                return
            handler(eventtime, event_type)
        helper._runout_event_handler = event

    def _watch_wheel(self, n):
        encoder = self.mmu.mmu_unit(0).encoder_for(n)
        handler = encoder._runout_event_handler

        def event(reactor_eventtime, eventtime, generation):
            if self.tail and n == self.slot:
                encoder.min_event_systime = (self.reactor.monotonic()
                                             + encoder.event_delay)
                return
            handler(reactor_eventtime, eventtime, generation)
        encoder._runout_event_handler = event

    def _watch_head(self):
        """Kiln's sensor pauses a print at once: not for the gap between two
        ends"""
        sensor = self.printer.lookup_object('filament_switch_sensor toolhead',
                                            None)
        helper = getattr(sensor, 'runout_helper', None)
        handler = getattr(helper, '_runout_event_handler', None)
        if handler is None:
            return

        def event(eventtime):
            if self.joined is None:
                return handler(eventtime)
            start = self._extruded()
            while self._gap_may_pass(start):
                if self._head() is not False:
                    self.joined = None
                    helper.min_event_systime = (self.reactor.monotonic()
                                                + helper.event_delay)
                    return
                self.reactor.pause(self.reactor.monotonic() + .1)
            self.joined = None
            handler(self.reactor.monotonic())
        helper._runout_event_handler = event

    def _extruded(self):
        return self.printer.lookup_object('toolhead').get_position()[3]

    def _gap_may_pass(self, start):
        mmu = self.mmu
        n, until = self.joined
        at = self._extruded()
        return (n == mmu.gate_selected
                and mmu.filament_pos == FILAMENT_POS_LOADED
                and mmu.is_in_print() and not mmu.is_paused()
                and start < until and at - start < GAP)

    def _one_slot(self):
        """No other slot in the rest of the print file. Happy Hare's own
        list (slicer_tool_map) is empty on Kiln"""
        sd = self.printer.lookup_object('virtual_sdcard', None)
        if sd is None:
            return False
        st = sd.get_status(self.reactor.monotonic())
        if not st.get('file_path'):
            return False
        try:
            with open(st['file_path'], 'rb') as f:
                f.seek(st.get('file_position') or 0)
                # In pieces: Klipper goes on in between
                return one_tool(f, self.mmu.tool_selected, lambda:
                                self.reactor.pause(
                                    self.reactor.monotonic() + .01))
        except OSError:
            logging.exception("ifs_feed")
            return False

    def _head(self):
        """The toolhead sensor; None while it is switched off"""
        return self.mmu.sensor_manager.check_sensor(ifs_recover.Rig.HEAD)

    def _print_on(self, n):
        mmu = self.mmu
        if not (mmu.is_enabled and n == mmu.gate_selected
                and mmu.filament_pos == FILAMENT_POS_LOADED
                and self._head() is True):
            return False
        # The file takes some seconds: the wheel may stop meanwhile
        self.slot, self.tail, self.failed = n, True, False
        if not self._one_slot():
            self.slot, self.tail = None, False
            return False
        mmu.gate_maps.set_gate_status(n, ifs_recover.GATE_EMPTY)
        self.gcode.respond_info(
            "Slot %d (T%d) ran out. The print goes on with what is left in"
            " the tube. Push new filament into the slot until it stops: it"
            " is fed in when the toolhead runs dry" % (n + 1, n))
        return True

    def _poll(self, eventtime):
        if (self.tail and not self.started and self._waiting() is not None
                and self._head() is False):
            printing = not self.mmu.is_paused()
            if printing or (not self.failed and self.mmu.sensor_manager
                            .check_gate_sensor('mmu_entry', self.slot)
                            is True):
                self.started = True
                self.reactor.register_callback(
                    lambda et: self._from_poll(printing))
                return self.reactor.monotonic() + 5.
        return eventtime + POLL

    def _from_poll(self, printing):
        # Kiln's toolhead sensor pauses the print; this is for when it is off
        try:
            if printing:
                if not self.mmu.is_paused():
                    self.gcode.run_script("PAUSE")
            elif self.tail and self.mmu.is_paused():
                self.gcode.run_script("RESUME")
        except self.printer.command_error:
            self.failed = True      # Klipper has shown the message
        except Exception:
            self.failed = True
            logging.exception("ifs_feed")
        finally:
            self.started = False

    def get_status(self, eventtime):
        return {'waiting_slot': -1 if self.slot is None else self.slot,
                'printing_on': self.tail}

    def _waiting(self):
        """The slot to feed, or None: another slot, an unload or the end of
        the print settled it"""
        mmu = self.mmu
        if self.slot is not None and not (
                mmu.is_enabled and mmu.gate_selected == self.slot
                and mmu.filament_pos == FILAMENT_POS_LOADED
                and (mmu.is_in_print() or mmu.is_paused())):
            self.slot, self.tail = None, False
        return self.slot

    def _feed(self, gcmd, n):
        mmu = self.mmu
        old_end = self._head() is True      # still before the sensor
        try:
            # The nozzle at the print's temperature, over the box as paused
            self.gcode.run_script_from_command("MMU_UNLOCK")
            now = self.reactor.monotonic()
            heater = self.printer.lookup_object(
                'toolhead').get_extruder().get_status(now)
            if not heater.get('can_extrude', True):
                raise FeedError("The nozzle is cold: heat it to the print's"
                                " temperature, then RESUME")
            with mmu.wrap_suspend_filament_monitoring():
                mmu.selector().filament_drive()
                with mmu.wrap_sync_gear_to_extruder(retain_grip=True):
                    Feed(FeedRig(self.printer, self.gcode, mmu), n).run()
        except FeedError as e:
            raise gcmd.error(str(e))
        except self.printer.command_error:
            raise
        except Exception as e:
            logging.exception("ifs_feed")
            raise gcmd.error("IFS_FEED stopped: %s" % (e,))
        self.slot, self.tail = None, False
        if old_end:
            self.joined = n, self._extruded() + FeedRig(
                self.printer, self.gcode, mmu).tube(n) + 100.
        mmu.gate_maps.set_gate_status(n, ifs_recover.GATE_AVAILABLE)

    def cmd_RESUME(self, gcmd):
        n = self._waiting()
        # Paused by hand while the toolhead still has filament: print on
        if n is not None and self.mmu.is_paused() and not (
                self.tail and self._head() is True):
            self._feed(gcmd, n)
        self.resume(gcmd)

    cmd_IFS_FEED_help = (
        "After a runout: feed the new filament in behind the old, without"
        " resuming (RESUME does it too)")

    def cmd_IFS_FEED(self, gcmd):
        if self.mmu is None:
            raise gcmd.error("IFS_FEED: Happy Hare isn't loaded")
        n = self.mmu.gate_selected
        if (not self.mmu.is_paused() or n < 0
                or self.mmu.filament_pos != FILAMENT_POS_LOADED):
            raise gcmd.error("IFS_FEED: only while a print is paused with"
                             " its filament loaded")
        self._feed(gcmd, n)


def load_config(config):
    return IfsFeed(config)
