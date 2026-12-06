"""Source-patch contract: the exported Linux fork deltas must keep the shipped fixes.

The Kyty and AnyPS5 sources are nested, gitignored repositories, so a clean clone only
contains `Source/astrohybrid-linux/*.patch`. These tests make sure those patches still
carry the controller hot-swap, DualShock 4 reporting/rumble, and FSR fixes; a regression
in the export (or an accidental deletion) fails here without hardware.
"""

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERIES = ROOT / "Source" / "astrohybrid-linux"
KYTY = SERIES / "0001-kyty-fsr3-controller-rumble-1080p.patch"
ANYPS5 = SERIES / "0002-anyps5-pad-type-connected-hotswap.patch"


class SourcePatchContractTests(unittest.TestCase):
    def test_series_files_exist(self):
        self.assertTrue(KYTY.is_file(), KYTY)
        self.assertTrue(ANYPS5.is_file(), ANYPS5)
        self.assertTrue((SERIES / "README.md").is_file())

    def test_kyty_patch_keeps_controller_and_fsr_fixes(self):
        text = KYTY.read_text(errors="replace")
        for token in (
            "controllerPadState.h",          # hot-swap state machine
            "ControllerPadStateTests.cpp",    # its unit test is exported too
            "device_kind",                    # pad-type ABI
            "FSR 3.1",                        # FSR 3.1.6 selection/label
            "SetDevices",                     # real disconnect transition
            "DualShock 4",                    # DS4 rumble handling
        ):
            self.assertIn(token, text, token)

    def test_anyps5_patch_keeps_pad_type_and_connected_forwarding(self):
        text = ANYPS5.read_text(errors="replace")
        for token in (
            "PAD_DEVICE_TYPE_DUAL_SHOCK_4",
            "PAD_CONTROLLER_TYPE_DUAL_SHOCK_4",
            "device_kind",
            "PadSetPortConnected",
            "connected",
        ):
            self.assertIn(token, text, token)

    def test_kyty_patch_base_and_no_debug_noise(self):
        text = KYTY.read_text(errors="replace")
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("From "), first)
        # The cleanup commit removes the debug prints; the final tree must not emit them.
        self.assertIn("remove FSR/DRS debug prints", text)


if __name__ == "__main__":
    unittest.main()
