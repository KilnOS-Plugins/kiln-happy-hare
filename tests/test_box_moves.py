# The plugin's moves at the purge box and the cutter: a tool change (save, park, cut, purge,
# restore) through the macros, rendered as Klipper renders them when each runs, with a small
# interpreter for the moves. Kiln OS's own macros are stand-ins: _KILN_BOX_MOTION (v1.2.2 on: the
# acceleration capped at 5000, corner speed 5), _PURGE_BOX_POS's variables, _PURGE_WIPE and
# _NOZZLE_BRUSH ending outside the box as Kiln's do.
import ast
import configparser
import os
import re
import unittest

try:
    import jinja2
except ImportError:
    jinja2 = None

CFG = os.path.join(os.path.dirname(__file__), '..', 'plugin', 'mmu-flashforge-ifs.cfg')
PLUGIN = ('_MMU_TO_BOX', '_MMU_FORM_TIP', '_MMU_PARK', '_MMU_PURGE', '_MMU_SAVE_POSITION',
          '_MMU_RESTORE_POSITION')
PRINT_LIMITS = {'max_velocity': 600., 'max_accel': 10000., 'square_corner_velocity': 25.,
                'minimum_cruise_ratio': 0.75}


class Sim:
    def __init__(self, env, cp, kiln_box_motion=True, box_pos=True, y_offset=2.6, ymax=232.,
                 trash_offset=None, offset=(0., 0., 0.08)):
        self.env, self.cp = env, cp
        self.kiln = kiln_box_motion
        self.off = offset
        self.limits = dict(PRINT_LIMITS)
        self.pos = [0., 0., 0.]       # G-code coordinates
        self.saved = {}
        self.moves = []               # (macro, from xy, to xy, accel)
        self.stack = []
        self.unit = {'x_offset': 0., 'y_offset': y_offset, 'cut_x_offset': 0., 'cut_y_offset': 1.3}
        self.trash = trash_offset or {}
        self.vars = {}
        for m in PLUGIN:
            sec = 'gcode_macro ' + m
            self.vars[m] = dict((k[len('variable_'):], self.literal(v)) for k, v in self.cp.items(sec)
                                if k.startswith('variable_'))
        self.box_pos = None
        if box_pos:
            want = self.trash.get('y', y_offset)
            dy = min(want, ymax - 1. - 229) if kiln_box_motion else want
            dx = self.trash.get('x', 0.)
            self.box_pos = {'dx': dx, 'dy': dy, 'x': 52.5 + dx, 'y': 229 + dy}

    @staticmethod
    def literal(v):
        try:
            return ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return v

    def printer(self):
        th = dict(self.limits)
        th.update({'homed_axes': 'xyz', 'axis_maximum': {'z': 250.},
                   'position': {'x': self.pos[0] + self.off[0], 'y': self.pos[1] + self.off[1],
                                'z': self.pos[2] + self.off[2]}})
        p = {'toolhead': th,
             'gcode_move': {'gcode_position': dict(zip('xyz', self.pos)),
                            'position': dict(zip('xyz', [a + b for a, b in zip(self.pos, self.off)]))},
             'extruder': {'can_extrude': True},
             'save_variables': {'variables': {'trash_offset': self.trash} if self.trash else {}},
             'gcode_macro _AD5X_UNIT': self.unit,
             'mmu': {'extruder_filament_remaining': 0.},
             'fan_generic fanM106': {'speed': 0.}}
        for m in PLUGIN:
            p['gcode_macro ' + m] = self.vars[m]
        if self.box_pos:
            p['gcode_macro _PURGE_BOX_POS'] = self.box_pos
        if self.kiln:
            p['gcode_macro _KILN_BOX_MOTION'] = {'accel': 5000., 'square_corner_velocity': 5.}
        return p

    def out_y(self):
        dy = self.box_pos['dy'] if self.box_pos else self.trash.get('y', self.unit['y_offset'])
        return 220 + dy

    def run(self, script, macro='console'):
        for line in script.splitlines():
            line = line.split('#', 1)[0].strip()
            if line:
                self.cmd(line, macro)

    def cmd(self, line, macro):
        w = line.split()
        name, args = w[0].upper(), dict(a.split('=', 1) for a in w[1:] if '=' in a)
        if name in PLUGIN:
            self.stack.append(name)
            tpl = self.env.from_string(self.cp.get('gcode_macro ' + name, 'gcode'))
            v = dict(self.vars[name])
            self.run(tpl.render(printer=self.printer(), params=args, rawparams='', **v), name)
            self.stack.pop()
        elif name == '_KILN_BOX_MOTION':
            assert self.kiln, "_KILN_BOX_MOTION called on a Kiln OS without it"
            self.limits['max_accel'] = min(self.limits['max_accel'], 5000.)
            self.limits['square_corner_velocity'] = min(self.limits['square_corner_velocity'], 5.)
        elif name == 'SET_VELOCITY_LIMIT':
            for k, o in (('VELOCITY', 'max_velocity'), ('ACCEL', 'max_accel'),
                         ('SQUARE_CORNER_VELOCITY', 'square_corner_velocity'),
                         ('MINIMUM_CRUISE_RATIO', 'minimum_cruise_ratio')):
                if k in args:
                    self.limits[o] = float(args[k])
        elif name == 'SET_GCODE_VARIABLE':
            self.vars[args['MACRO']][args['VARIABLE'].lower()] = self.literal(args['VALUE'])
        elif name == 'G1':
            new = list(self.pos)
            for ax, val in re.findall(r'([XYZ])(-?[0-9.]+)', line):
                i = 'XYZ'.index(ax)
                new[i] = new[i] + float(val) if self.rel else float(val)
            self.move(new, macro)
        elif name == 'G90':
            self.rel = False
        elif name == 'G91':
            self.rel = True
        elif name == 'SAVE_GCODE_STATE':
            self.saved[args['NAME']] = (list(self.pos), self.rel)
        elif name == 'RESTORE_GCODE_STATE':
            pos, self.rel = self.saved[args['NAME']]
            if args.get('MOVE') == '1':
                self.move(list(pos), macro + '/RESTORE')
        elif name in ('_PURGE_WIPE', '_NOZZLE_BRUSH'):
            # Kiln's own: v1.2.2 on within _KILN_BOX_MOTION's limits, the caller's back after
            keep = dict(self.limits)
            if self.kiln:
                self.limits['max_accel'] = min(self.limits['max_accel'], 5000.)
            self.kiln_box(name)
            self.limits = keep
        elif name in ('M400', 'M83', 'M106', 'G4', 'G28', 'RESPOND'):
            pass
        else:
            raise AssertionError("unexpected command %r from %s" % (line, macro))

    def kiln_box(self, name):
        if name == '_PURGE_WIPE':
            # Kiln's: strokes along Y at the box X, ends at Y 220 + dy outside the box
            self.move([self.pos[0], self.out_y(), self.pos[2]], name)
        else:
            # Kiln's: out along Y, X78, into the box along Y, X strokes, out along Y
            self.move([self.pos[0], self.out_y(), self.pos[2]], name)
            self.move([78. + (self.box_pos or {'dx': 0.})['dx'], self.out_y(), self.pos[2]], name)

    rel = False

    def move(self, new, macro):
        if new[:2] != self.pos[:2]:
            self.moves.append((macro, tuple(self.pos[:2]), tuple(new[:2]), self.limits['max_accel']))
        self.pos = new

    def tool_change(self, at):
        self.pos = list(at)
        self.run("_MMU_SAVE_POSITION\n_MMU_PARK\n_MMU_FORM_TIP\n_MMU_PURGE\n_MMU_RESTORE_POSITION")


@unittest.skipUnless(jinja2, "jinja2 not installed")
class BoxMovesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cp = configparser.RawConfigParser(strict=False)
        cls.cp.read(CFG)
        cls.env = jinja2.Environment('{%', '%}', '{', '}', extensions=['jinja2.ext.do'])

    def sim(self, **kw):
        return Sim(self.env, self.cp, **kw)

    def no_x_in_box(self, s):
        for macro, a, b, _ in s.moves:
            if abs(a[0] - b[0]) > 0.01 and macro != '_NOZZLE_BRUSH':
                self.assertLessEqual(max(a[1], b[1]), s.out_y() + 1e-6,
                                     "X move inside the box column: %s %s -> %s" % (macro, a, b))

    def test_tool_change_returns_exactly_and_limits_come_back(self):
        for kiln in (True, False):
            s = self.sim(kiln_box_motion=kiln)
            s.tool_change((119.83, 83.92, 1.3))
            self.assertEqual(s.pos, [119.83, 83.92, 1.3])
            self.assertEqual(s.limits, PRINT_LIMITS)

    def test_box_and_cutter_moves_capped_on_kiln_with_box_motion(self):
        s = self.sim()
        s.tool_change((167.133, 183.63, 3.25))
        cut = [m for m in s.moves if m[0] in ('_MMU_FORM_TIP', '_MMU_TO_BOX')]
        self.assertTrue(cut)
        for macro, a, b, accel in s.moves:
            if macro in ('_MMU_FORM_TIP', '_MMU_TO_BOX') or max(a[1], b[1]) > s.out_y():
                self.assertLessEqual(accel, 5000., "%s %s -> %s at %s" % (macro, a, b, accel))
        # Back over the print at the print's limits
        self.assertEqual(s.moves[-1][3], PRINT_LIMITS['max_accel'])

    def test_older_kiln_keeps_the_print_limits(self):
        s = self.sim(kiln_box_motion=False)
        s.tool_change((167.133, 183.63, 3.25))
        self.assertTrue(all(m[3] == PRINT_LIMITS['max_accel'] for m in s.moves))

    def test_box_spot_from_purge_box_pos_held_1mm_inside_y(self):
        s = self.sim()
        s.tool_change((100., 100., 1.))
        self.assertEqual(max(max(a[1], b[1]) for _, a, b, _ in s.moves), 231.0)
        s = self.sim(trash_offset={'x': 3., 'y': -4.})
        s.tool_change((100., 100., 1.))
        self.assertIn((55.5, 225.0), [b for _, a, b, _ in s.moves])

    def test_without_purge_box_pos_trash_offset_then_unit(self):
        s = self.sim(kiln_box_motion=False, box_pos=False, trash_offset={'x': 1., 'y': -2.})
        s.pos = [100., 100., 1.]
        s.run("_MMU_TO_BOX")
        self.assertEqual(s.pos[:2], [53.5, 227.])
        s = self.sim(kiln_box_motion=False, box_pos=False)
        s.pos = [100., 100., 1.]
        s.run("_MMU_TO_BOX")
        self.assertEqual(s.pos[:2], [52.5, 231.6])

    def test_no_sideways_move_inside_the_box(self):
        for at in ((119.83, 83.92, 1.3), (200., 219., 1.), (60., 230., 6.), (52.5, 231., 6.)):
            for kiln in (True, False):
                s = self.sim(kiln_box_motion=kiln)
                s.tool_change(at)
                self.no_x_in_box(s)
                self.assertEqual(s.pos, list(at), at)

    def test_into_the_box_from_inside_its_column(self):
        s = self.sim()
        s.pos = [80., 229., 5.]
        s.run("_MMU_TO_BOX")
        self.assertEqual([(a, b) for _, a, b, _ in s.moves],
                         [((80., 229.), (80., 222.)), ((80., 222.), (52.5, 222.)),
                          ((52.5, 222.), (52.5, 231.))])
        self.assertEqual(s.limits, PRINT_LIMITS)

    def test_already_in_the_box_no_move(self):
        s = self.sim()
        s.pos = [52.5, 231., 5.]
        s.run("_MMU_TO_BOX")
        self.assertEqual(s.moves, [])


if __name__ == '__main__':
    unittest.main()
