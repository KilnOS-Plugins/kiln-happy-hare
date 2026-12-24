# Happy Hare's errors in plain words, for the screen.
#
# HelixScreen shows an error as Happy Hare words it ("Gate 0: the encoder saw
# no movement after feeding 57.7mm"). This puts what happened and what to do
# in its place, with the slot as the screen names it. The original goes to
# mmu.log. An error without a rule here keeps its text, the terms translated.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import re

FIND = "IFS_RECOVER finds and parks every slot's filament"
# (what Happy Hare says, what happened, what to do); {slot}: "Slot 1 (T0)"
RULES = [
    (r"its filament moved while slot \d+ .*is printing", None,
     "The IFS may have the wrong slot, or two strands are caught in each"
     " other. Pull that strand back by hand until it is out of the 4-to-1,"
     " then IFS_HOME, then RESUME"),
    (r"Runout detected on", "{slot}: the filament ran out",
     "Push new filament into the slot until it stops, then RESUME: the IFS"
     " pulls it in behind what is left of the old"),
    (r"Operation not possible. Filament is loaded",
     "The slot can't load: the old filament is still in the tube",
     "After a runout, push the new filament in and RESUME"),
    (r"The IFS isn't homed", None,
     "IFS_HOME homes it; the filament can stay loaded"),
    (r"encoder saw no movement",
     "{slot}: the filament didn't feed in",
     "Push it into the slot until the rollers pull it. If they turn without"
     " taking it, cut its end straight"),
    (r"No filament detected at the entry sensor",
     "{slot} is empty", "Push filament into the slot"),
    (r"did not (reach|stop at) the toolhead",
     "{slot}: the filament didn't reach the toolhead",
     "Something may be in its way. " + FIND),
    (r"did not clear the toolhead sensor|did not exit",
     "{slot}: the filament won't come out of the toolhead", FIND),
    (r"Cannot home .*(filament loaded|ownership is unknown)",
     "The IFS lost track of its filament", FIND),
    (r"[Ss]elector.*(failed|not homed|blockage)",
     "The IFS selector is stuck or didn't find its home position",
     "Switch the printer off and on. " + FIND),
    (r"Gate \d+ is empty", "{slot} is empty",
     "Push filament into the slot, then RESUME"),
]
TERMS = [
    (r"\b[Gg]ate #?(\d+)", lambda m: "slot %d (T%d)" % (
        int(m.group(1)) + 1, int(m.group(1)))),
    (r"\bthe encoder\b", "the slot's wheel"), (r"\bencoder\b", "slot's wheel"),
    (r"\bbowden( tube)?\b", "tube"), (r"\bMMU\b(?!_)", "IFS"),
    (r"(\d)\.\d+ ?mm", r"\1 mm"),
]


def slot_name(text, selected):
    m = re.search(r"[Gg]ate #?(\d+)", text)
    n = int(m.group(1)) if m else selected
    if n is None or n < 0:
        return "The IFS"
    return "Slot %d (T%d)" % (n + 1, n)


def plain(text, hint=None, selected=None):
    """(what happened, what to do) for Happy Hare's error text and hint"""
    for pattern, what, todo in RULES:
        if re.search(pattern, text):
            return (text if what is None else
                    what.format(slot=slot_name(text, selected))), todo
    out = []
    for part in (text, hint):
        for pattern, new in TERMS:
            part = re.sub(pattern, new, part) if part else part
        out.append(part[:1].upper() + part[1:] if part else part)
    return tuple(out)


class IfsMessages:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler('klippy:connect', self._connect)

    def _connect(self):
        mmu = self.printer.lookup_object('mmu', None)
        if mmu is None:
            return
        handle = mmu.handle_mmu_error

        def handle_plain(reason, *args, **kwargs):
            try:
                what, todo = plain(str(reason), getattr(reason, 'hint', None),
                                   mmu.gate_selected)
                mmu.log_debug("Shown as '%s': %s" % (what, reason))
                error = type(reason) if hasattr(reason, 'with_message') \
                    else None
                if error is not None:
                    reason = error(what, hint=todo,
                                   context=getattr(reason, 'context', None))
                    if not mmu.is_in_print() and todo:
                        # Only a paused print shows the hint
                        reason = error("%s. %s" % (what, todo))
                else:
                    reason = "%s. %s" % (what, todo) if todo else what
            except Exception:
                logging.exception("ifs_messages")
            return handle(reason, *args, **kwargs)

        mmu.handle_mmu_error = handle_plain


def load_config(config):
    return IfsMessages(config)
