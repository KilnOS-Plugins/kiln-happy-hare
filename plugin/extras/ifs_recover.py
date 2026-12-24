# IFS_RECOVER: every slot's strand back to a known position, by the sensors.
#
# For when Happy Hare's saved positions can't be trusted: a failed load or
# unload, a strand moved by hand, a power cut. Nothing here uses a saved
# position; the saved loaded slot only decides which slot is tried first.
#
#   1. home the selector, then nudge each strand: its wheel must turn
#   2. empty the toolhead: gear alone, then cut and pull, then (HEAT=1) hot
#   3. every strand back, clear of the 4-to-1
#   4. one at a time: forward to the toolhead sensor, back to the park spot
#
# All four wheels are watched all the way: one that turns while another slot
# is selected means the selector is off, or a hand moved that strand.
#
# docs/recovery-design.md has the reasons. Recovery is the routine; Rig is
# what it does to the printer (tests/test_ifs_recover.py has a simulated one).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import contextlib
import logging

# Happy Hare's (extras/mmu/mmu_constants.py)
FILAMENT_POS_UNKNOWN, FILAMENT_POS_UNLOADED = -1, 0
GATE_UNKNOWN, GATE_EMPTY, GATE_AVAILABLE = -1, 0, 1
TOOL_GATE_UNKNOWN = -1

NUM_SLOTS = 4
NUDGE = 12.          # mm, the grip test each way
STEP = 8.            # mm, the pieces a pull is watched in
SLIPS = 2            # pieces in a row without the wheel: held. 2 x STEP is
                     # well under the gear to wheel distance (40-50 mm), so a
                     # strand whose end has left the wheel stays in its gear
FOLLOW = .5          # the wheel must show this much of a move
CLEAR = 130.         # back from the toolhead sensor or beyond: the end is out
                     # of the 4-to-1 (35-43 mm above the sensor)
PARK = 70.           # back from the toolhead sensor: Happy Hare's park spot
FREE_PULL = 40.      # try 1: an end short of the extruder's gears
CUT_PULL = 65.       # try 2: the blade is 43 mm below the sensor
HOT_PUSH = 15.       # try 3: forward first, to re-melt a swollen end
HOT_PULL = 120.      # then back: the nozzle is 85 mm below the sensor
FEED = 50.           # step 4, pieces of the feed to the sensor
TO_WHEEL = 60.       # the feed an end behind the wheel may need to reach it
DAMAGED = 20.        # mm the extruder's gears may slip on a strand
ASTRAY = 16.         # mm of gear moves turning another slot's wheel instead
MOVED = 5.           # mm a parked strand's wheel may turn


class RecoverError(Exception):
    pass


class Slot:
    def __init__(self, n):
        self.n = n
        self.name = "slot %d (T%d)" % (n + 1, n)
        self.follows = False    # its wheel follows its gear
        self.held = False       # it moved, then something stopped it
        self.cleared = False    # its end is out of the 4-to-1
        self.slip = 0.          # mm the extruder's gears slipped on it
        self.damaged = False
        self.result = None      # parked, empty, or what is wrong

    def title(self):
        return self.name[0].upper() + self.name[1:]


class Recovery:
    def __init__(self, rig, only=None, heat=False, first=None):
        self.rig = rig
        self.heat = heat
        self.slots = [Slot(n) for n in range(NUM_SLOTS)]
        self.only = set(range(NUM_SLOTS)) if only is None else set(only)
        self.first = first
        self.was_cut = False
        self.astray = (None, 0.)
        self.parked_at = {}     # slot: its wheel, when it was parked
        self.proven = False     # prove_gear() has its own say on the selector

    # Moves, watched on every wheel
    def _move(self, slot, mm, motor='gear'):
        before = self.rig.wheels()
        self.rig.move(mm, motor)
        after = self.rig.wheels()
        moved = [abs(a - b) for a, b in zip(after, before)]
        if motor == 'gear':     # the extruder may well hold another's
            self._watch(slot, mm, moved)
        return moved

    def _watch(self, slot, mm, moved):
        """The gear moved the selected slot by mm: stop when it is another
        slot's strand that keeps moving instead"""
        mm = abs(mm)
        others = [n for n in range(NUM_SLOTS)
                  if n != slot.n and moved[n] >= mm * FOLLOW]
        if mm < 1. or moved[slot.n] >= mm * FOLLOW or not others:
            self.astray = (None, 0.)
            return
        who, total = self.astray
        total = mm + (total if who == (slot.n, others[0]) else 0.)
        self.astray = ((slot.n, others[0]), total)
        if total >= ASTRAY and self.proven:
            raise RecoverError(
                "The selector is off: it was sent to slot %d and slot %d's"
                " filament moved" % (slot.n + 1, others[0] + 1))

    def _pull(self, slot, limit, motor='gear', until_clear=False):
        """Back in STEP pieces for at most limit mm, until the wheel stops
        following (the gear then gives those mm back) or, with until_clear,
        the toolhead sensor clears. Returns (mm followed, why it ended:
        'clear', 'held' or 'limit')."""
        pulled = slips = 0.
        while pulled < limit:
            if until_clear and not self.rig.head():
                return pulled, 'clear'
            seen = self._move(slot, -STEP, motor)[slot.n]
            if seen >= STEP * FOLLOW:
                pulled += STEP
                slips = 0
                continue
            slips += 1
            if motor != 'gear':
                slot.slip += STEP
            if slips >= SLIPS:
                if until_clear and not self.rig.head():
                    return pulled, 'clear'
                self.rig.move(slips * STEP, 'gear')
                return pulled, 'held'
        if until_clear and not self.rig.head():
            return pulled, 'clear'
        return pulled, 'limit'

    # 1. The selector and the gear
    def _nudge_all(self):
        wrong = None
        for slot in self.filled:
            self.rig.select(slot.n)
            ahead = self._move(slot, NUDGE)
            back = self._move(slot, -NUDGE)
            moved = [max(a, b) for a, b in zip(ahead, back)]
            slot.follows = moved[slot.n] >= NUDGE * FOLLOW
            others = [n for n in range(NUM_SLOTS)
                      if n != slot.n and moved[n] >= NUDGE * FOLLOW]
            if others:
                wrong = (slot.n, others[0])
        return wrong

    def prove_gear(self):
        for attempt in range(2):
            self.rig.say("Homing the selector")
            self.rig.home()
            wrong = self._nudge_all()
            if wrong is None and any(s.follows for s in self.filled):
                self.proven = True
                return
        if wrong is not None:
            raise RecoverError(
                "The selector is off: it was sent to slot %d and slot %d's"
                " filament moved" % (wrong[0] + 1, wrong[1] + 1))
        # No wheel turned. With one or two strands both can be held in the
        # head; with more it is the gear or the selector
        if len(self.filled) > 2 or not self.rig.head():
            raise RecoverError(
                "The IFS gear isn't moving any filament (%s). The rollers are"
                " open: check that each strand sits in its slot, and the"
                " selector" % (", ".join(s.name for s in self.filled),))
        self.proven = True

    # 2. The toolhead
    def _by_first(self, slots):
        return sorted(slots, key=lambda s: (s.n != self.first, s.n))

    def empty_head(self):
        if not self.rig.head():
            return
        self.rig.say("Filament in the toolhead: finding which slot's")
        for slot in self._by_first(s for s in self.filled if s.follows):
            # It may be free, or held with some slack in its tube: only
            # the whole pull tells
            self.rig.select(slot.n)
            _, why = self._pull(slot, CLEAR, until_clear=True)
            if why == 'clear':
                self.rig.say("It was %s, out of the toolhead now"
                             % (slot.name,))
                self._pull(slot, CLEAR)
                slot.cleared = True
                return
            slot.cleared = why == 'limit'
            slot.follows = slot.cleared
            slot.held = not slot.cleared
        # One that stopped partway first: one that never moved may just not
        # be in its gear
        todo = sorted(self._by_first(s for s in self.filled if not s.follows),
                      key=lambda s: not s.held)
        while todo:
            slot = todo.pop(0)
            other = self._free(slot)
            if other is slot:
                slot.follows = True
                return
            if other in todo:
                # The extruder turned that one's wheel: it is in there
                todo.remove(other)
                todo.insert(0, other)
        held = [s for s in self.filled if not s.follows]
        if not held:
            raise RecoverError(
                "A loose piece of filament is in the toolhead. No slot's"
                " filament is. Take the tube off the top of the toolhead,"
                " pull the piece out, then run IFS_RECOVER again")
        raise RecoverError(
            "%s won't come out of the toolhead. %sBy hand: take the tube off"
            " the top of the toolhead, pull the strand back, cut its end"
            " clean, then IFS_RECOVER again" % (
                " or ".join(s.title() for s in held),
                "" if self.heat else "IFS_RECOVER HEAT=1 tries it with the"
                " nozzle hot. "))

    def _free(self, slot):
        """The slot when its strand is out; another when the extruder holds
        that one's; else None"""
        self.rig.select(slot.n)
        self.rig.say("%s: pulling it out of the toolhead" % (
            slot.title(),))
        # Forward first: an end barely past its gear stays in it
        self.rig.move(SLIPS * STEP, 'gear')
        _, why = self._pull(slot, FREE_PULL, until_clear=True)
        if why != 'clear':
            self.rig.say("%s: pulling with the extruder too%s" % (
                slot.title(), "" if self.was_cut else ", after a cut"))
            if not self.was_cut:    # whichever strand is at the blade
                self.rig.cut()
                self.was_cut = True
            self.rig.select(slot.n)
            moved = self._move(slot, -STEP, 'both')
            for other in self.filled:
                if other is not slot and moved[other.n] >= STEP * FOLLOW:
                    return other
            _, why = self._pull(slot, CUT_PULL, 'both', until_clear=True)
        if why != 'clear' and self.heat:
            self.rig.say("%s: heating the nozzle to free it" % (
                slot.title(),))
            self.rig.heat(slot.n)
            self.rig.select(slot.n)
            self.rig.move(HOT_PUSH, 'both')
            _, why = self._pull(slot, HOT_PULL, 'both', until_clear=True)
            slot.damaged = True
        slot.damaged = slot.damaged or slot.slip > DAMAGED
        return slot if why == 'clear' else None

    # 3. The 4-to-1
    def clear_combiner(self):
        self.rig.say("Moving every strand out of the 4-to-1")
        for slot in self.filled:
            if slot.cleared:
                continue
            if not slot.follows:
                # The head is empty and its wheel never turned: its end is
                # still behind the wheel, and pulling would take it out of
                # its gear (or the spool holds it: step 4 will tell)
                slot.cleared = True
                continue
            self.rig.select(slot.n)
            if slot.damaged:
                # All the way back: its end needs cutting, and nothing of it
                # may stay in the 4-to-1. The wheel stops when the end has
                # passed it, or when something holds the strand
                mm, why = self._pull(slot, self.rig.tube(slot.n) * 1.3)
                slot.result = (
                    "pulled back %.0f mm. Take it out, cut its end clean and"
                    " push it in again" % (mm,))
            else:
                self._pull(slot, CLEAR)
            slot.cleared = True

    # 4. Each strand to the toolhead sensor and back
    def _locate(self, slot):
        """True when parked; else slot.result says why not"""
        self.rig.select(slot.n)
        limit = self.rig.tube(slot.n) * 1.2 + CLEAR
        fed = still = 0.
        turned = False
        while fed < limit:
            before = self.rig.wheels()
            mm, seen = self.rig.feed_to_head(min(FEED, limit - fed))
            moved = [abs(a - b) for a, b in zip(self.rig.wheels(), before)]
            wheel = moved[slot.n]
            self._watch(slot, mm, moved)
            fed += mm
            if seen:
                self.rig.move(-PARK, 'gear')
                if self.rig.head():
                    raise RecoverError(
                        "%s went to the toolhead but the sensor didn't clear"
                        " %.0f mm back" % (slot.title(), PARK))
                return True
            if wheel >= mm * FOLLOW:
                turned = True
                continue
            if turned:
                # Out of the way again, for the other slots
                self._pull(slot, CLEAR)
                slot.result = "stopped after %.0f mm, before the toolhead" % (
                    fed,)
                return False
            if wheel > 1.:
                turned = True       # its end just reached the wheel
                continue
            still += mm
            if still >= TO_WHEEL:
                break
        slot.result = ("fed %.0f mm without reaching the toolhead" % (fed,)
                       if turned else
                       "the gear doesn't move it: push it in again")
        return False

    def park_all(self, slots=None):
        todo = [s for s in slots or self.filled
                if not s.result and s.n in self.only]
        for again in (True, False):
            missed = []
            for slot in todo:
                self.rig.say("%s: to the toolhead sensor and back" % (
                    slot.title(),))
                slot.result = None
                if self._locate(slot):
                    slot.result = 'parked'
                    self.parked_at[slot.n] = self.rig.wheels()[slot.n]
                    self.rig.parked(slot.n)
                else:
                    missed.append(slot)
            todo = missed
            if not again or not todo:
                break

    def _moved_since(self):
        wheels = self.rig.wheels()
        return [s for s in self.filled if s.result == 'parked'
                and abs(wheels[s.n] - self.parked_at[s.n]) >= MOVED]

    def check_parked(self):
        """A strand that moved after it was parked: once more, clear of the
        4-to-1 first"""
        moved = self._moved_since()
        if not moved:
            return
        for slot in moved:
            self.rig.say("%s moved after it was parked: parking it again" % (
                slot.title(),))
            slot.result = None
            self.rig.unparked(slot.n)
            self.rig.select(slot.n)
            self._pull(slot, CLEAR)
        self.park_all(moved)
        for slot in self._moved_since():
            slot.result = ("it keeps moving while other slots are parked. Is"
                           " something pulling on it?")
            self.rig.unparked(slot.n)

    def run(self):
        self.filled = [s for s in self.slots if self.rig.inlet(s.n)]
        for s in self.slots:
            if s not in self.filled:
                s.result = 'empty'
        if not self.filled:
            if self.rig.head():
                raise RecoverError(
                    "All four slots are empty, but the toolhead sensor sees"
                    " filament: a piece is left in the toolhead")
            return self.slots
        self.prove_gear()
        self.empty_head()
        self.clear_combiner()
        self.park_all()
        self.check_parked()
        return self.slots


class Rig:
    """The printer: Happy Hare's own moves and sensors"""
    HEAD = 'toolhead'

    def __init__(self, printer, gcode, mmu):
        self.printer = printer
        self.gcode = gcode
        self.mmu = mmu
        self.unit = mmu.mmu_unit(0)

    def say(self, msg):
        self.gcode.respond_info("IFS_RECOVER: " + msg)

    def inlet(self, n):
        return self.mmu.sensor_manager.check_gate_sensor(
            'mmu_entry', n) is True

    def head(self):
        self.mmu.movequeue_wait()
        # The sensor is read twice a second
        self.mmu.toolhead.dwell(.6)
        self.mmu.movequeue_wait()
        return self.mmu.sensor_manager.check_sensor(self.HEAD) is True

    def wheels(self):
        self.mmu.movequeue_wait()
        self.mmu.get_encoder_distance(dwell=True)   # the last counts are in
        return [self.unit.encoder_for(n).get_distance()
                for n in range(NUM_SLOTS)]

    def tube(self, n):
        return self.unit.calibrator.get_bowden_length()

    def home(self):
        # The selector's own homing: Happy Hare's refuses with filament
        # loaded. On the IFS the cam only opens and closes rollers
        self.unit.motors_onoff(False, 'all')
        self.mmu.toolhead.dwell(1.)
        self.mmu.movequeue_wait()
        self.unit.selector.home()

    def select(self, n):
        if self.mmu.gate_selected != n:
            self.mmu.select_gate(n)

    def move(self, mm, motor):
        self.mmu.move_filament(
            "IFS_RECOVER", mm, wait=True,
            motor='gear+extruder' if motor == 'both' else 'gear')

    def feed_to_head(self, mm):
        actual, homed, _, _ = self.mmu.move_filament(
            "IFS_RECOVER to the toolhead sensor", mm, motor='gear',
            homing_move=1, endstop_name=self.HEAD, wait=True)
        return actual, homed

    def cut(self):
        # Every axis or none: G28 lowers the bed before X and Y move, so a
        # print on it is safe; X or Y alone wouldn't
        toolhead = self.printer.lookup_object('toolhead')
        now = self.printer.get_reactor().monotonic()
        if toolhead.get_status(now)['homed_axes'] != 'xyz':
            self.gcode.run_script_from_command("G28")
        self.mmu.form_tip_standalone()

    def heat(self, n):
        temp = max(self.mmu.gate_maps.gate_temperature[n], 200)
        self.gcode.run_script_from_command("_MMU_TO_BOX")
        self.gcode.run_script_from_command("M109 S%d" % (temp,))

    def parked(self, n):
        self.mmu.set_gate_parked_at_toolhead(n, True)

    def unparked(self, n):
        self.mmu.set_gate_parked_at_toolhead(n, False)


class IfsRecover:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command('IFS_RECOVER', self.cmd_IFS_RECOVER,
                                    desc=self.cmd_IFS_RECOVER_help)

    cmd_IFS_RECOVER_help = (
        "Find every slot's filament by the sensors and park it: [HEAT=1] the"
        " nozzle may heat to free a stuck strand, [LOAD=n] then load tool n,"
        " [SLOTS=0,1,..] only park these")

    @contextlib.contextmanager
    def _quiet(self, mmu):
        # Moving strands past their sensors is neither a runout nor a new
        # spool. Kiln's own toolhead sensor would pause: the next load turns
        # it on again (_MMU_POST_LOAD)
        self.gcode.run_script_from_command(
            "SET_FILAMENT_SENSOR SENSOR=toolhead ENABLE=0")
        with mmu.wrap_suspend_calibration_events():
            yield

    def cmd_IFS_RECOVER(self, gcmd):
        mmu = self.printer.lookup_object('mmu', None)
        if mmu is None:
            raise gcmd.error("IFS_RECOVER: Happy Hare isn't loaded")
        if mmu.is_in_print():
            raise gcmd.error("IFS_RECOVER: not during a print")
        only = gcmd.get('SLOTS', None)
        if only is not None:
            try:
                only = {int(v) for v in only.split(',')}
            except ValueError:
                raise gcmd.error("IFS_RECOVER: SLOTS=0,1,2,3")
        load = gcmd.get_int('LOAD', None, minval=0, maxval=NUM_SLOTS - 1)
        heat = gcmd.get_int('HEAT', 0, minval=0, maxval=1)
        first = mmu.gate_selected if mmu.gate_selected >= 0 else None
        # Until it is done, nothing is known: a restart in the middle must
        # not find an old position
        mmu.set_filament_pos_state(FILAMENT_POS_UNKNOWN, silent=True)
        for n in range(NUM_SLOTS):
            mmu.set_gate_parked_at_toolhead(n, False)
        rig = Rig(self.printer, self.gcode, mmu)
        recovery = Recovery(rig, only, bool(heat), first)
        error = None
        try:
            with self._quiet(mmu):
                slots = recovery.run()
                mmu.set_filament_pos_state(FILAMENT_POS_UNLOADED, silent=True)
        except RecoverError as e:
            error = str(e)
        except Exception as e:
            logging.exception("ifs_recover")
            error = "stopped: %s" % (e,)
        finally:
            if heat:
                self.gcode.run_script_from_command("M104 S0")
        for s in recovery.slots:
            if s.result == 'parked':
                mmu.gate_maps.set_gate_status(s.n, GATE_AVAILABLE)
            elif s.result != 'empty':
                mmu.gate_maps.set_gate_status(s.n, GATE_UNKNOWN)
        mmu._set_tool_selected(TOOL_GATE_UNKNOWN)
        with contextlib.suppress(Exception):
            mmu.selector().filament_release()
        material = mmu.gate_maps.gate_material
        # The error itself is raised below: say it once
        report = ["IFS_RECOVER: " + ("stopped" if error else "done")]
        for s in recovery.slots:
            report.append("  %s%s: %s" % (
                s.title(),
                " " + material[s.n] if material[s.n] else "",
                s.result or "not reached"))
        gcmd.respond_info("\n".join(report))
        if error is not None:
            raise gcmd.error(error)
        if load is not None:
            if recovery.slots[load].result != 'parked':
                raise gcmd.error("IFS_RECOVER: slot %d isn't ready to load"
                                 % (load + 1,))
            self.gcode.run_script_from_command("MMU_CHANGE_TOOL TOOL=%d"
                                               % (load,))


def load_config(config):
    return IfsRecover(config)
