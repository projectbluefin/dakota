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


class NmOpenvpnSysusersTests(unittest.TestCase):
    def test_gnome_build_meta_duplicate_sysusers_file_is_dropped(self):
        # NetworkManager-openvpn installs nm-openvpn-sysusers.conf itself;
        # GNOME Build Meta's extra nm-openvpn.conf defines the user twice.
        patch = REPO / "patches/gnome-build-meta/0007-drop-duplicate-nm-openvpn-sysusers.patch"
        text = patch.read_text()
        self.assertIn("Upstream-Status:", text)
        self.assertIn("+++ b/elements/gnomeos-deps/NetworkManager-openvpn.bst", text)
        self.assertIn('-      install -Dm644 sysusers.conf "%{install-root}${sysusersdir}/nm-openvpn.conf"', text)
        self.assertIn("-  path: files/NetworkManager-openvpn/sysusers.conf", text)


class InitrdSysusersTests(unittest.TestCase):
    PATCH = REPO / "patches/gnome-build-meta/0008-initrd-sysusers.patch"

    def test_sysusers_runs_on_the_finished_initrd_tree(self):
        # The initrd's systemd-sysusers.service never runs
        # (ConditionNeedsUpdate is false in an initrd), so the users and
        # groups udev rules and tmpfiles.d name must exist at build time.
        text = self.PATCH.read_text()
        self.assertIn("Upstream-Status:", text)
        hunk = text.split("+++ b/files/gnomeos/generate-initramfs/generate-initramfs.sh", 1)[1]
        hunk = hunk.split("\ndiff --git", 1)[0]
        loop_end = hunk.index(" done\n")
        sysusers = hunk.index('+systemd-sysusers --root "${root}"\n')
        self.assertLess(loop_end, sysusers, "sysusers must run after every module installed its files")

    def test_initrd_ships_the_systemd_journal_group(self):
        # tmpfiles.d/systemd.conf in the initrd chowns /run/log/journal to
        # systemd-journal, which basic.conf does not declare.
        text = self.PATCH.read_text()
        self.assertRegex(
            text,
            r"(?m)^\+    install_files /usr/lib/sysusers\.d/basic\.conf /usr/lib/sysusers\.d/systemd-journal\.conf$",
        )


if __name__ == "__main__":
    unittest.main()
