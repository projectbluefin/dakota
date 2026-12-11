"""Static checks for units and sysusers entries Dakota keeps out of the image."""

from pathlib import Path
import re
import unittest

REPO = Path(__file__).resolve().parents[1]


class BootcUnitPresetTests(unittest.TestCase):
    def test_bootc_update_timer_and_rhsm_facts_unit_are_disabled(self):
        # Both ship with an [Install] section from bootc's `make install-all`,
        # and Dakota has no catch-all `disable *` preset; uupd.timer updates.
        element = (REPO / "elements/bluefin/bootc-presets.bst").read_text()
        preset = re.search(r"<<'PRESET'\n(.*?)\n\s*PRESET", element, re.DOTALL)[1]
        lines = sorted(line.strip() for line in preset.splitlines())
        self.assertEqual(lines, ["disable bootc-fetch-apply-updates.timer",
                                 "disable bootc-publish-rhsm-facts.service"])
        self.assertIn("system-preset/80-bootc.preset", element)

    def test_preset_element_is_in_the_image(self):
        deps = (REPO / "elements/bluefin/deps.bst").read_text()
        self.assertRegex(deps, r"(?m)^  - bluefin/bootc-presets\.bst$")


if __name__ == "__main__":
    unittest.main()
