# PRINT_START loads the first tool through Happy Hare; PRINT_END can unload the last one.
#
# Kiln OS's PRINT_START loads TOOL= through its own IFS driver, which this plugin turns off,
# so with Happy Hare that step never runs. This moves Kiln's PRINT_START to _KILN_PRINT_START
# and puts a PRINT_START in front of it that runs `macro` (default _MMU_PRINT_START) with the
# same parameters; that macro loads the tool and then runs _KILN_PRINT_START. PRINT_END is
# wrapped the same way: Kiln's moves to _KILN_PRINT_END, and `end_macro` (default
# _MMU_PRINT_END) runs in front of it. Kiln's [gcode_macro PRINT_START] and PRINT_END objects
# and their variables stay where they are. (A second [gcode_macro PRINT_START] section with
# rename_existing can't do this: Klipper merges sections of the same name.)
#
#   [hh_print_start]
#   macro: _MMU_PRINT_START
#   end_macro: _MMU_PRINT_END
#
# This file may be distributed under the terms of the GNU GPLv3 license.


class HhPrintStart:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.macro = config.get('macro', '_MMU_PRINT_START')
        self.end_macro = config.get('end_macro', '_MMU_PRINT_END')
        self.printer.register_event_handler('klippy:connect', self._connect)

    def _wrap(self, name, macro, desc_kiln, desc):
        kiln = self.gcode.register_command(name, None)
        if kiln is None:
            raise self.printer.config_error("[hh_print_start] there is no %s to wrap" % (name,))
        self.gcode.register_command('_KILN_' + name, kiln, desc=desc_kiln)

        def cmd(gcmd):
            self.gcode.run_script_from_command(
                "%s %s" % (macro, gcmd.get_raw_command_parameters()))
        self.gcode.register_command(name, cmd, desc=desc)

    def _connect(self):
        self._wrap('PRINT_START', self.macro,
                   "Kiln OS's print start (home, heat, purge, brush, mesh)",
                   "Load TOOL= with Happy Hare, then Kiln OS's print start")
        if self.end_macro:
            self._wrap('PRINT_END', self.end_macro,
                       "Kiln OS's print end (retract, lift, park, heaters off)",
                       "Unload the IFS if IFS_SET UNLOAD_AT_END=1, then Kiln OS's print end")


def load_config(config):
    return HhPrintStart(config)
