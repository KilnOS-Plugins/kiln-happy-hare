# The piece of the last strand the cutter leaves in the hotend: _MMU_FORM_TIP reports
# it to Happy Hare (output_park_pos), _MMU_PRE_LOAD notes it before a load, and
# _MMU_PURGE pushes it out before its own length. Rendered as Klipper renders them.
import configparser
import os
import unittest

try:
    import jinja2
except ImportError:
    jinja2 = None

CFG = os.path.join(os.path.dirname(__file__), '..', 'plugin', 'mmu-flashforge-ifs.cfg')


@unittest.skipUnless(jinja2, "jinja2 not installed")
class CutPieceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cp = configparser.RawConfigParser(strict=False)
        cls.cp.read(CFG)
        cls.env = jinja2.Environment('{%', '%}', '{', '}', extensions=['jinja2.ext.do'])

    def variables(self, macro):
        sec = 'gcode_macro ' + macro
        return dict((k[len('variable_'):], v) for k, v in self.cp.items(sec)
                    if k.startswith('variable_'))

    def render(self, macro, printer, params=None, **variables):
        v = self.variables(macro)
        v.update(variables)
        v = dict((k, float(x) if isinstance(x, str) and x.replace('.', '', 1).lstrip('-').isdigit()
                  else x) for k, x in v.items())
        tpl = self.env.from_string(self.cp.get('gcode_macro ' + macro, 'gcode'))
        out = tpl.render(printer=printer, params=params or {}, rawparams='', **v)
        return [l.strip() for l in out.splitlines() if l.strip()]

    def printer(self, can_extrude=True, remaining=0.):
        return {'toolhead': {'homed_axes': 'xyz'},
                'extruder': {'can_extrude': can_extrude},
                'gcode_macro _AD5X_UNIT': {'cut_x_offset': 0., 'cut_y_offset': 0.,
                                           'x_offset': 0., 'y_offset': 0.},
                'mmu': {'extruder_filament_remaining': remaining},
                'fan_generic fanM106': {'speed': 0.}}

    def park_pos(self, lines):
        return [l for l in lines if 'output_park_pos' in l]

    def test_the_cut_reports_the_piece_and_the_pull_back(self):
        # 42 mm cut height + 10 mm stop short + the 5 mm pull back while hot
        self.assertEqual(self.park_pos(self.render('_MMU_FORM_TIP', self.printer())),
                         ['SET_GCODE_VARIABLE MACRO=_MMU_FORM_TIP VARIABLE=output_park_pos VALUE=57.0'])

    def test_a_cold_cut_has_no_pull_back(self):
        self.assertEqual(self.park_pos(self.render('_MMU_FORM_TIP', self.printer(can_extrude=False))),
                         ['SET_GCODE_VARIABLE MACRO=_MMU_FORM_TIP VARIABLE=output_park_pos VALUE=52.0'])

    def test_tip_forming_leaves_it_to_happy_hare(self):
        self.assertEqual(self.park_pos(self.render('_MMU_FORM_TIP', self.printer(), use_cutter=0)),
                         ['SET_GCODE_VARIABLE MACRO=_MMU_FORM_TIP VARIABLE=output_park_pos VALUE=-1'])

    def test_pre_load_notes_the_piece(self):
        self.assertIn('SET_GCODE_VARIABLE MACRO=_MMU_PURGE VARIABLE=cut_piece VALUE=52.0',
                      self.render('_MMU_PRE_LOAD', self.printer(remaining=52.)))

    def test_the_purge_pushes_the_piece_out_first_then_forgets_it(self):
        lines = self.render('_MMU_PURGE', self.printer(), cut_piece=52.)
        self.assertIn('G1 E92.0 F300', lines)
        self.assertIn('SET_GCODE_VARIABLE MACRO=_MMU_PURGE VARIABLE=cut_piece VALUE=0', lines)

    def test_without_a_piece_the_purge_is_unchanged(self):
        self.assertIn('G1 E40.0 F300', self.render('_MMU_PURGE', self.printer()))


if __name__ == '__main__':
    unittest.main()
