# The wheel timing of extras/ifs_calibrate.py on simulated wheel readings:
# a sine and a lopsided clipped wave, noise, an eccentric wheel, the
# acceleration at both ends, 20 and 40 ms samples. A 4 % faster motor must
# come out 4 % faster, whatever the start phase.
import math
import os
import random
import importlib.util
import unittest

spec = importlib.util.spec_from_file_location(
    "ifs_calibrate", os.path.join(os.path.dirname(__file__), '..', 'plugin', 'extras', 'ifs_calibrate.py'))
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)

def signal(pos, shape):
    ph = (pos / 10.53) % 1.0
    s = math.sin(2*math.pi*ph)
    if shape == 'skew':   # lopsided, clipped: far from a sine
        s = math.sin(2*math.pi*ph + 0.6*math.sin(2*math.pi*ph)); s = max(min(s*1.3, 1), -0.8)
    return 0.67 + 0.15*s

def run(v, length=100., shape='sine', noise=0.002, ecc=0.0, accel=100., dt=0.02, t0=None, seed=1, jitter=0.0):
    rnd = random.Random(seed); t = 0.; samples = []
    # jitter: the strand's place at the wheel wanders by this many mm (std),
    # a new random offset each turn, interpolated between: turn-to-turn
    # variation like the printers' (1-2 %% at 0.1 mm)
    offs = [rnd.gauss(0, jitter) for _ in range(int(length / 10.53) + 4)]
    def wander(p):
        k = p / 10.53; i = int(k); f = k - i
        return offs[i] * (1 - f) + offs[i + 1] * f
    tacc = v/accel; T = length/v + tacc
    pos0 = rnd.uniform(0, 10.53) if t0 is None else t0
    while t < T + 0.5:
        if t < tacc: p = 0.5*accel*t*t
        elif t < T - tacc: p = 0.5*accel*tacc**2 + v*(t - tacc)
        elif t < T: tt = T - t; p = length - 0.5*accel*tt*tt
        else: p = length
        # eccentric wheel: the angle runs ahead/behind within each turn
        wp = p + ecc*math.sin(2*math.pi*(p+pos0)/10.53) + (wander(max(p, 0.)) if jitter else 0.)
        samples.append((t, signal(wp+pos0, shape) + rnd.gauss(0, noise)))
        t += dt
    return ic.wheel_period(samples, noise)

class T(unittest.TestCase):
    def check_ratio(self, **kw):
        for seed in range(5):
            e = run(3.0, seed=seed, **kw); g = run(3.0*1.04, seed=seed+50, **kw)
            r = e['period']/g['period']
            self.assertAlmostEqual(r, 1.04, delta=0.0015, msg=(kw, seed, r))
    def test_sine(self): self.check_ratio()
    def test_skewed_wave(self): self.check_ratio(shape='skew')
    def test_noisy(self): self.check_ratio(noise=0.006)
    def test_very_noisy(self): self.check_ratio(noise=0.01, shape='skew', ecc=0.5)
    def test_slow_sampling(self): self.check_ratio(dt=0.04)
    def test_eccentric(self): self.check_ratio(ecc=0.5)
    def test_mm_per_turn(self):
        r = run(3.0); self.assertAlmostEqual(3.0*r['period'], 10.53, delta=0.02)
    def test_still_wheel(self):
        with self.assertRaises(ic.MeasureError): ic.wheel_period([(i*0.02, 0.6) for i in range(500)])
    def test_short(self):
        with self.assertRaises(ic.MeasureError): run(3.0, length=40.)
class Uncertainty(unittest.TestCase):
    """The period's reported error must match the scatter it really has."""

    def scatter(self, length, jitter):
        true = 10.53 / 3.0
        errs, reported = [], []
        for seed in range(40):
            r = run(3.0, length=length, jitter=jitter, seed=seed)
            errs.append(r['period'] / true - 1.)
            reported.append(r['rel_se'])
        m = sum(errs) / len(errs)
        sd = math.sqrt(sum((e - m) ** 2 for e in errs) / (len(errs) - 1))
        return sd, sum(reported) / len(reported), max(abs(e) for e in errs)

    def test_reported_error_matches_the_scatter(self):
        for length in (100., 200.):
            sd, rep, _ = self.scatter(length, 0.11)
            self.assertTrue(0.6 < sd / rep < 1.6, (length, sd, rep))

    def test_longer_runs_are_tighter(self):
        sd100, _, _ = self.scatter(100., 0.11)
        sd200, _, _ = self.scatter(200., 0.11)
        self.assertLess(sd200, sd100 / 2.)


def _r(f, se):
    return {'frequency': f, 'rel_se': se}


class Combine(unittest.TestCase):
    EXT = _r(0.2645, 0.0008)

    def test_agreeing_runs(self):
        gear = [_r(0.2833, 0.0008), _r(0.2836, 0.0008), _r(0.2831, 0.0008)]
        ratio, err = ic.combine(self.EXT, gear)
        self.assertAlmostEqual(ratio, 0.28333 / 0.2645, delta=0.0005)
        self.assertLess(err, ic.MAX_SE)

    def test_a_run_off_the_others_is_refused(self):
        gear = [_r(0.2833, 0.0008), _r(0.2836, 0.0008), _r(0.2900, 0.0008)]
        with self.assertRaises(ic.MeasureError):
            ic.combine(self.EXT, gear)

    def test_printer1_slot3_back_runs_agree(self):
        # Real runs, 200 mm each: 0.08 % apart at 0.08 % each
        gear = [_r(0.2804380, 0.00087), _r(0.2806525, 0.00080), _r(0.2806314, 0.00079)]
        ratio, err = ic.combine(_r(0.2649479, 0.00080), gear)
        # The extruder's load-to-load floor dominates
        self.assertAlmostEqual(err, ic.EXT_FLOOR, delta=0.0005)
        self.assertLess(err, ic.MAX_SE)

    def test_noisy_runs_may_differ_more(self):
        # The printer 1 slot 3 case of 100 mm runs: 0.65 % apart at about
        # 0.3 % each is within their errors; the average is good to ~0.2 %
        gear = [_r(0.28358, 0.003), _r(0.28495, 0.003), _r(0.28542, 0.003)]
        ratio, err = ic.combine(self.EXT, gear)
        self.assertAlmostEqual(err, 0.0054, delta=0.0004)

    def test_imprecise_runs_are_flagged(self):
        gear = [_r(0.2833, 0.012), _r(0.2836, 0.012), _r(0.2831, 0.012)]
        ratio, err = ic.combine(self.EXT, gear)
        self.assertGreater(err, ic.MAX_SE)


if __name__ == "__main__":
    unittest.main()


class SlotTemp(unittest.TestCase):
    """The nozzle temperature comes from the slot's material, never from
    Happy Hare's default of 200 C (too cold for PETG)."""

    def slot_temp(self, materials, temps, slot=0):
        cal = ic.IfsCalibrate.__new__(ic.IfsCalibrate)
        cal._mmu_status = lambda: {'gate_material': materials,
                                   'gate_temperature': temps}
        return cal._slot_temp(slot)

    def test_known_material_ignores_the_default_temperature(self):
        self.assertEqual(self.slot_temp(['PETG', '', '', ''], [200] * 4),
                         (('PETG', 240), None))

    def test_material_case_and_spaces(self):
        self.assertEqual(self.slot_temp([' petg '], [200])[0][1], 240)

    def test_no_material_is_refused(self):
        mt, err = self.slot_temp(['', '', '', ''], [200] * 4)
        self.assertIsNone(mt)
        self.assertIn("slot 1 has no material set", err)

    def test_other_material_uses_the_slot_temperature(self):
        self.assertEqual(self.slot_temp(['PC'], [270]), (('PC', 270), None))

    def test_other_material_without_a_temperature_is_refused(self):
        mt, err = self.slot_temp(['PC'], [0])
        self.assertIsNone(mt)
        self.assertIn("no nozzle temperature", err)


class SaveSlot(unittest.TestCase):
    """Each calibrated slot's measurement is kept for the screen."""

    def test_record_is_one_parameter_and_merges(self):
        import ast
        sent = []
        cal = ic.IfsCalibrate.__new__(ic.IfsCalibrate)
        cal.length = 200.
        cal._variables = lambda: {ic.SLOTS_VAR: {'1': {'ratio': 1.07}}}
        cal._run = sent.append
        cal._save_slot(0, 1.04731, 0.00312, 4.7129)
        cmd = sent[0]
        self.assertTrue(cmd.startswith("SAVE_VARIABLE VARIABLE=%s VALUE=" % ic.SLOTS_VAR))
        # As Klipper parses it: shlex (posix) splits and unquotes the
        # parameters, then save_variables literal_evals the value
        import shlex
        params = dict(p.split('=', 1) for p in shlex.split(cmd)[1:])
        saved = ast.literal_eval(params['VALUE'])
        self.assertEqual(saved['1'], {'ratio': 1.07})
        self.assertEqual(saved['0']['rd'], 4.7129)
        self.assertEqual(saved['0']['error'], 0.00312)


class FinalUnload(unittest.TestCase):
    """The last unload is checked: a jammed strand fails the run, once."""

    def cal(self, states):
        c = ic.IfsCalibrate.__new__(ic.IfsCalibrate)
        seq = list(states)
        c._mmu_status = lambda: seq.pop(0) if len(seq) > 1 else seq[0]
        c.sent = []
        c._run = c.sent.append
        c._set = lambda **kw: None
        return c

    LOADED = {'filament_pos': 10, 'gate': 1, 'sensors': {'toolhead': True}}
    UNLOADED = {'filament_pos': 0, 'gate': 1, 'sensors': {'toolhead': False}}

    def test_unload_that_finishes(self):
        c = self.cal([self.LOADED, self.UNLOADED])
        c._final_unload()
        self.assertEqual(c.sent, ["MMU_UNLOAD"])

    def test_jammed_strand_fails_without_pulling_again(self):
        c = self.cal([self.LOADED, self.LOADED])
        with self.assertRaises(Exception) as cm:
            c._final_unload()
        self.assertIn("slot 2 is still in the toolhead", str(cm.exception))
        self.assertEqual(c.sent, ["MMU_UNLOAD"])

    def test_sensor_still_triggered_counts_as_stuck(self):
        c = self.cal([self.LOADED, {'filament_pos': 0, 'gate': 1, 'sensors': {'toolhead': True}}])
        with self.assertRaises(Exception):
            c._final_unload()

    def test_nothing_loaded_sends_nothing(self):
        c = self.cal([self.UNLOADED])
        c._final_unload()
        self.assertEqual(c.sent, [])


class SeedTubes(unittest.TestCase):
    """An IFS without a measured tube gets the default; a measured one is kept."""

    class Vars:
        def __init__(self, data):
            self.data = data
        def namespace(self, name, ns):
            return name.replace('mmu_', 'mmu_%s_' % ns, 1)
        def get(self, name, default, namespace=None):
            return self.data.get(self.namespace(name, namespace), default)
        def set(self, name, value, namespace=None, write=False):
            self.data[self.namespace(name, namespace)] = value

    def run_seed(self, data):
        c = ic.IfsCalibrate.__new__(ic.IfsCalibrate)
        c.default_tube, c.unit, c.seeded = 600., 'ifs', []
        v = self.Vars(data)
        machine = type('M', (), {'var_manager': v})()
        c.printer = type('P', (), {'lookup_object': lambda self, n, d=None: machine})()
        c._seed_tubes()
        return v.data

    def test_nothing_saved_gets_the_default(self):
        d = self.run_seed({})
        self.assertEqual(d['mmu_ifs_bowden_lengths'], [600.] * 4)
        self.assertEqual(d['mmu_ifs_bowden_home'], 'none')

    def test_uncalibrated_gets_the_default(self):
        d = self.run_seed({'mmu_ifs_bowden_lengths': [-1, -1, -1, -1]})
        self.assertEqual(d['mmu_ifs_bowden_lengths'], [600.] * 4)

    def test_measured_lengths_are_kept(self):
        d = self.run_seed({'mmu_ifs_bowden_lengths': [612.3, -1, 598.0, 601.0],
                           'mmu_ifs_bowden_home': 'none'})
        self.assertEqual(d['mmu_ifs_bowden_lengths'], [612.3, -1, 598.0, 601.0])
