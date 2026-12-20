# happy-hare

[Happy Hare](https://github.com/moggieuk/Happy-Hare) v4 for the Flashforge
AD5X IFS on Kiln OS, in place of Kiln's own `[ifs]` driver.

- **Parking at the toolhead:** a tool change parks the strand just above the
  4-to-1 combiner instead of pulling back the whole bowden.
- **Synced feeding:** the IFS gear runs with the extruder while printing.
- **Clog detection:** each slot's stall sensor (a magnet wheel the filament
  turns) is its own Happy Hare encoder, read to about 0.3 mm, so FlowGuard
  sees a strand that stops. The readings are graphed as `ifs_spool1_stall` ...
  `ifs_spool4_stall`.
- **Insert and go:** a spool pushed into a free slot is fed up to the toolhead
  and parked above the combiner. It stops at the toolhead's filament sensor,
  or, with another slot loaded, where its wheel shows it has met that strand.
- **First tool before levelling:** `PRINT_START ... TOOL=<n>` loads that slot
  first, so Kiln OS's purge, brush and mesh use the right filament.
- **AD5X purge box:** every tool change, also in a print: purge, cooling
  dwell, box-edge scrape and brush.
- **Hand release:** after an unload the selector cam moves off the slot, so a
  strand can be pulled out by hand. `IFS_RELEASE` (or `MMU_RELEASE`) does the
  same at any time; the cam grips again before the IFS moves filament.
- **Eject all:** `IFS_EJECT_ALL` unloads the toolhead and pulls every slot's
  strand back past the gear, loose in its inlet, to replace all four spools.
- **Unload at the end of a print:** `IFS_SET UNLOAD_AT_END=1` makes
  `PRINT_END` cut the strand and park it above the combiner before Kiln OS's
  end. Off by default: the last tool stays loaded for the next print.
  `IFS_SET` alone shows the setting.
- **No heating to unload:** the toolhead cutter cuts cold filament, and the cut
  strand comes out with the IFS and extruder together. Only loading heats.
- **Kiln names:** `T0`-`T3`, `IFS_LOAD`, `IFS_UNLOAD`, `IFS_SWAP`,
  `IFS_SELECT` and `IFS_RELEASE` run the Happy Hare commands.

## Needs

- Kiln OS with plugin API 1.5 (`owns_ifs`, packages in `extras/`).
- The IFS on Klipper firmware (Settings > Devices > IFS firmware, or
  `ad5x-mcu flash-ifs`). `ENABLE_PLUGIN` refuses the plugin unless the IFS
  answered as Klipper at this boot.
- Not the `afc` plugin (afc-kiln) at the same time: AFC hands its loads,
  unloads and swaps to Kiln's IFS driver, which this plugin turns off.
  Kiln OS skips whichever of the two comes later in `plugins.cfg`, with a
  warning.

## Install

```
cd /data/ad5x/plugins
su klipper -s /bin/sh -c 'git clone -b release https://github.com/KilnOS-Plugins/kiln-happy-hare.git happy-hare'
```

then `ENABLE_PLUGIN NAME=happy-hare` (or the switch under Settings > Plugins).
Fluidd lists it under updates afterwards; after an update, `RESTART` Klipper
(Kiln OS's Moonraker can't restart it for you).
`DISABLE_PLUGIN NAME=happy-hare` goes back to Kiln's IFS driver.

Keep Kiln's `[save_variables]` file (`variables.cfg`): don't change its
`filename`. Happy Hare saves its calibration there too. Its messages name
`mmu_vars.cfg`, Happy Hare's usual file, but on Kiln OS the values go to
`variables.cfg`.

## Slicer

Start G-code (OrcaSlicer):

```
PRINT_START BED=[bed_temperature_initial_layer_single] EXTRUDER=[nozzle_temperature_initial_layer] TOOL=[initial_tool]
```

Filament change G-code: `T[next_extruder]`. End G-code: `PRINT_END` (with
`IFS_SET UNLOAD_AT_END=1` it also parks the strand above the combiner).

## Troubleshooting

Happy Hare counts gates from 0: gate 0 is slot 1, gate 3 is slot 4.

**`Calibration steps are not complete for MMU ifs`**, and nothing loads (or
`IFS_CALIBRATE` stops at `Loading slot 1 didn't complete`).
Happy Hare refuses to load until it has saved calibration values, and plugin
versions before v4.2.0.1 don't tell it that `IFS_CALIBRATE` replaces those
steps. Update the plugin, `RESTART`, then run `IFS_CALIBRATE`.

**`... not found in mmu_vars.cfg. Probably not calibrated yet`**.
Happy Hare hasn't saved that value yet; `IFS_CALIBRATE` saves it. On Kiln
OS Happy Hare saves into Kiln's `variables.cfg`, whatever the message says:
don't point `[save_variables]` at `mmu_vars.cfg`. That moves Kiln's own saved
values (Z offset, bed center, Z mode, IFS state) to the new file, and Kiln
then seems to have forgotten them. If you changed it, set `filename` back to
Kiln's `variables.cfg` and restart Klipper.

**`Happy Hare isn't calibrated for this IFS yet: run IFS_CALIBRATE`**.
A reminder at each Klipper start until `IFS_CALIBRATE` has run once. Without
it the IFS feeds a few percent more than the extruder uses while printing.
Set each slot's material first: the nozzle heats to its temperature.

**`Gate N: the encoder saw no movement after feeding ...mm`**.
The gear fed, but the slot's stall wheel didn't turn: the strand isn't
gripped. Push it into the slot's inlet until the IFS takes it, and check that
the spool turns freely. The wheel's reading is graphed as `ifs_spoolN_stall`
in Fluidd: it swings while the strand moves.

**`No filament detected at the entry sensor of gate N`**.
The slot's inlet sensor sees no filament. Push the strand into the inlet
until the slot shows as loaded, then try again.

**Asking for help** (in the Kiln OS Discord's #happy-hare or an issue here):
the exact error, what you were doing, the output of `IFS_CHECK` (versions,
calibration and each slot in one report), and `klippy.log` and `mmu.log` from
Fluidd > Logs, taken right after the problem.

## Limits

- **The encoders are read on the host:** their counts arrive up to about
  0.2 s after the movement. They are for FlowGuard and for seeing a strand
  stop: `encoder_move_validation` is off, and homing uses the toolhead
  sensor, not the encoders.

What changed in each release: [CHANGELOG.md](../CHANGELOG.md).

`BUILD` says which Happy Hare this was built from.
