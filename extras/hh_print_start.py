# PRINT_START loads the first tool through Happy Hare; PRINT_END can unload the last one.
#
# Kiln OS's PRINT_START loads TOOL= through its own IFS driver, which this plugin turns off,
# so with Happy Hare that step never runs. This moves Kiln's PRINT_START to _KILN_PRINT_START
# and puts a PRINT_START in front of it that runs `macro` (default _MMU_PRINT_START) with the
# same parameters; that macro loads the tool and then runs _KILN_PRINT_START. PRINT_END is
# wrapped the same way: Kiln's moves to _KILN_PRINT_END, and `end_macro` (default
# _MMU_PRINT_END) runs in front of it. Kiln's [gcode_macro PRINT_START] and PRINT_END objects
# and their variables stay where they are. Between the load and Kiln's start the macro runs
# _MMU_START_CHECK TOOL=, which stops the start when that tool isn't loaded: Happy Hare reports a
# failed load and pauses, but doesn't raise, and the start went on with the wrong filament. (A second [gcode_macro PRINT_START] section with
# rename_existing can't do this: Klipper merges sections of the same name.)
#
#   [hh_print_start]
#   macro: _MMU_PRINT_START
#   end_macro: _MMU_PRINT_END
#
# This file may be distributed under the terms of the GNU GPLv3 license.


FILAMENT_POS_LOADED = 10     # Happy Hare's (extras/mmu/mmu_constants.py)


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
        self.gcode.register_command('_MMU_START_CHECK', self.cmd_check,
                                    desc="Stop the print start when TOOL= isn't loaded")
        if self.end_macro:
            self._wrap('PRINT_END', self.end_macro,
                       "Kiln OS's print end (retract, lift, park, heaters off)",
                       "Unload the IFS if IFS_SET UNLOAD_AT_END=1, then Kiln OS's print end")

    def cmd_check(self, gcmd):
        tool = gcmd.get_int('TOOL')
        mmu = self.printer.lookup_object('mmu', None)
        if mmu is None or not mmu.is_enabled:
            return
        guard = self.printer.lookup_object('ifs_guard', None)
        if guard is not None:
            try:
                guard.ensure()      # homed and checked, or no print
            except guard.error as e:
                raise gcmd.error("PRINT_START: %s" % (e,))
        if mmu.tool_selected == tool and mmu.filament_pos == FILAMENT_POS_LOADED:
            return
        # Its error pauses the print (Happy Hare already has, usually); without this error the
        # start would go on heating, probing and printing
        raise gcmd.error("PRINT_START: T%d didn't load, so the print stops here. Cancel it, then"
                         " IFS_RECOVER finds and parks every slot's filament" % (tool,))


def load_config(config):
    return HhPrintStart(config)
