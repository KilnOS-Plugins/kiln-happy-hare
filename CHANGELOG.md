# Changelog

What changed for people using the plugin. A release's notes on GitHub come from its section here:
`## vX.Y.Z.N (date)`.

## v4.2.0.8 (2026-12-27)

- **When a spool runs out, the print goes on until the toolhead is empty.** It used to pause as soon as
  the slot's inlet read empty, with about 60 cm still in the tube, and then neither a load ("Filament is
  loaded") nor `RESUME` (a "clog/tangle" 20 mm later) got the new spool in. Now push the new filament
  into the slot while the print goes on. When the toolhead runs dry the print pauses, the IFS feeds the
  new filament to the nozzle, and the print resumes by itself. With no new spool in the slot it waits
  for one. Prints that use several slots still pause at the inlet, since a tool change needs the old
  strand in the slot's gear; there `RESUME` first feeds the new filament in behind the old, and the small gap between the two
  doesn't pause the print again when it reaches the toolhead. New:
  `IFS_FEED` does that without resuming.
- **The IFS doesn't move until it is homed, and the homing is checked.** After each start the selector
  homes, then turns once round to see that its home position comes back at the right place. Without
  that the gear and the selector refuse to move, and a print doesn't start. New: `IFS_HOME` homes with
  filament loaded, which Happy Hare's `MMU_HOME` refuses. It now homes 15 s after Klipper starts instead
  of 2.5: right at the start the screens' first requests could stall Klipper in the middle of it
  ("Timer too close").
- **A print stops when another slot's filament moves.** Every slot's wheel is watched during a print. If
  one that isn't printing moves 1 mm in all, the print pauses and the screen names the slot. On one
  printer the wrong slot's strand had been pushed into the 4-to-1 and jammed the printing one.
- **`IFS_RECOVER`: every slot's filament back to a known position.** For when a load or unload has
  failed, a strand was moved by hand, or the saved positions are wrong. It homes the selector, checks
  on each slot's wheel that the gear really moves its filament, empties the toolhead, clears the
  4-to-1 and parks the slots one by one off the toolhead sensor. Cold, unless `HEAT=1` lets it heat to
  free a stuck strand. It ends with a line for each slot, and names what needs a hand.
- **An error when a parked slot's filament moves without the IFS moving it.** Each slot's hall wheel
  is watched whether or not the slot is selected. Pull on a parked strand and the console and the
  screen say so: "Slot 2 (T1): its filament moved about 40 mm back without the IFS moving it. It isn't
  at its parked position any more." It says which way when that can be told: one hall sensor only shows
  a direction against the last gear move, and not when the wheel stands at the top or bottom of its
  wave. `IFS_RECOVER` watches all four wheels too, and parks a strand again that moved while the others
  were done.
- **Filament errors on the screen say what happened and what to do.** "Slot 1 (T0): the filament
  didn't feed in. Push it into the slot until the rollers pull it" instead of "Gate 0: the encoder saw
  no movement after feeding 57.7mm". Happy Hare's own wording stays in `mmu.log`.
- **A print no longer starts with the wrong filament.** When `PRINT_START`'s first load failed, Happy
  Hare reported it, but the start went on: heating, probing and printing with whatever was in the
  nozzle. It now stops there.

## v4.2.0.7 (2026-12-27)

- **`IFS_LOAD` loads the slot you ask for.** `IFS_LOAD CHANNEL=3` loaded whichever slot was selected at
  the time, which could be another color. It now takes `CHANNEL=` or `SLOT=` (1-4), unloads another slot
  first, and refuses anything that isn't a slot. Without either it loads the selected slot.

## v4.2.0.6 (2026-12-20)

- **Not together with AFC.** The plugin now lists the `afc` plugin (afc-kiln) as a conflict. AFC
  has Kiln's IFS driver do its loads, unloads and swaps, and this plugin turns that driver off, so
  with both on AFC's `IFS_SWAP` ran Happy Hare's tool change instead. Kiln OS now skips whichever
  of the two comes later in `plugins.cfg` and says why at Klipper start; `DISABLE_PLUGIN` the one
  you don't use.

## v4.2.0.5 (2026-12-18)

- **Starts on Kiln OS v1.3.** Kiln OS v1.3 carries Klipper v0.14, whose `cartesian_stepper_alloc`
  takes three coefficients instead of an axis letter, so Happy Hare stopped Klipper at start
  ("Internal error during connect: ... expects 3 arguments, got 1"). Happy Hare now tries the old
  call and falls back to the new one (upstream's fix, moggieuk/Happy-Hare#1662), so the plugin
  runs on v1.2 and v1.3 alike. Tested on an AD5X with v1.3.0-rc7.
- **Gentler moves at the purge box and the cutter, as Kiln OS v1.2.2.** Kiln OS v1.2.2 moves at
  the purge box at 5000 mm/s² at most (`_KILN_BOX_MOTION`), after layer shifts were reported after
  colour changes: the box is a mm or two from the end of Y's travel. The plugin's own moves there
  now do the same on Kiln OS v1.2.2 and later: the way into the box, the cut (out of the box to the
  cutter and back) and the way out of the box after a tool change. The print's limits come back
  after them, and the head still returns exactly where the print stopped. On older Kiln OS they
  run as before.
- **No sideways move inside the purge box.** The plugin's moves change X only outside the box
  (at Y 220 plus the box's offset or less) and enter it along Y. A tool change while Kiln's pause
  parked the head in the box goes back to that spot the same way; before, the head went
  diagonally from the brush into the box.
- **The purge box spot from Kiln OS.** The cut went back to the box at unit.cfg's offset and
  missed a box moved with `TRASH_OFFSET`. It now uses Kiln's spot (`_PURGE_BOX_POS`), which from
  v1.2.2 is also kept 1 mm or more inside Y's travel.

## v4.2.0.4 (2026-12-08)

- **No more extruder skipping at the end of a tool change's load.** The cutter leaves about 42 mm
  of the previous strand in the hotend. Happy Hare didn't know about it, so each load pushed it out
  through the nozzle at load speed (15 mm/s, about 36 mm3/s), and the extruder skipped (a ticking
  sound at the end of the load). The cutter now tells Happy Hare where it cut: the load stops 10 mm
  short of that piece, and the purge pushes the gap and the piece out at purge speed (5 mm/s) before
  its usual 40 mm. A tool change's purge is now about 92 mm instead of 40, and the load is that
  much shorter.

## v4.2.0.3 (2026-12-08)

- **Unload at the end of a print, if you want it.** `IFS_SET UNLOAD_AT_END=1` makes `PRINT_END` cut
  the strand and park it above the combiner, then run Kiln OS's end (retract, lift, park, heaters
  off). It is saved in `variables.cfg`; `IFS_SET UNLOAD_AT_END=0` turns it off again, and `IFS_SET`
  alone shows it. Off by default, as before: the last tool stays loaded, so a next print with the
  same tool starts without a load. `IFS_CHECK` shows the setting.

## v4.2.0.2 (2026-12-06)

- **`IFS_EJECT_ALL` ejects the loaded slot too.** It unloaded the slot loaded at the toolhead but
  left its strand parked above the combiner; only the other slots went back to their inlets. It now
  unloads that slot and pulls it back to its inlet first, then ejects the others.

## v4.2.0.1 (2026-12-05)

**Happy Hare 4.2.0.** The plugin moves from Happy Hare v4.1.0 to v4.2.0 (upstream's release notes:
[moggieuk/Happy-Hare](https://github.com/moggieuk/Happy-Hare/releases)), with the AD5X IFS changes carried over.

- **Unloading doesn't heat the nozzle.** The toolhead cutter cuts cold filament, and the cut strand
  comes out with the IFS and the extruder pulling together. After a cut on a cold nozzle, Happy Hare
  pulls back 15 mm and checks the slot's wheel: if the strand moved, it unloads without heating; if not,
  it heats and unloads as before. Loading still heats, for the purge.
- **The IFS lets go after an unload.** The selector cam moves half a slot off the slot it unloaded, so
  the strand can be pulled out by hand, and grips again before the IFS next moves filament.
  `IFS_RELEASE` (or `MMU_RELEASE`) releases it at any time.
- **`IFS_EJECT_ALL`** unloads the toolhead and pulls every slot's strand back past the gear, loose in its
  inlet, to replace all four spools.
- **IFS calibration: `IFS_CALIBRATE`.** Each slot's gear is matched to the extruder, so synced
  printing no longer feeds 5-7 % more filament than the extruder uses. For each slot with filament:
  the nozzle heats to the slot's material temperature, the extruder alone pushes 200 mm through the
  nozzle while the slot's wheel is timed, then the gear alone pushes the cut strand 200 mm three
  times; the speed ratio corrects the slot's rotation distance. A synced check ends the run. Each
  result comes with its error (about +/-0.5 %; a run outside +/-0.8 % is refused and nothing is
  saved). Until it has run once, each Klipper start reminds you. A slot needs its material set first
  (the screen asks). `IFS_CALIBRATE SLOTS=0,2` calibrates some slots; `BOWDEN=1` also runs Happy
  Hare's tube measurement, off by default (it feeds from the gate, but an IFS strand parks near the
  toolhead).
- **A calibration screen** (HelixScreen): the IFS at work, animated, one line of status with an info
  button for the details, each slot's saved correction, rotation distance and tube length. Start
  it from its home-screen tile or a filament slot's menu ("Calibrate slot"). It needs a Kiln OS
  with HelixScreen plugins (plugin API 1.14, coming); without it, run `IFS_CALIBRATE` from the
  console or the prompt Klipper shows.
- **Sane defaults before calibrating.** The gear's rotation distance is 4.774 (the average of
  calibrated slots; 4.5 fed 5-7 % too much), and a slot without a measured tube gets 600 mm, on
  the short side of the AD5X's tubes. A saved value is never overwritten.
- **A fresh install loads.** Happy Hare refused to load until its own gear and encoder calibration
  had run, so on a fresh install nothing loaded and `IFS_CALIBRATE` stopped at its first load
  (`Loading slot 1 didn't complete`). `IFS_CALIBRATE` now stands in for those steps, and Happy
  Hare's "Calibration steps are not complete" warning ends with what to run on the IFS. On a
  variables file Happy Hare has never written, Klipper no longer stops with "mmu_vars.cfg not
  found", and the selector starts at the IFS's slot positions instead of refusing to select.
- **Faster insert-and-go with another slot loaded.** A spool pushed into a free slot used to feed
  its whole tube in 5 mm steps, each waiting for the wheel: about 3.5 minutes. It now feeds in one
  move that stops when the slot's wheel stops turning: about 50 seconds.
- **Ejecting a slot keeps the loaded one loaded.** `MMU_EJECT` of a slot while another
  was loaded marked the IFS unloaded, with filament still in the extruder.
- **Insert-and-go after a start doesn't pause.** Kiln OS's toolhead sensor started switched on, so
  parking a newly inserted strand off it paused the printer. It now starts off unless a slot is
  loaded.
- **`IFS_CALIBRATE` says why it stopped.** When Happy Hare refuses a step without pausing, the
  failure carries Happy Hare's own message instead of an internal state, and a calibration Happy
  Hare would refuse doesn't start (or heat the nozzle).
- **`IFS_CHECK`** prints one report: plugin, Happy Hare and IFS firmware versions, whether Happy
  Hare will load, when `IFS_CALIBRATE` last ran, and each slot's inlet, material, gear, tube and
  wheel reading, with any problem found. It only reads. Paste it when asking for help.
- **Troubleshooting** in the README: the common errors, what they mean and what to do.
- **A tube length per slot.** The four tubes are cut separately, so each slot keeps its own length.
- **Each IFS slot has its own encoder.** The four stall wheels (a Hall sensor on a magnet wheel the
  filament turns) used to be one encoder that switched wheels with the selected slot. Each is now its
  own encoder, `ifs_encoder_0` … `ifs_encoder_3`, with its own count and calibration. A slot change
  can no longer lose a pulse, and FlowGuard moves to the new slot's wheel with the tool change.
- **Finer encoder readings.** Between pulses, each wheel now reports where in its turn the filament is
  (`analog_interpolate`). It reads about 0.3 mm instead of 5.3 mm, the same in both directions and at
  any speed. Standing still adds nothing.
- **A spool you insert is fed in by itself, stopping at the toolhead.** Push filament into a free slot
  and the IFS feeds it up to the toolhead and parks it just above the 4-to-1 combiner, ready for its
  first tool change:
  - With nothing loaded, it stops when the toolhead's filament sensor sees it.
  - With another slot loaded, it stops when the slot's wheel shows the strand has met the occupied
    combiner.
  - It never stops at a fixed feed length.
  - A strand that is already at the stop isn't fed on. Pulling a strand out clears its "parked" state.
- **The first tool loads before the bed is levelled.** `PRINT_START ... TOOL=<n>` now loads that slot
  with Happy Hare first, then runs Kiln OS's print start, so the purge, brush and mesh use the right
  filament. Before, the print start purged whatever was loaded and the first tool only loaded at the
  file's first `T<n>`. Slicer start G-code (OrcaSlicer):

  ```
  PRINT_START BED=[bed_temperature_initial_layer_single] EXTRUDER=[nozzle_temperature_initial_layer] TOOL=[initial_tool]
  ```

  `START_PRINT` (zMod style) goes through it too.
- **Every tool change purges, wipes and brushes at the purge box, also in a print.** Before, a tool
  change in a print left purging to the slicer and went from the load straight back to the part.
  The slicer's own purge (prime tower) still runs as well; you can make it smaller.
- Fixes:
  - **Taking a spool out of a slot that isn't printing no longer pauses the print.** The slots'
    sensors are Klipper filament sensors too, and Klipper paused on any of them going empty. Happy
    Hare handles them: a runout of the slot in use still pauses (or swaps to the next spool),
    any other slot is only marked empty.
  - **The IFS gear no longer runs at full current while printing.** Synced to the extruder it now
    runs at half its run current (`sync_gear_current: 50`, Happy Hare's default), not 100%.
  - A slot parked above the toolhead stays parked after a recovery, instead of being pulled back the
    whole bowden.
  - **A parked strand that was pulled back is fed on, not given up on.** If a slot's filament was
    pulled back by hand since it was parked, its next tool change or preload doesn't stop 125 mm
    short of the toolhead with an error: while that slot's wheel shows the strand moving, it keeps
    feeding until the toolhead sensor (or the combiner) stops it, up to the slot's whole tube.
  - **A spool pulled out during a print and put back is fed the whole way in.** Pulling it cleared
    the slot, but the slot still counted as parked, so the new strand was only fed 195 mm.
  - **`MMU_CALIBRATE_ENCODER` is safe on a parked slot.** It feeds forward first, and a parked strand
    has no room for that above the combiner. It now pulls the strand back first, calibrates over
    200 mm (at most what keeps the strand in the wheel), and returns it to its park. With the
    tool loaded it refuses: unload first.
  - **A cold cut is checked again after a restart.** After a Klipper restart (or with the cam
    released after the cut), the unload pulled with the extruder alone against a cam that could
    still hold the strand, skipped the cold-cut check and heated to the slot's default 200 C. It now
    grips first and pulls with gear and extruder together.
  - **Calibrating one slot no longer shrinks every slot's tube length.** Saving a slot's gear
    rotation distance rescaled the shared tube length by that slot's change; four slots in a row
    took 580 mm to 458 mm.
  - Happy Hare's error, auto-home and post-preload macros are defined, so an MMU error no longer
    also logs `Unknown command:"_MMU_ERROR"`.
  - mmu.log no longer writes every line twice after a Klipper restart.

**After updating:** the four new encoders start with the old shared calibration: the plugin copies it
(`mmu_ifs_encoder_encoder_resolution`, and the clog detection length) to each slot's encoder at the
first start, once, and never over a slot's own value. The wheels are the same part, so that is
enough. For a slot's own value: unload the tool (`MMU_UNLOAD`), select the slot
(`MMU_SELECT GATE=n`) and run `MMU_CALIBRATE_ENCODER`.

**Then:** run the IFS calibration once (Klipper reminds you at start-up).

Tested on Kiln OS v1.0.0 and v1.2.0-rc4.

## v4.1.0.5

Happy Hare v4.1.0 for the AD5X IFS (`v4.1.0-kiln.3`).
