# PRINT_END with IFS_SET UNLOAD_AT_END: extras/hh_print_start.py wraps Kiln's
# PRINT_START and PRINT_END, and the _MMU_PRINT_END and IFS_SET macros (rendered
# as Klipper renders them) decide what runs.
import configparser
import importlib.util
import os
import unittest

HERE = os.path.dirname(__file__)
spec = importlib.util.spec_from_file_location(
    "hh_print_start", os.path.join(HERE, '..', 'plugin', 'extras', 'hh_print_start.py'))
hps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hps)

try:
    import jinja2
except ImportError:
    jinja2 = None


class Gcode:
    def __init__(self, names):
        self.commands = dict((n, (lambda gcmd, n=n: self.ran.append(n))) for n in names)
        self.ran = []
        self.scripts = []

    def register_command(self, name, func, desc=None):
        old = self.commands.pop(name, None)
        if func is not None:
            self.commands[name] = func
        return old

    def run_script_from_command(self, script):
        self.scripts.append(script)


class Config:
    def __init__(self, printer, **opts):
        self.printer, self.opts = printer, opts

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return self.opts.get(name, default)


class Printer:
    def __init__(self, gcode):
        self.gcode = gcode
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return self.gcode if name == 'gcode' else default

    def register_event_handler(self, event, cb):
        self.handlers[event] = cb

    def config_error(self, msg):
        return Exception(msg)


class Gcmd:
    def __init__(self, raw):
        self.raw = raw

    def get_raw_command_parameters(self):
        return self.raw


def connect(names=('PRINT_START', 'PRINT_END'), **opts):
    gcode = Gcode(names)
    printer = Printer(gcode)
    hps.load_config(Config(printer, **opts))
    printer.handlers['klippy:connect']()
    return gcode


class WrapTest(unittest.TestCase):
    def test_both_are_wrapped_and_kilns_are_renamed(self):
        g = connect()
        g.commands['_KILN_PRINT_END'](None)
        self.assertEqual(g.ran, ['PRINT_END'])
        g.commands['PRINT_END'](Gcmd(' A=1'))
        g.commands['PRINT_START'](Gcmd(' TOOL=2'))
        self.assertEqual(g.scripts, ['_MMU_PRINT_END  A=1', '_MMU_PRINT_START  TOOL=2'])

    def test_no_print_end_to_wrap_is_a_config_error(self):
        with self.assertRaisesRegex(Exception, 'no PRINT_END'):
            connect(names=('PRINT_START',))

    def test_an_empty_end_macro_leaves_print_end_alone(self):
        g = connect(end_macro='')
        self.assertNotIn('_KILN_PRINT_END', g.commands)
        g.commands['PRINT_END'](None)
        self.assertEqual(g.ran, ['PRINT_END'])


class RaiseError(Exception):
    pass


@unittest.skipUnless(jinja2, "jinja2 not installed")
class MacroTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cp = configparser.RawConfigParser(strict=False)
        cp.read(os.path.join(HERE, '..', 'plugin', 'mmu-flashforge-ifs.cfg'))
        env = jinja2.Environment('{%', '%}', '{', '}', extensions=['jinja2.ext.do'])
        cls.tpl = dict((n, env.from_string(cp.get('gcode_macro ' + n, 'gcode')))
                       for n in ('_MMU_PRINT_END', 'IFS_SET'))

    def render(self, name, params=None, raw='', variables=None, pos=10, homed='xyz',
               enabled=True):
        self.info = []

        def error(msg):
            raise RaiseError(msg)

        def respond(msg):       # as Klipper's: renders as nothing
            self.info.append(msg)
            return ''
        printer = {'save_variables': {'variables': variables or {}},
                   'mmu': {'enabled': enabled, 'filament_pos': pos},
                   'toolhead': {'homed_axes': homed}}
        out = self.tpl[name].render(printer=printer, params=params or {}, rawparams=raw,
                                    action_raise_error=error,
                                    action_respond_info=respond)
        return [l.strip() for l in out.splitlines() if l.strip()]

    def test_off_by_default(self):
        self.assertEqual(self.render('_MMU_PRINT_END', raw='A=1'), ['_KILN_PRINT_END A=1'])

    def test_on_unloads_first(self):
        self.assertEqual(self.render('_MMU_PRINT_END', variables={'ifs_unload_at_end': 1}),
                         ['MMU_UNLOAD RESTORE=0', '_KILN_PRINT_END'])

    def test_on_but_nothing_to_unload(self):
        on = {'ifs_unload_at_end': 1}
        for kw in (dict(pos=0), dict(homed='xy'), dict(enabled=False)):
            self.assertEqual(self.render('_MMU_PRINT_END', variables=on, **kw),
                             ['_KILN_PRINT_END'], kw)

    def test_set_saves_the_setting(self):
        self.assertEqual(self.render('IFS_SET', {'UNLOAD_AT_END': '1'}),
                         ['SAVE_VARIABLE VARIABLE=ifs_unload_at_end VALUE=1'])
        self.assertIn('UNLOAD_AT_END=1', self.info[0])

    def test_set_without_parameters_shows_the_setting(self):
        self.assertEqual(self.render('IFS_SET', variables={'ifs_unload_at_end': 1}), [])
        self.assertEqual(self.info, ['IFS_SET: UNLOAD_AT_END=1'])

    def test_set_refuses_bad_values_and_unknown_settings(self):
        with self.assertRaisesRegex(RaiseError, '0 or 1'):
            self.render('IFS_SET', {'UNLOAD_AT_END': 'yes'})
        with self.assertRaisesRegex(RaiseError, 'unknown setting FOO'):
            self.render('IFS_SET', {'FOO': '1'})


if __name__ == '__main__':
    unittest.main()
