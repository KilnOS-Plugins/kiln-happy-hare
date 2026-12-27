# The IFS doesn't move before its selector is homed, and the homing is checked.
#
# 2026-12-23, printer 1: after a power-up the gear drove a slot that wasn't the
# selected one. Its strand went forward and the selected one stopped. Happy Hare
# homes the selector at the first selection of a session but takes the endstop's
# word for it, and lets the gear run whether or not that has happened.
#
# - The selector's homing is followed by a full turn of the cam: the endstop must
#   come again after TURN mm. A false trigger or lost steps show there.
# - Without that, the gear and the selector refuse to move.
# - IFS_HOME homes with filament loaded (Happy Hare's MMU_HOME refuses that; on
#   the IFS the cam only opens and closes rollers) and selects the same slot
#   again. A print start does it by itself when it is due, and so does Happy
#   Hare's search for the filament at a start.
# Which strand then really moves is extras/ifs_watch.py's to see.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import sys

NUM_SLOTS = 4
SLOT = 10.24        # mm of selector travel from slot to slot
TURN = 4 * SLOT     # the cam goes round: slot 4, home, slot 1
OFF = 2 * SLOT      # away from the endstop before looking for it again
TOLERANCE = 1.5     # mm; a slot is wrong from SLOT / 2
# s after Klipper is ready until Happy Hare starts up and homes (its own: 2.5).
# Moonraker and the screens ask for everything in those first seconds; on an
# AD5X one answer took 0.31 s in the middle of the homing: "Timer too close"
BOOT_DELAY = 15.
NOT_HOMED = ("The IFS isn't homed, so it doesn't move. IFS_HOME homes it"
             " (filament can stay loaded)")


class NotHomed(Exception):
    pass


def check_turn(travelled):
    """None, or what is wrong with a full turn that took this many mm"""
    if abs(travelled - TURN) <= TOLERANCE:
        return None
    return ("Homing selector failed: a full turn took %.1f mm, not %.1f"
            % (travelled, TURN))


class IfsGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.mmu = None
        self.homing = False
        self.error = NotHomed       # Happy Hare's MmuError once it is there
        self.printer.register_event_handler('klippy:connect', self._connect)

    def _connect(self):
        self.mmu = self.printer.lookup_object('mmu', None)
        if self.mmu is None:
            return
        hh = sys.modules[type(self.mmu).__module__]
        self.error = hh.MmuError
        hh.BOOT_DELAY = BOOT_DELAY      # read at klippy:ready
        self.guard(self.mmu.mmu_unit(0).selector,
                   {id(d): d for d in map(self.mmu.drive, range(NUM_SLOTS))}
                   .values(), hh.DRIVE_GEAR_SYNCED_TO_EXTRUDER)
        # At a start with the filament's position unknown Happy Hare looks for
        # it before it homes, by moving it with the gear. Homed first, then.
        # With no slot known either (a fresh install) the gear would only find
        # the strand of whichever slot the cam grips, and there is one in every
        # used slot: the toolhead's sensor says whether anything is loaded
        recover = self.mmu.recover_filament_pos

        def homed_recover(*args, **kwargs):
            mmu = self.mmu
            if mmu.gate_selected < 0 and mmu.sensor_manager.check_sensor(
                    hh.SENSOR_TOOLHEAD) is False:
                mmu.set_filament_pos_state(hh.FILAMENT_POS_UNLOADED,
                                           silent=True)
                return None
            if not self.homing:
                self.ensure()
            return recover(*args, **kwargs)
        self.mmu.recover_filament_pos = homed_recover
        self.gcode.register_command(
            'IFS_HOME', self.cmd_IFS_HOME,
            desc="Home the IFS selector and check it; filament can be loaded")

    def homed(self):
        s = self.selector
        return bool(s.is_homed and s._session_homed)

    def get_status(self, eventtime):
        return {'homed': self.mmu is not None and self.homed()}

    # The locks
    def guard(self, selector, drives, synced):
        self.selector = selector
        cam = selector.selector_stepper
        home = selector._home_selector

        def checked_home():
            self.homing = True
            try:
                home()
                self._check(selector, cam)
            finally:
                self.homing = False
        selector._home_selector = checked_home

        def lock(owner, name, needs=lambda *a, **k: True):
            move = getattr(owner, name)

            def locked(*args, **kwargs):
                if not self.homing and needs(*args, **kwargs) \
                        and not self.homed():
                    raise self.error(NOT_HOMED)
                return move(*args, **kwargs)
            setattr(owner, name, locked)
        for gear in {id(d.mmu_gear_stepper): d.mmu_gear_stepper
                     for d in drives}.values():
            lock(gear, 'do_move')
            lock(gear, 'do_homing_move')
        for drive in drives:
            lock(drive, 'sync_mode', lambda mode: mode == synced)
        lock(cam, 'do_move')

    def _check(self, selector, cam):
        """At home (0): once round, the endstop must come after TURN"""
        stepper = cam.stepper
        start = stepper.get_mcu_position()
        speed, accel = selector.p.selector_homing_speed, selector.p.selector_accel
        wrong = None
        try:
            cam.do_move(OFF, selector.p.selector_move_speed, accel)
            cam.do_homing_move(TURN + SLOT, speed, accel, probe_pos=False,
                               triggered=True, check_trigger=True)
            travelled = abs(stepper.get_mcu_position() - start) \
                * stepper.get_step_dist()
            wrong = check_turn(travelled)
            logging.info("ifs_guard: a full turn took %.2f mm", travelled)
        except Exception as e:
            wrong = "Homing selector failed: no endstop on a full turn (%s)" % (e,)
        if wrong is not None:
            selector.is_homed = selector._session_homed = False
            selector._invalidate_persisted_position()
            raise self.error(wrong)
        cam.do_set_position(0.)

    # Homing with filament loaded
    def home(self):
        mmu, gate = self.mmu, self.mmu.gate_selected
        with mmu.wrap_sync_gear_to_extruder():
            mmu.movequeue_wait()
            self.selector._home_selector()
            if gate >= 0:
                mmu.select_gate(gate)

    def ensure(self):
        if self.mmu is not None and self.mmu.is_enabled and not self.homed():
            self.home()

    def cmd_IFS_HOME(self, gcmd):
        if self.mmu.is_printing():
            raise gcmd.error("IFS_HOME: not while printing; PAUSE first")
        try:
            self.home()
        except self.error as e:
            raise gcmd.error("IFS_HOME: %s" % (e,))
        gcmd.respond_info("IFS_HOME: homed and checked, slot %s selected" % (
            self.mmu.gate_selected + 1 if self.mmu.gate_selected >= 0 else "none"))


def load_config(config):
    return IfsGuard(config)
