# IFS calibration for Happy Hare: each slot's gear against the extruder,
# then the bowden length, then a synced check. Runs in the background like a
# print; printer.ifs_calibrate is its status, for the console and the touch
# screen's calibration screen (helixscreen/ifs-calibrate).
#
# WHAT IS MEASURED, AND WHY IT HOLDS
#
# The goal is that a synced gear step moves as much filament as an extruder
# step, so the gear neither pushes extra filament into the tube nor drags it.
# The extruder is the reference: it sets what goes through the nozzle, and
# matching the gear to it is what sync needs, whether or not the extruder's
# own rotation_distance is exact.
#
# Each slot has a magnet wheel the strand turns (the stall sensor, ifs:PC1,
# PC3, PB13, PB15; a Happy Hare analog encoder). Its Hall reading goes through
# one cycle per wheel turn, about 10.5 mm of filament. Counting pulses and
# interpolating between them (what the encoder does) is good to a fraction of
# a pulse at each end of a move: about 1 % over 100 mm, as large as the error
# being corrected. So this doesn't count distance. It times the wheel: with
# the strand moving at a constant speed v, the wheel turns at f = v / c,
# c being the filament length per turn. Two runs at the same commanded speed
# give
#     f_gear / f_extruder = v_gear / v_extruder
# with c cancelled. The period comes from the times the reading crosses the
# middle of its swing going up, once per turn, interpolated between samples
# and fitted over all the turns of the move (least squares), so it doesn't
# depend on the waveform's shape, the thresholds, the start or end phase, the
# report latency, or on the wheel being slightly eccentric (same point of
# each turn).
#
# Assumptions, and how each is held or checked:
# - The wheel turns with the strand without slipping, the same way in both
#   runs. Every timed run goes forward at 3 mm/s, so the wheel turns the same
#   way with the same drag: back and forward differ (printer 1, slot 3: the
#   gear pulling back read 1.15 % slower than pushing, 3 runs of 200 mm at
#   +/-0.08 % against one of 100 mm), so only forward runs compare. The
#   extruder can only be timed forward anyway (it pushes through the nozzle;
#   pulling, the strand leaves its gears after ~72 mm). For room, the gear
#   first pulls the loose strand back LENGTH + PRE_MOVE fast (untimed), then
#   is timed pushing it forward to where it was. The turns' periods must
#   agree (MAX_CV), and with VALIDATE=1 the gear also runs at 1.5 and
#   6 mm/s, which must give the same mm per turn.
# - The strand moves at the motor's speed where the wheel is. The run only
#   counts turns in the middle of the move: a pre-move first takes up slack
#   and lets the cam settle, the first and last crossing are dropped
#   (acceleration). In steady state no filament accumulates between the motor
#   and the wheel. Stretch from the tube's drag is about 0.1 % or less for PETG
#   (E ~2 GPa, a few N on 2.4 mm2), below what is resolved.
# - The extruder alone moves the strand when it pulls: Happy Hare releases
#   the cam for an extruder-only move (the gear doesn't touch the strand).
#   If it didn't, the extruder would fight the held gear and the ratio would
#   be far off: refused (MIN_RATIO..MAX_RATIO). Pulling at 3 mm/s (about
#   7 mm3/s through the nozzle) keeps the extruder well below slipping.
# - The gear alone moves the loose strand after the unload (cut, parked at
#   the gate): nothing downstream holds it.
# - The wheel sees the strand in both runs: a run whose reading doesn't swing
#   (MIN_SWING) or has too few turns is refused, never saved.
# - Precise enough: each run's period carries a standard error from its fit
#   (the turn-to-turn jitter of the crossing times), with a floor (SE_FLOOR)
#   for what the fit can't see. The gear's runs are averaged by those errors
#   and must agree within AGREE_K times their combined error; the ratio's
#   error (gear and extruder combined, the extruder's with EXT_FLOOR for its
#   load-to-load variation) must stay under MAX_SE. Else nothing is saved. Longer runs (LENGTH, 200 mm) time
#   more turns: the error falls about with the length to the power 1.5.
#
# The ratio goes to MMU_CALIBRATE_GEAR (new = current * measured / length).
# The wheel's mm per turn (v / f_extruder) is reported too: half of it is
# the encoder_resolution the wheel really has.
#
# IFS_CALIBRATE [SLOTS=0,1,..] [LENGTH=200] [GEARS=1] [BOWDEN=0] [CHECK=1] [VALIDATE=0]
#   GEARS=0: only the tube length and the check (gears calibrated before)
# IFS_CALIBRATE ACTION=abort      stop after the command in progress
# IFS_CALIBRATE ACTION=later      no reminder until the next restart
# IFS_CALIBRATE ACTION=status     the last results in the console
#
# Until a calibration completes (variables.cfg ifs_hh_calibrated), each
# Klipper start reminds the user: a console line, a Fluidd/Mainsail warning
# and a prompt on the screen with a button that starts it.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import ast
import json
import logging
import math
import shlex
import time

ENCODER = 'mmu_encoder ifs_encoder_%d'
CAL_VAR = 'ifs_hh_calibrated'
SLOTS_VAR = 'ifs_hh_slots'   # per slot: the last saved gear measurement
# Happy Hare's CALIBRATED_ESSENTIAL (gear 0, encoder, selector, tubes): what
# MMU_LOAD checks before it moves anything
HH_ESSENTIAL = 0b01111
HH_REASON_MAX = 400       # characters of Happy Hare's errors in a failure
GEAR_REPEATS = 3           # gear runs, each after a fast pull back
CHECK_LEN = 100.           # mm, the synced check's run
AGREE_K = 3.               # runs must agree within K x their combined error
SE_FLOOR = 0.0005          # relative error floor per run (effects not in the fit)
# A slot's result varies from one load to the next by more than a run's fit
# shows: the extruder and the gear both read differently on fresh filament
# (printer 1: the extruder 0.3-0.5 % between loads; slots 1 and 4 calibrated
# again read -0.23 % then +0.66 %, and -0.76 %, at +/-0.3 % each), likely
# along the filament (diameter, at both drives). The gear's repeated runs
# re-push the same strand and can't show it: the result's error has this
# floor
EXT_FLOOR = 0.005
MAX_SE = 0.008             # the result's relative error must stay below
MIN_RATIO, MAX_RATIO = 0.90, 1.10
MAX_CV = 0.05              # cycle-to-cycle variation of the wheel's period
MIN_SWING = 0.05           # of full scale; the wheel swings ~0.3
MIN_TURNS = 5              # fitted, after the first and last are dropped
SPEED = 3.                 # mm/s, every timed run
DEFAULT_LENGTH = 200.      # mm, the extruder run and each gear run back
PRE_MOVE = 10.             # mm, before each timed run (slack, cam)
VALIDATE_SPEEDS = (1.5, 6.)
PROMPT_DELAY = 8.          # after ready: let the screen subscribe again
# Kiln's purge temperatures by type (docs/setup-wizard.md, zoffset)
MATERIAL_TEMPS = {'PLA': 220, 'PLA-CF': 220, 'SILK': 220, 'PETG': 240,
                  'PETG-CF': 240, 'ABS': 250, 'ASA': 250, 'TPU': 230}
FILAMENT_UNLOADED, FILAMENT_LOADED = 0, 10


class Abort(Exception):
    pass


class MeasureError(Exception):
    pass


def _edge_crossing(edge, mid):
    """Time a rising edge's samples [(t, v)] cross mid, by a line fit."""
    if len(edge) < 3:
        return None
    n = len(edge)
    tm = sum(t for t, _ in edge) / n
    vm = sum(v for _, v in edge) / n
    stt = sum((t - tm) ** 2 for t, _ in edge)
    stv = sum((t - tm) * (v - vm) for t, v in edge)
    if stt <= 0. or stv <= 0.:
        return None
    slope = stv / stt
    return tm + (mid - vm) / slope


def wheel_period(samples, noise=0.002):
    """The wheel's period (s per turn) from raw samples [(time, value)].
    Returns a dict: period, turns, cv, swing; raises MeasureError."""
    if len(samples) < 20:
        raise MeasureError("too few samples (%d)" % (len(samples),))
    values = [v for _, v in samples]
    lo, hi = min(values), max(values)
    swing = hi - lo
    if swing < MIN_SWING:
        raise MeasureError("the wheel didn't turn (reading swing %.3f)"
                           % (swing,))
    mid = (hi + lo) / 2.
    band = max(4. * noise, 0.1 * swing)
    # Each rising edge through the middle: the samples on it within the
    # middle half of the swing, fitted with a line (about 30 at 3 mm/s, so
    # noise averages out); the crossing is where the line meets the middle.
    # The edge has the same shape every turn, so any bias of the fit is the
    # same each turn and cancels in the period.
    near = swing / 4.
    crossings = []
    armed = False
    edge = []
    for t, v in samples:
        if v < mid - band:
            armed = True
            edge = []
        if not armed:
            continue
        if abs(v - mid) <= near:
            edge.append((t, v))
        elif v > mid + near:
            crossing = _edge_crossing(edge, mid)
            if crossing is not None:
                crossings.append(crossing)
            armed = False
            edge = []
    # The first and last turn may be in the acceleration
    crossings = crossings[1:-1]
    if len(crossings) < MIN_TURNS + 1:
        raise MeasureError("only %d full turns timed" % (
            max(len(crossings) - 1, 0),))
    # Least squares: crossing time against turn number
    n = len(crossings)
    xm = (n - 1) / 2.
    tm = sum(crossings) / n
    sxx = sum((i - xm) ** 2 for i in range(n))
    period = sum((i - xm) * (c - tm) for i, c in enumerate(crossings)) / sxx
    diffs = [b - a for a, b in zip(crossings, crossings[1:])]
    mean = sum(diffs) / len(diffs)
    cv = math.sqrt(sum((d - mean) ** 2 for d in diffs) / len(diffs)) / mean
    # The period's standard error from the fit's residuals: each crossing
    # time carries its own jitter (the wheel's turn-to-turn variation and the
    # reading's noise), independent from turn to turn
    resid = [c - (tm + period * (i - xm)) for i, c in enumerate(crossings)]
    s2 = sum(r * r for r in resid) / (n - 2) if n > 2 else 0.
    rel_se = math.sqrt(s2 / sxx) / period if period > 0 else float('inf')
    return {'period': period, 'turns': n - 1, 'cv': cv, 'swing': swing,
            'rel_se': rel_se}


def _err(r):
    """A run's relative error, with the floor for what the fit can't see."""
    return math.hypot(r['rel_se'], SE_FLOOR)


def combine(ext, gear):
    """The gear/extruder speed ratio from the extruder's run and the gear's
    runs (each a wheel_period() result with frequency). Returns (ratio,
    relative error); raises MeasureError when the gear's runs don't agree
    within AGREE_K times their combined error."""
    w = [1. / _err(r) ** 2 for r in gear]
    f_gear = sum(wi * r['frequency'] for wi, r in zip(w, gear)) / sum(w)
    se_gear = 1. / math.sqrt(sum(w))
    for k, r in enumerate(gear):
        dev = abs(r['frequency'] / f_gear - 1.)
        allowed = AGREE_K * math.hypot(_err(r), se_gear)
        if dev > allowed:
            raise MeasureError(
                "the gear's run %d is %.2f %% off the others (allowed %.2f %%)"
                % (k + 1, dev * 100., allowed * 100.))
    return f_gear / ext['frequency'], math.hypot(se_gear, _err(ext),
                                                  EXT_FLOOR)


class IfsCalibrate:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.default_length = config.getfloat('length', DEFAULT_LENGTH,
                                              minval=60., maxval=300.)
        self.length = self.default_length
        # Before a tube is measured: Happy Hare has no default and treats a
        # slot without one as uncalibrated. The IFS's tubes are about 600 mm,
        # and a short value is the safe side (a load homes to the toolhead
        # sensor after it)
        self.default_tube = config.getfloat('default_tube_length', 600.,
                                            minval=0.)
        self.unit = config.get('unit', 'ifs')
        self.seeded = []
        self.printer.register_event_handler('klippy:connect',
                                            self._seed_tubes)
        # Before a selector is calibrated: the IFS's cam homes to an endstop
        # and its slots sit at the CAD positions of the unit's config
        self.cad = None
        unit_params = 'mmu_unit_parameters %s' % (self.unit,)
        if config.has_section(unit_params):
            sec = config.getsection(unit_params)
            self.cad = (sec.getfloat('cad_gate0_pos', None),
                        sec.getfloat('cad_gate_width', None))
        self.printer.register_event_handler('klippy:connect',
                                            self._seed_selector)
        # Happy Hare refuses to start ("mmu_vars.cfg not found") without its
        # revision variable, which only its installer writes: a Kiln OS
        # variables file has none until Happy Hare has run once
        self._seed_revision(self.printer.load_object(config,
                                                     'save_variables'))
        self.remind = config.getboolean('remind', True)
        self.state = 'idle'
        self.phase = 'idle'
        self.slot = -1
        self.message = ''
        self.progress = 0.
        self.results = {}
        self.check = None
        self.slots = []
        self.abort = False
        self.in_command = False
        self.snoozed = False
        self.work = None
        self.do_bowden = self.do_check = self.do_gears = 1
        self.validate = 0
        # Happy Hare reports a refusal ('!! ...') and returns without moving
        # or pausing: keep what it says during each command, for the failure
        self.capture = False
        self.hh_errors = []
        self.gcode.register_output_handler(self._output)
        self.gcode.register_command('IFS_CALIBRATE', self.cmd_IFS_CALIBRATE,
                                    desc=self.cmd_IFS_CALIBRATE_help)
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.gcode.register_command('IFS_WHEEL_TIME', self.cmd_IFS_WHEEL_TIME,
                                    desc="Time a slot's wheel over one move "
                                    "(diagnostics)")

    # Calibrated?
    def _variables(self):
        sv = self.printer.lookup_object('save_variables', None)
        return sv.allVariables if sv is not None else {}

    def calibrated_on(self):
        v = self._variables().get(CAL_VAR)
        return str(v) if v else ''

    # Reminder
    def _ready(self):
        if not self.remind or self.calibrated_on():
            return
        msg = ("Happy Hare isn't calibrated for this IFS yet: run "
               "IFS_CALIBRATE (each slot with filament is loaded and purged, "
               "about %d mm, with the nozzle hot)" % (self.length + PRE_MOVE,))
        pconfig = self.printer.lookup_object('configfile', None)
        if pconfig is not None and hasattr(pconfig, 'runtime_warning'):
            pconfig.runtime_warning(msg)
        else:
            logging.warning("ifs_calibrate: %s", msg)
        self.reactor.register_callback(self._prompt,
                                       self.reactor.monotonic() + PROMPT_DELAY)

    def _prompt(self, eventtime):
        if self.snoozed or self.calibrated_on() or self.state == 'running':
            return
        if self._printing():
            return
        for line in (
                "action:prompt_begin Calibrate the IFS",
                "action:prompt_text Happy Hare needs each IFS slot "
                "calibrated before it prints, so the IFS feeds exactly what "
                "the extruder uses, and the tube length measured.",
                "action:prompt_text Put filament in the slots you use and "
                "set each slot's material. The nozzle heats to that "
                "material's temperature, and each slot purges about %d mm into the "
                "box. It takes a few minutes per slot." % (
                    self.length + PRE_MOVE,),
                "action:prompt_footer_button Later|IFS_CALIBRATE "
                "ACTION=later|secondary",
                "action:prompt_footer_button Calibrate|IFS_CALIBRATE|primary",
                "action:prompt_show"):
            self.gcode.respond_raw("// " + line)

    # Helpers
    def _output(self, msg):
        if self.capture and msg.startswith('!!'):
            self.hh_errors.append(msg[2:].strip())

    def _hh_reason(self):
        text = ' / '.join(' '.join(e.split()) for e in self.hh_errors)
        if len(text) > HH_REASON_MAX:
            text = text[:HH_REASON_MAX - 3] + '...'
        return text

    def _hh_blocked(self, slots):
        """True if Happy Hare would refuse to load these slots (it lists
        the missing steps itself)"""
        mmu = self.printer.lookup_object('mmu', None)
        try:
            cal = mmu.mmu_unit(slots[0]).calibrator
            return bool(cal.check_if_not_calibrated(
                HH_ESSENTIAL, silent=False, check_gates=list(slots)))
        except Exception:
            # Another Happy Hare: MMU_LOAD's own refusal is reported anyway
            logging.exception("ifs_calibrate: Happy Hare calibration check")
            return False

    def _printing(self):
        ps = self.printer.lookup_object('print_stats', None)
        if ps is None:
            return False
        return ps.get_status(self.reactor.monotonic())['state'] in (
            'printing', 'paused')

    def _mmu_status(self):
        mmu = self.printer.lookup_object('mmu', None)
        if mmu is None:
            raise Exception("Happy Hare isn't loaded")
        return mmu.get_status(self.reactor.monotonic())

    def _encoder(self, slot):
        enc = self.printer.lookup_object(ENCODER % (slot,), None)
        counter = getattr(enc, 'counter', None)
        if counter is None or not hasattr(counter, 'add_sample_listener'):
            raise Exception("slot %d's wheel can't be timed (%s needs Happy "
                            "Hare v4.2.0-kiln.4 or later)"
                            % (slot + 1, ENCODER % (slot,)))
        return enc, counter

    def _run(self, script):
        if self.abort:
            raise Abort()
        logging.info("ifs_calibrate: %s", script)
        self.hh_errors = []
        self.capture = True
        try:
            if self.in_command:
                # Inside a G-code command (IFS_WHEEL_TIME): it holds the
                # G-code lock, which run_script would wait for forever
                self.gcode.run_script_from_command(script)
            else:
                self.gcode.run_script(script)
        finally:
            self.capture = False
        # Happy Hare reports most failures in its log and pauses rather
        # than raising: stop at once then
        st = self._mmu_status()
        if st.get('print_state') == 'pause_locked' or st.get('is_paused'):
            raise Exception("Happy Hare stopped at %s: %s" % (
                script.split()[0], st.get('reason_for_pause') or
                "see the console"))

    def _expect(self, what, field, value):
        got = self._mmu_status().get(field)
        if got != value:
            why = self._hh_reason()
            if why:
                raise Exception("%s didn't complete. Happy Hare: %s"
                                % (what, why))
            raise Exception("%s didn't complete (%s is %s)" % (what, field,
                                                               got))

    def _set(self, phase=None, message=None, progress=None, slot=None):
        if phase is not None:
            self.phase = phase
        if message is not None:
            self.message = message
            self.gcode.respond_info("IFS calibration: " + message)
        if progress is not None:
            self.progress = max(0., min(1., progress))
        if slot is not None:
            self.slot = slot

    def _timed(self, slot, motor, speed=SPEED, length=None):
        """Time slot's wheel while motor moves the strand length mm (default
        self.length; negative: back, towards the IFS) at speed, after a
        PRE_MOVE the same way. The wheel's turns per second."""
        if length is None:
            length = self.length
        sign = 1. if length > 0 else -1.
        enc, counter = self._encoder(slot)
        self._run("MMU_TEST_MOVE MOTOR=%s MOVE=%.1f SPEED=%.2f"
                  % (motor, sign * PRE_MOVE, speed))
        samples = []
        listener = samples.extend
        counter.add_sample_listener(listener)
        try:
            self._run("MMU_TEST_MOVE MOTOR=%s MOVE=%.1f SPEED=%.2f"
                      % (motor, length, speed))
            enc.wait_for_counts()
        finally:
            counter.remove_sample_listener(listener)
        try:
            r = wheel_period(samples, getattr(counter, 'noise', 0.002))
        except MeasureError as e:
            raise MeasureError("slot %d, %s at %.1f mm/s: %s" % (
                slot + 1, motor, speed, e))
        if r['cv'] > MAX_CV:
            raise MeasureError(
                "slot %d, %s: the wheel's turns vary %.1f %% (slipping or "
                "catching?)" % (slot + 1, motor, r['cv'] * 100.))
        r['frequency'] = 1. / r['period']
        r['speed'] = speed
        r['length'] = length
        logging.info("ifs_calibrate: slot %d %s %.2f mm/s: %s", slot + 1,
                     motor, speed, r)
        return r

    # Steps
    def _slot_temp(self, slot):
        """(material, nozzle temperature) for a slot, or an error text. The
        temperature comes from the material the owner set for the slot, never
        from Happy Hare's default (200 C, which can't be told apart from a
        chosen 200 and is too cold for PETG): the calibration and Happy Hare's
        own heating for an unload use it."""
        st = self._mmu_status()
        materials = st.get('gate_material') or []
        temps = st.get('gate_temperature') or []
        material = (materials[slot] if slot < len(materials) else '') or ''
        if not material.strip():
            return None, ("slot %d has no material set: set it on the screen "
                          "(or MMU_GATE_MAP GATE=%d MATERIAL=PETG) so the "
                          "nozzle heats to the right temperature" % (
                              slot + 1, slot))
        temp = MATERIAL_TEMPS.get(material.strip().upper())
        if temp is None:
            # Another material: the slot's own temperature, as the owner set it
            temp = temps[slot] if slot < len(temps) and temps[slot] else 0
            if temp < 170:
                return None, ("slot %d (%s) has no nozzle temperature set: "
                              "MMU_GATE_MAP GATE=%d TEMP=..." % (
                                  slot + 1, material, slot))
        return (material, int(temp)), None

    def _heat(self, slot):
        (material, temp), err = self._slot_temp(slot)
        if err:
            raise Exception(err)
        self._set(phase='heating', message="slot %d: heating the nozzle to "
                  "%d C (%s)" % (slot + 1, temp, material))
        self._run("M109 S%d" % (temp,))
        return temp

    def _unload_if_loaded(self):
        if self._mmu_status().get('filament_pos', 0) != FILAMENT_UNLOADED:
            self._set(phase='unloading', message="unloading the toolhead")
            self._run("MMU_UNLOAD")
            self._expect("Unloading", 'filament_pos', FILAMENT_UNLOADED)

    def _load(self, slot):
        self._run("MMU_SELECT GATE=%d" % (slot,))
        self._expect("Selecting slot %d" % (slot + 1,), 'gate', slot)
        self._run("MMU_LOAD")
        self._expect("Loading slot %d" % (slot + 1,), 'filament_pos',
                     FILAMENT_LOADED)
        # Into the purge box the plugin's way (never X inside the box,
        # Kiln's box limits when it has them)
        self._run("_MMU_TO_BOX")

    def _gear_slot(self, slot, i, n):
        base, span = float(i) / n, 1. / n
        def prog(f):
            return 0.7 * (base + span * f)
        res = {}
        self.results[str(slot)] = res
        self._set(slot=slot, progress=prog(0.))
        self._unload_if_loaded()
        self._heat(slot)
        self._set(phase='loading', progress=prog(0.1),
                  message="slot %d: loading" % (slot + 1,))
        self._load(slot)
        self._set(phase='pulling', progress=prog(0.3),
                  message="slot %d: the extruder alone pushes %d mm through "
                  "the nozzle" % (slot + 1, self.length))
        try:
            ext = self._timed(slot, 'extruder')
        finally:
            self._run("_PURGE_WIPE")
        # The wheel's true mm per turn, from the reference
        res['mm_per_turn'] = round(SPEED * ext['period'], 3)
        res['extruder_cv'] = round(ext['cv'], 4)
        res['extruder_error'] = round(math.hypot(_err(ext), EXT_FLOOR), 5)
        self._set(phase='cutting', progress=prog(0.5),
                  message="slot %d: cutting and unloading" % (slot + 1,))
        self._run("MMU_UNLOAD")
        self._expect("Unloading slot %d" % (slot + 1,), 'filament_pos',
                     FILAMENT_UNLOADED)
        self._set(phase='gear', progress=prog(0.6),
                  message="slot %d: the gear alone pushes the loose filament "
                  "%d mm, %d times" % (slot + 1, self.length, GEAR_REPEATS))
        back = "MMU_TEST_MOVE MOTOR=gear MOVE=%.1f SPEED=%.1f" % (
            -(self.length + PRE_MOVE), 4 * SPEED)
        gear = []
        for k in range(GEAR_REPEATS):
            # Room first: back fast, untimed; the timed run returns it
            self._run(back)
            gear.append(self._timed(slot, 'gear'))
            self._set(progress=prog(0.6 + 0.3 * (k + 1) / GEAR_REPEATS))
        res['ratios'] = [round(r['frequency'] / ext['frequency'], 5)
                         for r in gear]
        if self.validate:
            # mm per turn must not depend on speed (no slip, no sampling
            # artefact): the gear at other speeds, against its 3 mm/s runs
            f3 = sum(r['frequency'] for r in gear) / len(gear)
            per = {}
            for v in VALIDATE_SPEEDS:
                self._run(back)
                g = self._timed(slot, 'gear', v)
                per[str(v)] = round(v / g['frequency'] / (SPEED / f3)
                                    * res['mm_per_turn'], 4)
            per[str(SPEED)] = res['mm_per_turn']
            res['validate_mm_per_turn'] = per
        try:
            ratio, err = combine(ext, gear)
        except MeasureError as e:
            res['error'] = str(e)
            raise MeasureError("slot %d: %s" % (slot + 1, res['error']))
        res['ratio'] = round(ratio, 5)
        res['uncertainty'] = round(err, 5)
        if err > MAX_SE:
            res['error'] = ("the measurement is only good to %.2f %% (needs "
                            "%.2f %%)" % (err * 100., MAX_SE * 100.))
            raise MeasureError("slot %d: %s" % (slot + 1, res['error']))
        if not MIN_RATIO <= ratio <= MAX_RATIO:
            res['error'] = "gear/extruder %.3f is outside %.2f-%.2f" % (
                ratio, MIN_RATIO, MAX_RATIO)
            raise MeasureError("slot %d: %s" % (slot + 1, res['error']))
        rd_before = self._gear_rd(slot)
        self._run("MMU_CALIBRATE_GEAR LENGTH=100.0 MEASURED=%.3f"
                  % (100. * ratio,))
        res['rd_before'] = rd_before
        res['rd'] = self._gear_rd(slot)
        self._save_slot(slot, ratio, err, res['rd'])
        self._set(progress=prog(1.), message="slot %d: the gear moved %.2f%% "
                  "(+/- %.2f%%) %s than set; rotation_distance %s -> %s" % (
                      slot + 1, abs(ratio - 1.) * 100., err * 100.,
                      "more" if ratio > 1. else "less", rd_before, res['rd']))

    def _save_slot(self, slot, ratio, err, rd):
        """Keep the slot's measurement in variables.cfg (SLOTS_VAR), so the
        screen shows each slot's last calibration without measuring."""
        slots = self._variables().get(SLOTS_VAR)
        slots = dict(slots) if isinstance(slots, dict) else {}
        slots[str(slot)] = {'ratio': round(ratio, 5), 'error': round(err, 5),
                            'rd': rd, 'length': self.length,
                            'date': time.strftime("%Y-%m-%d %H:%M")}
        value = "'%s'" % (json.dumps(slots, separators=(',', ':'),
                                     sort_keys=True),)
        # Klipper splits the parameters with shlex (quotes removed) and
        # literal_evals the value, and a SyntaxError there is an internal
        # error that shuts Klipper down: check it the same way first
        try:
            parsed = ast.literal_eval(shlex.split(value)[0])
        except (ValueError, SyntaxError) as e:
            logging.warning("ifs_calibrate: slot record not saved: %s", e)
            return
        if parsed != slots:
            logging.warning("ifs_calibrate: slot record not saved: %r", parsed)
            return
        self._run("SAVE_VARIABLE VARIABLE=%s VALUE=%s" % (SLOTS_VAR, value))

    def _seed_tubes(self):
        """Give an IFS without a measured tube length the default, staged in
        Happy Hare's variables at connect (it reads them at ready). Never
        overwrites a length that is there."""
        if self.default_tube <= 0.:
            return
        machine = self.printer.lookup_object('mmu_machine', None)
        variables = getattr(machine, 'var_manager', None)
        if variables is None:
            return
        name = 'mmu_bowden_lengths'
        lengths = variables.get(name, None, namespace=self.unit)
        if isinstance(lengths, (list, tuple)) and any(
                isinstance(x, (int, float)) and x > 0 for x in lengths):
            return
        n = len(lengths) if isinstance(lengths, (list, tuple)) and lengths \
            else 4
        variables.set(name, [self.default_tube] * n, namespace=self.unit,
                      write=True)
        if variables.get('mmu_bowden_home', None, namespace=self.unit) is None:
            variables.set('mmu_bowden_home', 'none', namespace=self.unit,
                          write=True)
        self.seeded.append(variables.namespace(name, self.unit))
        logging.info("ifs_calibrate: no tube length saved: %s = %s",
                     self.seeded[-1], [self.default_tube] * n)

    def _seed_revision(self, sv):
        variables = getattr(sv, 'allVariables', None)
        if variables is not None and 'mmu__revision' not in variables:
            variables['mmu__revision'] = 0
            self.seeded.append('mmu__revision')
            logging.info("ifs_calibrate: no Happy Hare variables yet: "
                         "mmu__revision = 0")

    def _seed_selector(self):
        """Give each slot without a calibrated selector position its CAD
        position, staged at connect like the tube length. Never overwrites a
        saved position."""
        if not self.cad or None in self.cad:
            return
        machine = self.printer.lookup_object('mmu_machine', None)
        variables = getattr(machine, 'var_manager', None)
        if variables is None:
            return
        name = 'mmu_selector_offsets'
        offsets = variables.get(name, None, namespace=self.unit)
        n = len(offsets) if isinstance(offsets, (list, tuple)) and offsets \
            else 4
        old = list(offsets) if isinstance(offsets, (list, tuple)) \
            else [-1] * n
        gate0, width = self.cad
        new = [x if isinstance(x, (int, float)) and x >= 0
               else round(gate0 + i * width, 3) for i, x in enumerate(old)]
        if new == old:
            return
        variables.set(name, new, namespace=self.unit, write=True)
        self.seeded.append(variables.namespace(name, self.unit))
        logging.info("ifs_calibrate: selector positions from CAD: %s = %s",
                     self.seeded[-1], new)

    def _gear_rd(self, slot):
        rds = self._variables().get('mmu_ifs_gear_rotation_distances')
        if isinstance(rds, (list, tuple)) and slot < len(rds):
            return rds[slot]
        return None

    def _bowden(self, slot, k=0, n=1):
        # After the gears: Happy Hare measures the tube with the gear, so it
        # is only right once the gear's rotation_distance is
        self._set(phase='bowden', slot=slot, progress=0.7 + 0.15 * k / n,
                  message="measuring slot %d's tube" % (slot + 1,))
        self._unload_if_loaded()
        self._run("MMU_SELECT GATE=%d" % (slot,))
        before = self._variables().get('mmu_ifs_bowden_lengths')
        # Happy Hare measures with the wheel: a fast move of BOWDEN_LENGTH,
        # then on until the strand stops at the extruder's gears. It needs
        # that estimate, a little short: the slot's saved length, less 10 %
        saved = before[slot] if isinstance(before, (list, tuple)) and \
            slot < len(before) else None
        if not isinstance(saved, (int, float)) or saved < 100.:
            raise Exception("no tube length saved for slot %d to start the "
                            "measurement from (%s)" % (slot + 1, before))
        self._run("MMU_CALIBRATE_BOWDEN REPEATS=2 BOWDEN_LENGTH=%.0f"
                  % (0.9 * saved,))
        self._expect("The tube measurement", 'filament_pos',
                     FILAMENT_UNLOADED)
        after = self._variables().get('mmu_ifs_bowden_lengths')
        self.results['bowden'] = after
        if isinstance(after, (list, tuple)) and slot < len(after):
            self.results.setdefault(str(slot), {})['tube'] = after[slot]
        if after == before:
            raise Exception("the tube length wasn't saved (still %s): see "
                            "the console" % (after,))

    def _check(self, slot):
        """Loaded and synced at the new rotation_distance: the wheel must turn
        as fast as when the extruder alone pulled."""
        res = self.results.get(str(slot), {})
        self._heat(slot)
        self._set(phase='loading', slot=slot, progress=0.85,
                  message="check: loading slot %d" % (slot + 1,))
        self._load(slot)
        if not res.get('mm_per_turn'):
            # No gear run this time (GEARS=0): the extruder alone first
            self._set(phase='pulling', progress=0.88,
                      message="check: the extruder alone")
            try:
                ext = self._timed(slot, 'extruder', SPEED, CHECK_LEN)
            finally:
                self._run("_PURGE_WIPE")
            res = self.results.setdefault(str(slot), {})
            res['mm_per_turn'] = round(SPEED * ext['period'], 3)
        self._set(phase='checking', progress=0.9,
                  message="check: gear and extruder together")
        try:
            s = self._timed(slot, 'synced', SPEED, CHECK_LEN)
        finally:
            self._run("_PURGE_WIPE")
        # Same speed: the period against the extruder's alone
        self.check = round((res['mm_per_turn'] / (SPEED * s['period']) - 1.)
                           * 100., 2)
        self._set(message="check: the gear feeds %+.2f%% against the "
                  "extruder" % (self.check,))

    def _final_unload(self):
        """Unload what the check left in the toolhead, once, and make sure it
        left: a strand jammed in the extruder (printer 1: the motor stalls
        without an error) must not be reported as done, nor pulled at again."""
        st = self._mmu_status()
        if st.get('filament_pos', 0) == FILAMENT_UNLOADED and \
                not (st.get('sensors') or {}).get('toolhead'):
            return
        slot = st.get('gate', -1)
        self._set(phase='unloading', progress=0.95, message="unloading")
        self._run("MMU_UNLOAD")
        st = self._mmu_status()
        if st.get('filament_pos', 0) != FILAMENT_UNLOADED or \
                (st.get('sensors') or {}).get('toolhead'):
            raise Exception(
                "calibrated, but slot %d is still in the toolhead (the unload "
                "didn't finish; filament_pos %s): clear it before printing. "
                "It wasn't pulled at again" % (slot + 1, st.get('filament_pos')))

    def _work(self, eventtime):
        try:
            self._run("_MMU_AUTO_HOME")
            done = []
            if self.do_gears:
                for i, slot in enumerate(self.slots):
                    self._gear_slot(slot, i, len(self.slots))
                    done.append(slot)
            else:
                done = list(self.slots)
            if self.do_bowden:
                # Each slot has its own tube: measure every calibrated slot's
                for k, slot in enumerate(done):
                    self._bowden(slot, k, len(done))
            if self.do_check and done:
                self._check(done[0])
            # The measurements are saved and valid whatever the last unload
            # does
            self._run("SAVE_VARIABLE VARIABLE=%s VALUE='\"%s\"'"
                      % (CAL_VAR, time.strftime("%Y-%m-%d")))
            self._final_unload()
            self._run("M104 S0")
            self.state = 'done'
            self._set(phase='done', progress=1., slot=-1,
                      message="done: %s" % (", ".join(
                          "slot %d %s" % (s + 1, self.results.get(str(s), {})
                                          .get('rd', self._gear_rd(s)))
                          for s in done),))
        except Abort:
            self.state = 'aborted'
            self._set(phase='aborted', message="aborted")
            self._safe_off()
        except Exception as e:
            logging.exception("ifs_calibrate")
            self.state = 'failed'
            self._set(phase='failed', message="failed: %s" % (e,))
            self._safe_off()
        self.work = None
        return self.reactor.NEVER

    def _safe_off(self):
        self.abort = False
        try:
            self.gcode.run_script("M104 S0")
        except Exception:
            logging.exception("ifs_calibrate: heater off")

    # Command
    cmd_IFS_CALIBRATE_help = ("Calibrate Happy Hare's IFS gears and tube "
                              "length: [SLOTS=0,1,..] [LENGTH=] [VALIDATE=1] "
                              "[ACTION=abort|later|status]")

    def cmd_IFS_WHEEL_TIME(self, gcmd):
        """IFS_WHEEL_TIME SLOT=n [MOTOR=gear|extruder|synced] [MOVE=200]
        [SPEED=3]: one timed move (after a PRE_MOVE the same way), for
        diagnostics. MOVE below 0 goes back. Moves the strand as MMU_TEST_MOVE
        would: the caller makes room and keeps the nozzle hot for the
        extruder."""
        if self.state == 'running':
            raise gcmd.error("IFS calibration is running")
        if self._printing():
            raise gcmd.error("Not during a print")
        slot = gcmd.get_int('SLOT', minval=0, maxval=3)
        motor = gcmd.get('MOTOR', 'gear')
        if motor not in ('gear', 'extruder', 'synced'):
            raise gcmd.error("MOTOR is gear, extruder or synced")
        move = gcmd.get_float('MOVE', self.default_length)
        if abs(move) < 60.:
            raise gcmd.error("MOVE needs at least 60 mm either way")
        speed = gcmd.get_float('SPEED', SPEED, minval=0.5, maxval=20.)
        self.in_command = True
        try:
            r = self._timed(slot, motor, speed, move)
        except MeasureError as e:
            raise gcmd.error(str(e))
        finally:
            self.in_command = False
        gcmd.respond_info(
            "IFS_WHEEL_TIME slot=%d motor=%s move=%.1f speed=%.2f "
            "frequency=%.6f rel_se=%.5f turns=%d cv=%.4f mm_per_turn=%.4f" % (
                slot + 1, motor, move, speed, r['frequency'], r['rel_se'],
                r['turns'], r['cv'], speed / r['frequency']))

    def cmd_IFS_CALIBRATE(self, gcmd):
        action = gcmd.get('ACTION', 'start').lower()
        if action == 'abort':
            if self.state == 'running':
                self.abort = True
                gcmd.respond_info("IFS calibration: stopping after the "
                                  "command in progress")
            return
        if action == 'later':
            self.snoozed = True
            gcmd.respond_raw("// action:prompt_end")
            gcmd.respond_info("IFS calibration: reminder off until the next "
                              "restart (IFS_CALIBRATE to run it)")
            return
        if action == 'status':
            gcmd.respond_info("IFS calibration: %s, %s; calibrated %s\n%s" % (
                self.state, self.message, self.calibrated_on() or "never",
                self.results))
            return
        if action != 'start':
            raise gcmd.error("ACTION is abort, later or status")
        if self.state == 'running':
            raise gcmd.error("IFS calibration is already running")
        if self._printing():
            raise gcmd.error("Not during a print")
        st = self._mmu_status()
        gate_status = st.get('gate_status') or []
        text = gcmd.get('SLOTS', '')
        if text:
            try:
                slots = sorted({int(s) for s in text.split(',') if s.strip()})
            except ValueError:
                raise gcmd.error("SLOTS is a list of slot numbers 0-3")
        else:
            slots = [i for i, s in enumerate(gate_status) if s and s != 0]
        slots = [s for s in slots if 0 <= s < len(gate_status)]
        if not slots:
            raise gcmd.error("No slot has filament: put filament in the "
                             "slots first")
        # Before heating: Happy Hare won't load an MMU it counts as
        # uncalibrated, and IFS_CALIBRATE's first step is a load
        if self._hh_blocked(slots):
            raise gcmd.error("IFS calibration can't start: Happy Hare won't "
                             "load until the steps above are done")
        for s in slots:
            try:
                self._encoder(s)
            except Exception as e:
                raise gcmd.error(str(e))
        temps = {}
        for s in slots:
            mt, err = self._slot_temp(s)
            if err:
                raise gcmd.error(err)
            temps[s] = mt
        self.length = gcmd.get_float('LENGTH', self.default_length, minval=60.,
                                     maxval=300.)
        self.do_gears = gcmd.get_int('GEARS', 1, minval=0, maxval=1)
        # Off by default: Happy Hare's tube measurement feeds from the gate,
        # but an IFS strand parks near the toolhead and is fed into the
        # extruder (printer 1); loads from the park point don't use it
        self.do_bowden = gcmd.get_int('BOWDEN', 0, minval=0, maxval=1)
        self.do_check = gcmd.get_int('CHECK', 1, minval=0, maxval=1)
        self.validate = gcmd.get_int('VALIDATE', 0, minval=0, maxval=1)
        gcmd.respond_raw("// action:prompt_end")
        self.slots = slots
        self.results = {}
        self.check = None
        self.abort = False
        self.state = 'running'
        # Happy Hare heats to the slot's temperature for an unload it can't do
        # cold: make it the confirmed one
        gate_temps = self._mmu_status().get('gate_temperature') or []
        for s in slots:
            t = temps[s][1]
            if s >= len(gate_temps) or gate_temps[s] != t:
                self.gcode.run_script_from_command(
                    "MMU_GATE_MAP GATE=%d TEMP=%d QUIET=1" % (s, t))
        self._set(phase='starting', progress=0., slot=slots[0],
                  message="calibrating %s" % (", ".join(
                      "slot %d (%s %d C)" % (s + 1, temps[s][0], temps[s][1])
                      for s in slots)))
        self.work = self.reactor.register_timer(self._work,
                                                self.reactor.NOW)

    def get_status(self, eventtime):
        return {'state': self.state, 'phase': self.phase, 'slot': self.slot,
                'slots': list(self.slots), 'message': self.message,
                'progress': round(self.progress, 3),
                'results': dict(self.results), 'check': self.check,
                'calibrated': self.calibrated_on(),
                'length': self.length}


def load_config(config):
    return IfsCalibrate(config)
