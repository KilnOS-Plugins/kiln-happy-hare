# IFS_CHECK: one report of what Happy Hare and the IFS need, to read or to
# paste when asking for help. It only reads: nothing moves or heats.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import os

UNIT = 'ifs'
NUM_SLOTS = 4
HH_ESSENTIAL = 0b01111      # Happy Hare's CALIBRATED_ESSENTIAL: MMU_LOAD's check
CAL_VAR = 'ifs_hh_calibrated'
GATE_STATUS = {-1: 'unknown', 0: 'empty', 1: 'available', 2: 'available'}
FILAMENT = {0: 'unloaded', 10: 'loaded', -1: 'unknown'}
BUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'BUILD')


def _list(v, i, default=None):
    try:
        return v[i]
    except (IndexError, KeyError, TypeError):
        return default


class IfsCheck:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command('IFS_CHECK', self.cmd_IFS_CHECK,
                                    desc=self.cmd_IFS_CHECK_help)

    cmd_IFS_CHECK_help = ("What Happy Hare and the IFS need: versions, "
                          "calibration, each slot (reads only)")

    def _obj(self, name):
        return self.printer.lookup_object(name, None)

    def _status(self, name):
        obj = self._obj(name)
        if obj is None or not hasattr(obj, 'get_status'):
            return None
        try:
            return obj.get_status(self.reactor.monotonic())
        except Exception:
            logging.exception("ifs_check: %s status", name)
            return None

    def _variables(self):
        sv = self._obj('save_variables')
        return getattr(sv, 'allVariables', None) or {}

    def _build(self):
        try:
            with open(BUILD) as f:
                return [l.split(' from ')[0].strip() for l in f if l.strip()]
        except OSError:
            return []

    def _inlet(self, mmu, gate):
        """The slot's inlet sensor: True/False, None if unknown. Happy Hare's status names
        only the selected gate's sensors"""
        try:
            return mmu.sensor_manager.check_gate_sensor('mmu_entry', gate)
        except Exception:
            return None

    def _hh_blocked(self, mmu):
        """True/False: would Happy Hare refuse to load; None: can't tell"""
        try:
            cal = mmu.mmu_unit(0).calibrator
            return bool(cal.check_if_not_calibrated(
                HH_ESSENTIAL, silent=True,
                check_gates=list(range(NUM_SLOTS))))
        except Exception:
            logging.exception("ifs_check: Happy Hare calibration check")
            return None

    def report(self):
        """The report's lines and the problems found"""
        lines, problems = [], []
        build = self._build()
        lines.append("Versions: %s" % ("; ".join(build) or "plugin unknown"))
        mcu = self._status('mcu ifs') or {}
        lines.append("IFS firmware: %s" % (mcu.get('mcu_version') or
                                           "not answering"))
        if not mcu.get('mcu_version'):
            problems.append("the IFS isn't answering as Klipper")

        mmu = self._obj('mmu')
        st = self._status('mmu')
        if mmu is None or st is None:
            problems.append("Happy Hare isn't loaded")
            return lines, problems
        state = st.get('print_state', '?')
        lines.append("Happy Hare: %s, %s, selector %s" % (
            "enabled" if st.get('enabled') else "disabled", state,
            "homed" if st.get('is_homed') else "not homed"))
        if not st.get('enabled'):
            problems.append("Happy Hare is disabled (MMU ENABLE=1)")
        if st.get('is_paused'):
            problems.append("Happy Hare is paused: %s" % (
                st.get('reason_for_pause') or "see the console"))

        blocked = self._hh_blocked(mmu)
        lines.append("Loading: %s" % (
            "Happy Hare refuses: calibration missing (MMU_STATUS lists it)"
            if blocked else "allowed" if blocked is False else "can't tell"))
        if blocked:
            problems.append("Happy Hare won't load until it's calibrated "
                            "(see Troubleshooting in the plugin's README)")

        v = self._variables()
        cal = v.get(CAL_VAR)
        lines.append("IFS_CALIBRATE: %s" % (("run %s" % (cal,)) if cal
                                            else "never run"))
        if not cal:
            problems.append("IFS_CALIBRATE hasn't run")

        lines.append("Unload at print end: %s" % (
            "on" if v.get('ifs_unload_at_end') else "off"))

        sensors = st.get('sensors') or {}
        th = sensors.get('toolhead')
        lines.append("Toolhead: %s, gate %s, toolhead sensor %s" % (
            FILAMENT.get(st.get('filament_pos'), st.get('filament_pos')),
            st.get('gate'),
            "filament" if th else "clear" if th is False else "off"))

        rds = v.get('mmu_%s_gear_rotation_distances' % UNIT) or []
        tubes = v.get('mmu_%s_bowden_lengths' % UNIT) or []
        for g in range(NUM_SLOTS):
            inlet = self._inlet(mmu, g)
            status = _list(st.get('gate_status'), g)
            material = _list(st.get('gate_material'), g) or ''
            temp = _list(st.get('gate_temperature'), g)
            rd = _list(rds, g)
            tube = _list(tubes, g)
            wheel = (self._status('temperature_sensor ifs_spool%d_stall'
                                  % (g + 1)) or {}).get('temperature')
            res = v.get('mmu_%s_encoder_%d_encoder_resolution' % (UNIT, g))
            lines.append(
                "Slot %d (gate %d): inlet %s, %s, %s, gear %s, tube %s, "
                "wheel %s%s" % (
                    g + 1, g,
                    "filament" if inlet else "empty" if inlet is False
                    else "?",
                    GATE_STATUS.get(status, status),
                    ("%s %s C" % (material, temp)) if material
                    else "no material",
                    ("%.4f" % rd) if rd is not None and rd >= 0
                    else "default",
                    ("%.0f mm" % tube) if tube is not None and tube >= 0
                    else "none",
                    ("%.0f" % wheel) if wheel is not None else "?",
                    (", wheel %.3f mm/pulse" % res) if res else ""))
            if inlet and not material:
                problems.append("slot %d has filament but no material set"
                                % (g + 1,))
        return lines, problems

    def cmd_IFS_CHECK(self, gcmd):
        lines, problems = self.report()
        if problems:
            lines.append("Check: " + "; ".join(problems))
        else:
            lines.append("Check: nothing found")
        gcmd.respond_info("IFS_CHECK\n" + "\n".join(lines))


def load_config(config):
    return IfsCheck(config)
