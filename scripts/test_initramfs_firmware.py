"""Checks for the gnome-build-meta patch that puts built-in drivers' firmware
(regulatory.db for the built-in cfg80211) into the initramfs."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
PATCH = REPO / "patches/gnome-build-meta/0009-initramfs-builtin-firmware.patch"
KMOD = "files/gnomeos/generate-initramfs/modules/50-kmod/module.sh"


def file_diff(text, path):
    start = text.index(f"+++ b/{path}\n")
    end = text.find("\ndiff --git ", start)
    return text[start:] if end == -1 else text[start:end]


def new_side(diff):
    """Lines of the patched file covered by the diff's hunks."""
    lines = []
    for line in diff.splitlines()[1:]:
        if line.startswith("@@"):
            continue
        if line.startswith((" ", "+")):
            lines.append(line[1:])
        elif line == "":
            lines.append("")
    return "\n".join(lines) + "\n"


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class BuiltinFirmwareLoopTests(unittest.TestCase):
    def run_loop(self, files, builtin):
        """Run the patched case block over a modules.builtin.modinfo stream."""
        block = new_side(file_diff(PATCH.read_text(), KMOD))
        self.assertTrue(block.lstrip().startswith('case "${line}" in'), block)
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "firmware"
            for name in files:
                (fw / name).parent.mkdir(parents=True, exist_ok=True)
                (fw / name).write_bytes(b"")
            modinfo = Path(tmp) / "modules.builtin.modinfo"
            modinfo.write_bytes(b"".join(entry.encode() + b"\0" for entry in builtin))
            script = (
                'install_file() { echo "INSTALL ${1#"$FW"/}"; }\n'
                "while IFS= read -r -d '' line; do\n"
                + block.replace("/usr/lib/firmware", "${FW}")
                + f'done < "{modinfo}"\n'
            )
            out = subprocess.run(
                ["bash", "-euc", script], env={"FW": str(fw), "PATH": "/usr/bin:/bin"},
                check=True, capture_output=True, text=True,
            ).stdout
        return out.splitlines()

    def test_uncompressed_regulatory_db_of_builtin_cfg80211_is_installed(self):
        out = self.run_loop(
            ["regulatory.db", "regulatory.db.p7s"],
            ["cfg80211.firmware=regulatory.db", "cfg80211.firmware=regulatory.db.p7s",
             "cfg80211.license=GPL"],
        )
        self.assertEqual(out, ["INSTALL regulatory.db", "INSTALL regulatory.db.p7s"])

    def test_zst_and_xz_firmware_is_installed_once(self):
        out = self.run_loop(
            ["rtl_nic/rtl8125b-2.fw.zst", "tigon/tg3.bin.xz", "both.bin", "both.bin.zst"],
            ["r8169.firmware=rtl_nic/rtl8125b-2.fw", "tg3.firmware=tigon/tg3.bin",
             "x.firmware=both.bin"],
        )
        self.assertEqual(out, ["INSTALL rtl_nic/rtl8125b-2.fw.zst", "INSTALL tigon/tg3.bin.xz",
                               "INSTALL both.bin"])

    def test_missing_firmware_is_reported_not_fatal(self):
        out = self.run_loop([], ["xc.firmware=xc3028-v27.fw"])
        self.assertEqual(len(out), 1)
        self.assertRegex(out[0], r"^Ignoring missing .*/xc3028-v27\.fw$")


class PatchMetadataTests(unittest.TestCase):
    def test_header_and_regdb_dependency(self):
        text = PATCH.read_text()
        self.assertIn("Upstream-Status:", text)
        self.assertRegex(text, r"(?m)^Exit: ")
        deps = file_diff(text, "elements/oci/initramfs/deps.bst")
        self.assertRegex(deps, r"(?m)^\+- freedesktop-sdk\.bst:components/wireless-regdb-bin\.bst$")
        self.assertIsNone(re.search(r"(?m)^\+.*\$\{firmware\}\.xz\"$", text))


if __name__ == "__main__":
    unittest.main()
