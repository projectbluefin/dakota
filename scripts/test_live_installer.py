"""Tests for the parts of the live installer that decide what gets erased or
removed (files/live-iso/installer/), and for the checks around the ISO build.

None of them needs D-Bus, a disk, QEMU or root.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(path: str):
    """Import a file that is not on the module path (or is not named like a module)."""
    name = Path(path).stem.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # No __pycache__ next to the sources: BuildStream imports those
    # directories whole, so a stray file there changes what gets built.
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes
    return module


disks = load("files/live-iso/installer/disks.py")
origin = load("files/live-iso/installer/origin.py")
cleanup = load("files/live-iso/installer/cleanup.py")
icon = load("files/live-iso/installer/icon.py")
qr = load("files/live-iso/installer/qr.py")
check_seed = load("files/live-iso/check-seed.py")
smoke = load("scripts/iso_smoke_boot.py")
install_guest = load("scripts/iso_install_guest.py")
install_test = load("scripts/iso_install_test.py")

GB = 1024**3
DATA = ROOT / "scripts/testdata/live-installer"


def disk(name: str, **fields) -> dict:
    return {"name": name, "type": "disk", "size": 500 * GB, "ro": False, "model": "Example SSD",
            "serial": f"serial-{name}", "wwn": None, "tran": "nvme", "pttype": None, "fstype": None, **fields}


def offer(tree: list[dict], in_use: set[str] = frozenset(), skip: set[str] = frozenset()) -> list:
    """describe() with every disk of the tree partitionable, except `skip`."""
    partitionable = {d["name"]: n for n, d in enumerate(tree, 1) if d["name"] not in skip}
    return disks.describe(tree, set(in_use), partitionable)


class Recorded(unittest.TestCase):
    """What lsblk and systemd-repart print in a live session (systemd 262,
    util-linux 2.41) for disks in known states: the files in testdata.

    sda, sdb and vda are blank, vda without a serial number. sdc has an
    empty GPT, sdd an empty MBR, sde a GPT with one unformatted partition,
    sdf ext4 on the whole disk. sdg is 4 GiB. sdh is the install media,
    read-only, with the live filesystem's second device on zram0.
    """

    def setUp(self) -> None:
        tree = json.loads((DATA / "lsblk.json").read_text())["blockdevices"]
        self.partitionable = disks.parse_candidates((DATA / "candidates.jsonseq").read_text())
        self.disks = {d.name: d for d in disks.describe(tree, {"sdh2", "zram0"}, self.partitionable)}

    def test_candidates(self) -> None:
        self.assertEqual(set(self.partitionable), {"sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg", "vda"})
        self.assertEqual(self.partitionable["vda"], 9)

    def test_the_install_media_and_its_memory_device_are_left_out(self) -> None:
        self.assertEqual(sorted(self.disks), ["sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg", "vda"])

    def test_a_disk_without_partitions_is_empty_whatever_its_table(self) -> None:
        empty = {name for name, d in self.disks.items() if not d.has_data}
        self.assertEqual(empty, {"sda", "sdb", "sdc", "sdd", "sdg", "vda"})

    def test_a_partition_or_a_bare_filesystem_is_data(self) -> None:
        self.assertTrue(self.disks["sde"].has_data)
        self.assertTrue(self.disks["sdf"].has_data)

    def test_only_the_small_disk_has_a_problem(self) -> None:
        self.assertEqual({name: d.problem for name, d in self.disks.items() if d.problem},
                         {"sdg": "This disk is too small. Bluefin needs at least 10 GB."})

    def test_a_disk_without_a_serial_number_still_has_an_identity(self) -> None:
        self.assertEqual(self.disks["vda"].ident, "9|||21474836480")
        self.assertEqual(self.disks["sda"].ident, "10|QM00001|QEMU HARDDISK|42949672960")


class Describe(unittest.TestCase):
    def names(self, tree: list[dict], in_use: set[str] = frozenset(), skip: set[str] = frozenset()) -> list[str]:
        return [d.name for d in offer(tree, in_use, skip)]

    def test_whole_disks_are_offered(self) -> None:
        self.assertEqual(self.names([disk("nvme0n1"), disk("sda")]), ["nvme0n1", "sda"])

    def test_install_media_is_left_out(self) -> None:
        stick = disk("sdb", children=[{"name": "sdb1"}, {"name": "sdb2"}])
        self.assertEqual(self.names([disk("sda"), stick], {"sdb2", "zram0"}), ["sda"])

    def test_installed_disk_is_left_out_through_its_mapping(self) -> None:
        installed = disk("sda", children=[{"name": "sda1"}, {"name": "sda2", "children": [{"name": "root"}]}])
        self.assertEqual(self.names([installed], {"root", "dm-0"}), [])

    def test_everything_that_is_not_a_disk_is_left_out(self) -> None:
        tree = [disk("sr0", type="rom"), disk("loop0", type="loop"), disk("sda")]
        self.assertEqual(self.names(tree), ["sda"])

    def test_what_systemd_repart_cannot_partition_is_left_out(self) -> None:
        boot_area = disk("mmcblk0boot0", size=4 * 1024**2, ro=True)
        tree = [disk("zram0"), disk("dm-0", size=8 * GB), boot_area, disk("sda")]
        self.assertEqual(self.names(tree, skip={"zram0", "dm-0", "mmcblk0boot0"}), ["sda"])

    def test_a_drive_with_nothing_in_it_is_left_out(self) -> None:
        self.assertEqual(self.names([disk("sdb", size=0), disk("sdc", size=None), disk("sda")]), ["sda"])

    def test_small_and_read_only_disks_are_shown_and_cannot_be_chosen(self) -> None:
        small, locked = offer([disk("sda", size=8 * GB), disk("sdb", ro=True)], skip={"sdb"})
        self.assertIn("too small", small.problem)
        self.assertIn("read-only", locked.problem)

    def test_the_size_limit_is_the_one_the_message_names(self) -> None:
        sold_as_10_gb, below = offer([disk("sda", size=10 * 1000**3), disk("sdb", size=10 * 1000**3 - 1)])
        self.assertEqual(sold_as_10_gb.problem, "")
        self.assertIn("at least 10 GB", below.problem)

    def test_old_lsblk_booleans(self) -> None:
        self.assertEqual(offer([disk("sda", ro="0")])[0].problem, "")
        self.assertIn("read-only", offer([disk("sda", ro="1")])[0].problem)

    def test_partitions_and_filesystems_count_as_data(self) -> None:
        cases = {"blank": disk("sda"), "empty table": disk("sda", pttype="gpt"),
                 "bare filesystem": disk("sda", fstype="crypto_LUKS"),
                 "partitions": disk("sda", pttype="gpt", children=[{"name": "sda1"}])}
        found = {label: offer([tree])[0].has_data for label, tree in cases.items()}
        self.assertEqual(found, {"blank": False, "empty table": False, "bare filesystem": True, "partitions": True})


class Candidates(unittest.TestCase):
    def test_records_are_split_on_the_separator_or_on_lines(self) -> None:
        one = '{"node":"/dev/nvme0n1","diskseq":3,"sizeBytes":1}'
        two = '{"node":"/dev/sda","diskseq":7}'
        expected = {"nvme0n1": 3, "sda": 7}
        self.assertEqual(disks.parse_candidates(f"\x1e{one}\n\x1e{two}\n"), expected)
        self.assertEqual(disks.parse_candidates(f"{one}\n{two}\n"), expected)
        self.assertEqual(disks.parse_candidates(""), {})


class Deactivate(unittest.TestCase):
    """Only stacks entirely on the chosen disk are deactivated."""

    class Runner:
        def __init__(self, tree: list[dict]) -> None:
            self.tree, self.calls = tree, []

        def __call__(self, *args):
            self.calls.append(args)
            if args[0] == "lsblk":
                return json.dumps({"blockdevices": self.tree})
            if args[0] == "dmsetup":
                assert args[-1] == "LVM", args
                return "vg0\n"

    @staticmethod
    def device(name: str, kind: str, children=None) -> dict:
        return {"name": name, "path": f"/dev/{name}", "type": kind,
                "children": children or []}

    def test_stacks_are_deactivated_from_the_top_down(self) -> None:
        tree = [self.device("sda", "disk", [
            self.device("sda1", "part", [
                self.device("md0", "raid1", [self.device("vg0-root", "lvm")])]),
            self.device("sda2", "part", [self.device("luks-abc", "crypt")]),
        ])]
        runner = self.Runner(tree)
        disks.deactivate("/dev/sda", runner)
        self.assertEqual(runner.calls[1:], [
            ("dmsetup", "splitname", "--noheadings", "-o", "vg_name", "vg0-root", "LVM"),
            ("vgchange", "-an", "vg0"),
            ("mdadm", "--stop", "/dev/md0"),
            ("cryptsetup", "close", "luks-abc"),
        ])

    def test_a_stack_shared_with_another_disk_is_refused(self) -> None:
        tree = [
            self.device("sda", "disk", [
                self.device("sda1", "part", [self.device("md0", "raid1")])]),
            self.device("sdb", "disk", [
                self.device("sdb1", "part", [self.device("md0", "raid1")])]),
        ]
        runner = self.Runner(tree)
        with self.assertRaisesRegex(disks.Refused, "spans"):
            disks.deactivate("/dev/sda", runner)
        self.assertEqual(runner.calls, [("lsblk", "--json", "--output", "NAME,PATH,TYPE")])


class Choose(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = [disk("sda"), disk("sdb", size=8 * GB)]
        self.offered = offer(self.tree)

    def test_the_confirmed_disk_is_returned(self) -> None:
        self.assertEqual(disks.choose(self.offered, "sda", self.offered[0].ident).name, "sda")

    def test_another_disk_under_the_same_name_is_refused(self) -> None:
        with self.assertRaisesRegex(disks.Refused, "changed"):
            disks.choose(offer([disk("sda", serial="another")]), "sda", self.offered[0].ident)

    def test_an_identical_disk_attached_later_is_refused(self) -> None:
        later = disks.describe([disk("sda")], set(), {"sda": 99})
        self.assertNotEqual(later[0].ident, self.offered[0].ident)
        with self.assertRaisesRegex(disks.Refused, "changed"):
            disks.choose(later, "sda", self.offered[0].ident)

    def test_a_name_that_is_not_offered_is_refused(self) -> None:
        for name in ("sda1", "zram0", "../sda", ""):
            with self.assertRaises(disks.Refused):
                disks.choose(self.offered, name, self.offered[0].ident)

    def test_a_disk_with_a_problem_is_refused(self) -> None:
        with self.assertRaisesRegex(disks.Refused, "too small"):
            disks.choose(self.offered, "sdb", self.offered[1].ident)


class RootPartition(unittest.TestCase):
    def test_encrypted_root_opens_with_the_key_file_and_the_tpm(self) -> None:
        self.assertIn("Encrypt=key-file+tpm2\n", disks.root_partition(True))

    def test_unencrypted_root_differs_only_in_the_encryption(self) -> None:
        plain = disks.root_partition(False)
        self.assertNotIn("Encrypt", plain)
        self.assertEqual(plain + "Encrypt=key-file+tpm2\n", disks.root_partition(True))
        self.assertIn("Type=root\n", plain)


class Cleanup(unittest.TestCase):
    def test_only_plain_paths_below_etc_and_var_are_removed(self) -> None:
        allowed = ["/etc/xdg/autostart/org.projectbluefin.Installer.desktop", "/var/home/live"]
        refused = ["/usr/bin/bash", "/etc/../usr/bin/bash", "/var/opt/../../usr", "etc/passwd", "/etc", "/etc//x", ""]
        self.assertEqual([p for p in allowed + refused if cleanup.removable(p)], allowed)


class Identity(unittest.TestCase):
    """The desktop matches a window to a desktop entry by the application's
    ID. When the two differ the dock shows the script's file name and a
    generic icon."""
    INSTALLER = ROOT / "files/live-iso/installer"
    APP_ID = "org.projectbluefin.Installer"

    def entry(self) -> dict[str, str]:
        lines = (self.INSTALLER / f"data/{self.APP_ID}.desktop").read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def test_application_and_desktop_entry_share_one_id(self) -> None:
        application = (self.INSTALLER / "ui/installer.py").read_text()
        self.assertIn(f'application_id="{self.APP_ID}"', application)
        # Without this the window's ID is "installer.py".
        self.assertIn(f'GLib.set_prgname("{self.APP_ID}")', application)
        self.assertEqual(self.entry()["StartupWMClass"], self.APP_ID)
        self.assertNotIn("org.gnome.Installer\"", application)

    def test_entry_names_the_icon_picked_at_boot(self) -> None:
        self.assertEqual(self.entry()["Icon"], icon.ICON)

    def test_entry_is_installed_for_every_user(self) -> None:
        element = (ROOT / "elements/iso/installer.bst").read_text()
        self.assertIn(f'"$var/usrlocal/share/applications" data/{self.APP_ID}.desktop', element)
        self.assertNotIn(".local/share/applications", element)


class Icon(unittest.TestCase):
    def logos(self, tmp: str, *names: str) -> str:
        for name in names:
            (Path(tmp) / name).write_bytes(b"")
        return tmp

    def test_a_random_image_then_the_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos = self.logos(tmp, "bluefin.png", "chicken.png", "dolly.png", "karl.png", "notes.txt")
            order = icon.candidates(logos, choose=lambda found: found[2])
            self.assertEqual([Path(p).name for p in order], ["dolly.png", "chicken.png"])

    def test_every_image_can_be_picked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos = self.logos(tmp, "bluefin.png", "chicken.png", "dolly.png", "karl.png")
            offered: list[str] = []
            icon.candidates(logos, choose=lambda found: offered.extend(found) or found[0])
            self.assertEqual([Path(p).name for p in offered], ["bluefin.png", "chicken.png", "dolly.png", "karl.png"])

    def test_the_fallback_is_not_tried_twice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos = self.logos(tmp, "chicken.png", "karl.png")
            self.assertEqual([Path(p).name for p in icon.candidates(logos, choose=lambda found: found[0])], ["chicken.png"])

    def test_no_images_no_icon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(icon.candidates(tmp), [])


class QRCode(unittest.TestCase):
    def test_pixels_are_dark_on_white_with_a_quiet_zone(self) -> None:
        side, data = qr.pixels([[True, False], [False, True]], scale=3)
        self.assertEqual(side, (2 + 2 * qr.QUIET_ZONE) * 3)
        self.assertEqual(len(data), side * side * 3)
        def pixel(x: int, y: int) -> bytes:
            return data[(y * side + x) * 3:(y * side + x) * 3 + 3]
        first = qr.QUIET_ZONE * 3
        self.assertEqual(pixel(0, 0), b"\xff\xff\xff")
        self.assertEqual(pixel(first - 1, first), b"\xff\xff\xff")
        self.assertEqual(pixel(first, first), b"\x00\x00\x00")
        self.assertEqual(pixel(first + 2, first + 2), b"\x00\x00\x00")
        self.assertEqual(pixel(first + 3, first), b"\xff\xff\xff")
        self.assertEqual(pixel(first + 3, first + 3), b"\x00\x00\x00")
        self.assertEqual(pixel(side - 1, side - 1), b"\xff\xff\xff")

    def test_a_missing_library_is_reported_not_raised_as_a_crash(self) -> None:
        with self.assertRaises(qr.Unavailable):
            qr.modules("key", library="/nonexistent/libqrencode.so")

    def test_the_library_is_shipped_beside_the_installer(self) -> None:
        element = (ROOT / "elements/iso/installer.bst").read_text()
        self.assertEqual(Path(qr.LIBRARY).name, "libqrencode.so")
        self.assertIn('"$var/opt/dakota-installer/libqrencode.so"', element)


class CheckSeed(unittest.TestCase):
    SUPER = "label\t\t\tdakota-live\ntotal_bytes\t\t5181014016\nbytes_used\t\t4830248960\nnodesize\t\t16384\n"

    def test_superblock_fields(self) -> None:
        self.assertEqual(check_seed.superblock(self.SUPER),
                         {"total_bytes": 5181014016, "bytes_used": 4830248960, "nodesize": 16384})

    def test_a_tight_image_passes(self) -> None:
        self.assertEqual(check_seed.unused_problem(check_seed.superblock(self.SUPER)), "")

    def test_a_stray_chunk_fails(self) -> None:
        fields = {"total_bytes": 4830248960 + 335 * 1024**2 + 2 * GB, "bytes_used": 4830248960}
        self.assertIn("nothing uses", check_seed.unused_problem(fields))


class Origin(unittest.TestCase):
    SAMPLE_ORIGIN = (
        "[origin]\n"
        "container-image-reference = ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota-nvidia:testing\n"
        "\n[boot]\n"
        "boot_type = bls\n"
        "digest = deadbeef\n"
        "\n[image]\n"
        "manifest_digest = sha256:0123456789abcdef\n"
    )

    def _add_pci(self, pci_root: Path, addr: str, class_code: str, vendor: str) -> None:
        dev = pci_root / addr
        dev.mkdir(parents=True)
        (dev / "class").write_text(class_code + "\n")
        (dev / "vendor").write_text(vendor + "\n")

    def test_detects_nvidia_display_classes(self) -> None:
        for class_code in ("0x030000", "0x030200", "0x038000"):
            with tempfile.TemporaryDirectory() as tmp:
                pci = Path(tmp)
                self._add_pci(pci, "0000:01:00.0", class_code, "0x10de")
                self.assertTrue(origin.has_nvidia_gpu(pci), class_code)

    def test_detects_nvidia_in_hybrid_gpu_and_uppercase_hex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")
            self._add_pci(pci, "0000:01:00.0", "0x030200", "0x10DE")
            self.assertTrue(origin.has_nvidia_gpu(pci))

    def test_ignores_non_display_nvidia_and_other_gpus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")  # Intel VGA
            self._add_pci(pci, "0000:00:03.0", "0x030000", "0x1002")  # AMD VGA
            self._add_pci(pci, "0000:01:00.1", "0x040300", "0x10de")  # NVIDIA HDMI audio
            self.assertFalse(origin.has_nvidia_gpu(pci))

    def test_missing_sysfs_returns_false(self) -> None:
        self.assertFalse(origin.has_nvidia_gpu(Path("/nonexistent/pci/devices")))

    def test_non_nvidia_reference_rewrites_only_repo_name(self) -> None:
        cases = {
            "ghcr.io/projectbluefin/dakota-nvidia:testing":
                "ghcr.io/projectbluefin/dakota:testing",
            "ghcr.io/projectbluefin/dakota-nvidia:stable":
                "ghcr.io/projectbluefin/dakota:stable",
            "ghcr.io/projectbluefin/dakota-nvidia-gaming:testing":
                "ghcr.io/projectbluefin/dakota-gaming:testing",
            "ghcr.io/projectbluefin/dakota-nvidia-open:stable":
                "ghcr.io/projectbluefin/dakota:stable",
            "ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota-nvidia:testing":
                "ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota:testing",
            "localhost:5000/dakota-nvidia:pr-12":
                "localhost:5000/dakota:pr-12",
            # Already non-NVIDIA or -nvidia outside repo name: unchanged.
            "ghcr.io/projectbluefin/dakota:testing":
                "ghcr.io/projectbluefin/dakota:testing",
            "ghcr.io/projectbluefin/dakota:test-nvidia":
                "ghcr.io/projectbluefin/dakota:test-nvidia",
            "ghcr.io/my-nvidia-org/dakota:testing":
                "ghcr.io/my-nvidia-org/dakota:testing",
        }
        for source, expected in cases.items():
            self.assertEqual(origin.non_nvidia_reference(source), expected, source)

    def test_configure_target_rewrites_origin_without_nvidia_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x1af4")  # virtio-gpu
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            origin_path.write_text(self.SAMPLE_ORIGIN)
            origin_path.chmod(0o644)

            changes = origin.configure_target(root / "fs", pci_root=pci)
            self.assertEqual(changes, [(
                "ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota-nvidia:testing",
                "ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota:testing",
            )])
            rewritten = origin_path.read_text()
            self.assertIn("container-image-reference = ostree-unverified-image:docker://ghcr.io/projectbluefin/dakota:testing\n", rewritten)
            self.assertIn("digest = deadbeef\n", rewritten)
            self.assertIn("manifest_digest = sha256:0123456789abcdef\n", rewritten)
            self.assertEqual(origin_path.stat().st_mode & 0o777, 0o644)

    def test_configure_target_keeps_nvidia_origin_when_nvidia_gpu_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:01:00.0", "0x030000", "0x10de")
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            origin_path.write_text(self.SAMPLE_ORIGIN)

            self.assertEqual(origin.configure_target(root / "fs", pci_root=pci), [])
            self.assertEqual(origin_path.read_text(), self.SAMPLE_ORIGIN)

    def test_configure_target_noop_for_non_nvidia_iso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            base_origin = self.SAMPLE_ORIGIN.replace("dakota-nvidia:testing", "dakota:testing")
            origin_path.write_text(base_origin)

            self.assertEqual(origin.configure_target(root / "fs", pci_root=pci), [])
            self.assertEqual(origin_path.read_text(), base_origin)

    def test_hold_nvidia_back_denies_the_modules_and_masks_the_units(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            denied = (etc / origin.DENYLIST).read_text().splitlines()
            for module in ("nvidia", "nvidia_modeset", "nvidia_drm", "nvidia_uvm"):
                self.assertIn(f"blacklist {module}", denied)
            units = etc / "systemd/system"
            for unit in origin.NVIDIA_UNITS:
                self.assertEqual((units / unit).readlink(), Path("/dev/null"), unit)

    def test_hold_nvidia_back_starts_the_update_only_on_an_nvidia_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            units = Path(tmp) / "etc/systemd/system"
            origin.hold_nvidia_back(Path(tmp) / "etc")
            timer = (units / origin.UPDATE_TIMER).read_text()
            self.assertIn("Unit=uupd.service\n", timer)
            self.assertIn(f"ConditionPathExists={origin.NVIDIA_IMAGE_MARKER}\n", timer)
            link = units / "timers.target.wants" / origin.UPDATE_TIMER
            self.assertEqual(link.resolve(), (units / origin.UPDATE_TIMER).resolve())

    def test_the_cleanup_removes_everything_that_was_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            written = sorted(
                str(path.relative_to(etc)) for path in etc.rglob("*")
                if path.is_symlink() or path.is_file())
            self.assertEqual(written, sorted(origin.held_back_paths()))
            units = etc / "systemd/system"
            unit = (units / origin.CLEANUP_UNIT).read_text()
            self.assertIn(f"ConditionPathExists=!{origin.NVIDIA_IMAGE_MARKER}\n", unit)
            command = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
            self.assertEqual(command.split()[:2], ["ExecStart=/usr/bin/rm", "-f"])
            self.assertEqual(sorted(command.split()[2:]), [f"/etc/{path}" for path in written])
            link = units / "multi-user.target.wants" / origin.CLEANUP_UNIT
            self.assertEqual(link.resolve(), (units / origin.CLEANUP_UNIT).resolve())

    def test_hold_nvidia_back_can_run_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            origin.hold_nvidia_back(etc)
            self.assertEqual((etc / "systemd/system" / origin.NVIDIA_UNITS[0]).readlink(), Path("/dev/null"))


class SmokeBoot(unittest.TestCase):
    def test_guest_has_no_network(self) -> None:
        command = smoke.command(Path("x.iso"), "usb", "code.fd", Path("vars.fd"), Path("serial.log"))
        self.assertEqual(command[command.index("-nic") + 1], "none")

    def test_failed_units_are_read_from_the_console(self) -> None:
        console = f"noise\n{smoke.FAILED_UNITS}\nfoo.service loaded failed failed Foo\nbar.mount loaded failed\n{smoke.END}\n{smoke.PASSED}\n"
        self.assertEqual(smoke.failed_units(console), ["foo.service", "bar.mount"])
        self.assertEqual(smoke.failed_units(f"{smoke.FAILED_UNITS}\n{smoke.END}\n"), [])
        self.assertEqual(smoke.failed_units("no report"), [])


class InstallTest(unittest.TestCase):
    """The install and hand-over test of the pull request's ISO
    (scripts/iso_install_test.py and its guest half)."""
    SESSIONS = ("      1   900 live                seat0 1082 user          tty2 no -\n"
                "      2   900 live                -     1116 manager-early -    no -\n"
                "     c5 60578 gnome-initial-setup seat0 2434 greeter       tty1 no -\n")

    def test_sessions_are_read_from_loginctl(self) -> None:
        sessions = install_guest.parse_sessions(self.SESSIONS)
        self.assertEqual([(s.ident, s.user, s.seat) for s in sessions],
                         [("1", "live", "seat0"), ("2", "live", "-"), ("c5", "gnome-initial-setup", "seat0")])
        self.assertTrue(install_guest.on_seat(sessions, "live"))
        self.assertTrue(install_guest.on_seat(sessions, "gnome-initial-setup"))

    def test_a_service_manager_session_is_not_on_the_screen(self) -> None:
        sessions = install_guest.parse_sessions("2 900 live - 1116 manager-early - no -\n")
        self.assertFalse(install_guest.on_seat(sessions, "live"))

    def test_setup_first_then_the_live_session_ends(self) -> None:
        self.assertEqual(install_guest.hand_over_problem([(True, False), (True, True), (False, True)]), "")

    def test_the_black_screen_order_fails(self) -> None:
        problem = install_guest.hand_over_problem([(True, False), (False, False), (False, True)])
        self.assertIn("before account setup was running", problem)

    def test_a_live_session_that_stays_fails(self) -> None:
        self.assertIn("did not end", install_guest.hand_over_problem([(True, False), (True, True)]))
        self.assertIn("did not end", install_guest.hand_over_problem([]))

    def test_no_result_until_the_guest_has_finished(self) -> None:
        self.assertIsNone(install_test.result(f"{install_guest.PREFIX} installing on vda\n"))
        self.assertIsNone(install_test.result(f"{install_guest.PASSED} installed\n"))

    def test_the_guests_verdict_is_passed_on(self) -> None:
        self.assertEqual(install_test.result(f"{install_guest.PASSED} installed on vda in 200 seconds\n{install_guest.END}\n"),
                         (True, "installed on vda in 200 seconds"))
        self.assertEqual(install_test.result(f"{install_guest.FAILED} the live session did not end\n{install_guest.END}\n"),
                         (False, "the live session did not end"))
        self.assertEqual(install_test.result(f"{install_guest.END}\n"), (False, "the guest ended without a result"))
        self.assertEqual(install_test.result(f"{smoke.EMERGENCY}\n"), (False, "the system dropped to emergency mode"))

    def test_the_guest_gets_its_script_and_a_unit_that_runs_it(self) -> None:
        items = install_test.credentials()
        self.assertIn("def check()", items[install_test.CREDENTIAL])
        unit = items["systemd.extra-unit.dakota-install-check.service"]
        self.assertIn(f"LoadCredential={install_test.CREDENTIAL}\n", unit)
        self.assertIn(f"%d/{install_test.CREDENTIAL}\n", unit)
        self.assertIn("dakota-install-check.service", items["systemd.unit-dropin.graphical.target"])

    def test_the_iso_boots_with_a_disk_to_install_on_and_no_network(self) -> None:
        extra = install_test.target_arguments(Path("installed.raw"))
        command = smoke.command(Path("x.iso"), "usb", "code.fd", Path("vars.fd"), Path("serial.log"),
                                extra=extra, items={"name": "text"})
        self.assertIn("if=none,id=target,format=raw,file=installed.raw", command)
        self.assertEqual(command[command.index("-nic") + 1], "none")
        # Only the credentials asked for, not the boot check's own.
        self.assertEqual(sum(1 for argument in command if argument == "-smbios"), 1)
        # The ISO stays the boot device.
        self.assertIn("virtio-blk-pci,drive=iso,bootindex=1", command)


if __name__ == "__main__":
    unittest.main()
