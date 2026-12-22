# IFS_RECOVER: every strand back to a known position

`plugin/extras/ifs_recover.py`; simulated in `tests/test_ifs_recover.py`, run on an AD5X 2026-12-22 (a strand held in the head: freed cold, two slots parked, one not in its gear named; 5:30). For the AD5X IFS under this plugin (Happy Hare v4.2.0-kiln.6).

## Why: printer 1, 2026-12-22

A power-up with T0 loaded, then a print asking for T3. What happened, in order:

| Seen | Meaning |
|---|---|
| T0 loaded, selector not homed after power-up | Happy Hare refuses to home the selector with a strand loaded, and doesn't grip or release while it isn't homed. The cam stays where it was |
| Unload: extruder pulled 155 mm alone at 250 C, wheel 0 moved about 8 mm | The strand didn't follow. Up to 155 mm of the extruder's gears slipping on one spot |
| `PRINT_START` went on after the failed change | It would have printed with the wrong filament |
| After a forced home, gear moves on slots 0 and 3 turned neither wheel, 125 mm on slot 3 | The gear drove no slot. No check said so: the errors blamed the toolhead |
| T0's end was just short of the extruder's gears, and still on the toolhead sensor (found by hand) | The extruder can't pull a strand it doesn't hold, and that strand blocks the 4-to-1 for the others |
| Motors off, home again: slot 2 fed 670 mm by itself | Why the first home was bad isn't known |
| T0 pulled back by hand about 230 mm; still marked "parked" | Saved positions can be wrong, and nothing notices |
| Unload heated to 200 C for PETG | `MMU_RECOVER` with the slot unloaded had reset its material and temperature |

The common fault: each step trusted a saved position or a commanded move. The routine below trusts
only sensors.

## What can be known

Path of a strand: inlet sensor, gear, wheel, its own tube, 4-to-1, toolhead sensor (85 mm above the
nozzle), extruder gears (72 mm), cutter (42 mm), nozzle.

| Marker | Sensor | Good for |
|---|---|---|
| **H** home | selector's home switch | the cam's position, and only if a grip test agrees |
| **W** end at the wheel | the wheel stops while the gear still pulls back | any slot, whatever the others do |
| **S** end at the toolhead sensor | toolhead sensor changes | one slot at a time, the path empty |
| **P** parked | S, then 70 mm back | the target for all four: clear of the 4-to-1 (35-43 mm above S) |

- W needs the gear to still hold the strand when its end leaves the wheel. From slot 2's feed the
  wheel is roughly 40-50 mm past the gear (from 1 Hz samples: measure it properly first).
- A wheel says "moved" or "didn't move", never where the end is.

**Target:** all four slots at P, selector homed, toolhead empty, `tool -1`, and each slot's material
kept. A slot that can't get there is named, with what to do, and doesn't stop the others.

## The routine

`IFS_RECOVER [HEAT=1] [LOAD=<slot>] [SLOTS=0,1,..]`. Refused during a print. The saved loaded slot
only decides which slot is tried first. Kiln's toolhead runout sensor is switched off and every
sensor event suspended while it runs.

1. **Prove the selector and the gear.** Motors off, home with the selector's own homing (Happy
   Hare's refuses with filament loaded; on the IFS the cam only opens and closes rollers). Then each
   strand 12 mm forward and 12 mm back. One wheel that follows proves both. Another slot's wheel: the
   selector is off. No wheel at all: home once more, then stop and say the gear moves nothing, unless
   only one or two slots are filled and the toolhead sees filament (both may simply be held there).
2. **Empty the toolhead,** when its sensor sees filament. First each strand that follows its gear is
   pulled back until the sensor clears. One that stops before 130 mm only had slack in its tube: the
   head holds it. Then those that are held:
   - the gear alone, up to 40 mm;
   - cut, then gear and extruder, up to 65 mm (the blade is 43 mm below the sensor). If another
     slot's wheel turns, that is the one in the extruder: go on with it;
   - with `HEAT=1` only: hot over the purge box, 15 mm forward, up to 120 mm back.

   Every strand out and the sensor still on: a loose piece is in the head. Stop, blame no slot.
3. **Clear the 4-to-1.** Good strands go back 130 mm. A damaged one (needed heat, or the extruder's
   gears slipped more than 20 mm on it) goes all the way back, to have its end cut. A strand whose
   wheel never turned stays where it is: its end is already behind the wheel.
4. **Park each strand,** one at a time: forward in 50 mm pieces until the toolhead sensor sees it, the
   wheel following, then 70 mm back. One that stops on the way is pulled back and tried again last.
   Then any parked strand whose wheel has turned since is parked again, once.
5. **Report** each slot; tool unknown, nothing loaded, materials untouched. `LOAD=n` then loads it.

All four wheels are watched at every gear move. Another slot's wheel turning in place of the selected
one's, for 16 mm, stops the routine: the selector is off.

Every pull is watched in 8 mm pieces and ends after two that the wheel doesn't follow; the gear then
gives those 16 mm back. That is what keeps an end that has left the wheel in its gear: 16 mm is well
under the gear to wheel distance.

## Which way a wheel turned

One hall sensor reads the same for either direction, so its reading alone can't tell. What can: the
last gear move had a known direction, so it is known whether the reading rises or falls going forward
from where the wheel stands. Tested on printer 2 (2026-12-22) with 46 slow gear moves of 3 to 30 mm:
told right wherever the wheel stood more than 12 % away from the top or bottom of its wave, which was a
bit over half of the time, and not to be told at all within that. It is the direction a movement
starts in; a reversal on the way isn't seen. On printer 1 the three slots not in use read 0.0 mm while
printing.

## Knowing sooner

The routine is the repair. These keep it from being needed, most useful first:

1. **`PRINT_START` stops when its first load fails** (done: `_MMU_START_CHECK`, its own command after
   `MMU_CHANGE_TOOL`, since a template in the same macro would see the state from before).
2. **Home the selector with a strand loaded** (a unit setting, on for the IFS only), before its first
   use after power-up.
3. **Stop slipping early:** an unload whose wheel doesn't follow for 10-20 mm stops there.
4. **Grip test after each home,** on one slot. It would have caught today's bad home in 5 s.
5. **A wheel that turns while its gear is idle** means a hand moved the strand (done:
   `plugin/extras/ifs_watch.py`): a notice. The "parked" mark stays: with it Happy Hare looks for the
   strand further back; without it, it would feed the tube's length blind.
6. **`MMU_RECOVER` keeps the materials.**
7. An unload or load error offers a **Recover** button that runs `IFS_RECOVER`.

## To measure first

| What | How | Why |
|---|---|---|
| Gear to wheel distance, all slots | fresh strand, wheel sampled fast | W must not let go of the strand |
| Wheel latency | `report_latency()` at 15 mm/s | how far a stop overruns |
| 4-to-1 to toolhead sensor | noted as 35-43 mm | the 130 mm |
| Does the inlet sensor see a strand at W? | read it there | tells W from an ejected strand |

## Tests

On printer 2 (expendable), each from a cold power-up, the end placed by hand: loaded normally; just
short of the extruder's gears; pulled back 200 mm; two strands in the 4-to-1; one slot empty; cam
moved by hand with the motors off; strand held at the spool. In the fork's test harness: the wheel
patterns of step 1 and the slip limits.
