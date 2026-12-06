# IFS_CHECK (extras/ifs_check.py) on mock printers: what it reports and
# which problems it names.
import importlib.util
import os
import unittest

spec = importlib.util.spec_from_file_location(
    "ifs_check", os.path.join(os.path.dirname(__file__), '..', 'plugin', 'extras', 'ifs_check.py'))
ck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ck)


class Obj:
    def __init__(self, status, **kw):
        self.status = status
        self.__dict__.update(kw)
    def get_status(self, eventtime):
        return self.status


def printer(mmu_status=None, blocked=False, variables=None, mcu='v2025.1-ifs',
            wheels=(700, 650, 640, 690)):
    class Cal:
        def check_if_not_calibrated(self, required, silent, check_gates):
            assert silent is True and required == 0b01111
            return blocked
    unit = Obj(None, calibrator=Cal())
    entries = dict((k, v) for k, v in (mmu_status or {}).get('sensors', {}).items()
                   if k.startswith('mmu_entry_'))
    sm = type('SM', (), {'check_gate_sensor':
                         lambda self, name, g: entries.get('%s_%d' % (name, g))})()
    objs = {
        'save_variables': Obj(None, allVariables=variables or {}),
        'mcu ifs': Obj({'mcu_version': mcu} if mcu else {}),
    }
    for g, w in enumerate(wheels):
        objs['temperature_sensor ifs_spool%d_stall' % (g + 1)] = Obj({'temperature': w})
    if mmu_status is not None:
        st = dict(mmu_status)
        st['sensors'] = dict((k, v) for k, v in st.get('sensors', {}).items()
                             if not k.startswith('mmu_entry_'))
        objs['mmu'] = Obj(st, mmu_unit=lambda g: unit, sensor_manager=sm)
    return type('P', (), {'lookup_object': lambda self, n, d=None: objs.get(n, d)})()


def check(**kw):
    c = ck.IfsCheck.__new__(ck.IfsCheck)
    c.printer = printer(**kw)
    c.reactor = type('R', (), {'monotonic': lambda self: 0.})()
    c._build = lambda: ['plugin v4.2.0.1-rc6 (abc)', 'happy-hare v4.2.0-kiln.5 (def)']
    return c.report()


GOOD = {
    'enabled': True, 'print_state': 'ready', 'is_homed': True, 'is_paused': False,
    'filament_pos': 0, 'gate': 0,
    'sensors': {'toolhead': False, 'mmu_entry_0': True, 'mmu_entry_1': True,
                'mmu_entry_2': False, 'mmu_entry_3': True},
    'gate_status': [1, 1, 0, 1],
    'gate_material': ['PLA', 'PETG', '', 'PLA'],
    'gate_temperature': [220, 240, 200, 220],
}
CALIBRATED = {'ifs_hh_calibrated': '2026-12-05',
              'mmu_ifs_gear_rotation_distances': [4.7441, 4.7789, -1, 4.7341],
              'mmu_ifs_bowden_lengths': [600., 600., 600., 600.]}


class Report(unittest.TestCase):
    def test_a_ready_printer_has_no_problems(self):
        lines, problems = check(mmu_status=GOOD, variables=CALIBRATED)
        self.assertEqual(problems, [])
        text = "\n".join(lines)
        self.assertIn("plugin v4.2.0.1-rc6", text)
        self.assertIn("IFS firmware: v2025.1-ifs", text)
        self.assertIn("Loading: allowed", text)
        self.assertIn("IFS_CALIBRATE: run 2026-12-05", text)
        self.assertIn("Slot 1 (gate 0): inlet filament, available, PLA 220 C, gear 4.7441, tube 600 mm, wheel 700", text)
        self.assertIn("Slot 3 (gate 2): inlet empty, empty, no material, gear default", text)

    def test_fresh_install_names_the_calibration(self):
        _, problems = check(mmu_status=GOOD, blocked=True)
        self.assertTrue(any("won't load until it's calibrated" in p for p in problems))
        self.assertIn("IFS_CALIBRATE hasn't run", problems)

    def test_filament_without_material(self):
        st = dict(GOOD, gate_material=['', 'PETG', '', 'PLA'])
        _, problems = check(mmu_status=st, variables=CALIBRATED)
        self.assertEqual(problems, ["slot 1 has filament but no material set"])

    def test_paused_and_disabled(self):
        st = dict(GOOD, enabled=False, is_paused=True, reason_for_pause="Gate 1: jam")
        _, problems = check(mmu_status=st, variables=CALIBRATED)
        self.assertIn("Happy Hare is disabled (MMU ENABLE=1)", problems)
        self.assertIn("Happy Hare is paused: Gate 1: jam", problems)

    def test_no_happy_hare(self):
        lines, problems = check(mcu=None)
        self.assertIn("the IFS isn't answering as Klipper", problems)
        self.assertIn("Happy Hare isn't loaded", problems)
        self.assertIn("IFS firmware: not answering", lines)

    def test_missing_fields_dont_break_it(self):
        lines, problems = check(mmu_status={'enabled': True}, variables={})
        self.assertEqual(len([l for l in lines if l.startswith("Slot ")]), 4)


if __name__ == '__main__':
    unittest.main()
