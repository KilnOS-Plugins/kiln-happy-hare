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

def run(v, length=100., shape='sine', noise=0.002, ecc=0.0, accel=100., dt=0.02, t0=None, seed=1):
    rnd = random.Random(seed); t = 0.; samples = []
    tacc = v/accel; T = length/v + tacc
    pos0 = rnd.uniform(0, 10.53) if t0 is None else t0
    while t < T + 0.5:
        if t < tacc: p = 0.5*accel*t*t
        elif t < T - tacc: p = 0.5*accel*tacc**2 + v*(t - tacc)
        elif t < T: tt = T - t; p = length - 0.5*accel*tt*tt
        else: p = length
        # eccentric wheel: the angle runs ahead/behind within each turn
        wp = p + ecc*math.sin(2*math.pi*(p+pos0)/10.53)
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
