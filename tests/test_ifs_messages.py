#!/usr/bin/env python3
"""Happy Hare's error texts in plain words (plugin/extras/ifs_messages.py)"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'plugin', 'extras'))
from ifs_messages import plain  # noqa: E402

SEEN = [    # printers 1 and 2, 2026-12-22
    ("Filament preload for gate 0 failed: Gate 0: the encoder saw no movement"
     " after feeding 57.7mm", "Slot 1 (T0): the filament didn't feed in"),
    ("Load sequence failed because:\nFilament from gate 3 did not reach the"
     " toolhead sensor after moving 125.0mm.",
     "Slot 4 (T3): the filament didn't reach the toolhead"),
    ("Unload sequence failed because:\nFilament did not clear the toolhead"
     " sensor after moving -155.0mm.",
     "Slot 3 (T2): the filament won't come out of the toolhead"),
    ("Filament preload for gate 2 failed: Cannot home ifs because filament"
     " state or gate ownership is unknown. Use MMU_RECOVER GATE=xx first",
     "The IFS lost track of its filament"),
]


class Messages(unittest.TestCase):
    def test_seen(self):
        for text, want in SEEN:
            self.assertEqual(plain(text, None, 2)[0], want)
            self.assertTrue(plain(text)[1])

    def test_unknown_error_keeps_its_text(self):
        what, todo = plain("Encoder check on gate 1 off by 3.25mm in the"
                           " bowden", "Run MMU_CHECK_GATE GATE=1")
        self.assertEqual(what, "Encoder check on slot 2 (T1) off by 3 mm in"
                         " the tube")
        self.assertEqual(todo, "Run MMU_CHECK_GATE GATE=1")


if __name__ == '__main__':
    unittest.main()
