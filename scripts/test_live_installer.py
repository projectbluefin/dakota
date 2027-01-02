"""Tests for the parts of the live installer that decide what gets erased or
removed (files/live-iso/installer/), and for the checks around the ISO build.

None of them needs D-Bus, a disk, QEMU or root.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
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


class FakePolicy:
    """libpwquality as strength.py uses it: short passphrases are refused,
    longer ones score 10 points a character."""

    class PWQError(Exception):
        pass

    class PWQSettings:
        def read_config(self) -> None:
            pass

        def check(self, password: str) -> int:
            if len(password) < 8:
                raise FakePolicy.PWQError(-6, "The password is shorter than 8 characters")
            return min(10 * len(password), 100)


sys.modules["pwquality"] = FakePolicy
strength = load("files/live-iso/installer/strength.py")
del sys.modules["pwquality"]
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

    def test_a_passphrase_disk_is_not_tied_to_the_tpm(self) -> None:
        typed = disks.root_partition(True, tpm=False)
        self.assertIn("Encrypt=key-file\n", typed)
        self.assertNotIn("tpm2", typed)
        self.assertEqual(disks.root_partition(False, tpm=False), disks.root_partition(False))

    def test_unencrypted_root_differs_only_in_the_encryption(self) -> None:
        plain = disks.root_partition(False)
        self.assertNotIn("Encrypt", plain)
        self.assertEqual(plain + "Encrypt=key-file+tpm2\n", disks.root_partition(True))
        self.assertIn("Type=root\n", plain)


class Release(unittest.TestCase):
    """Taking a used disk out of use before it is erased. The tree is what
    lsblk printed for a disk with a mounted filesystem, a RAID array, LVM on
    LUKS with swap on, and plain LVM."""
    GROUPS = {"/dev/mapper/oldcrypt": "cryptvg", "/dev/sda5": "oldvg"}

    def tree(self) -> dict:
        return json.loads((DATA / "lsblk-used-disk.json").read_text())["blockdevices"][0]

    def test_everything_comes_off_from_the_top_down(self) -> None:
        self.assertEqual(disks.release_steps(self.tree(), self.GROUPS), [
            ["umount", "/run/dirty/plain"],
            ["umount", "/run/dirty/raid"],
            ["umount", "/run/dirty/lv"],
            ["mdadm", "--stop", "/dev/md127"],
            ["swapoff", "/dev/mapper/cryptvg-swap"],
            ["vgchange", "--activate", "n", "cryptvg"],
            ["cryptsetup", "close", "oldcrypt"],
            ["vgchange", "--activate", "n", "oldvg"],
        ])

    def test_a_partition_mounted_inside_another_comes_off_first(self) -> None:
        nested = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": None, "mountpoints": [], "children": [
            {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt"]},
            {"name": "sda2", "path": "/dev/sda2", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt/home"]},
            {"name": "sda3", "path": "/dev/sda3", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt/home/photos/"]}]}
        self.assertEqual(disks.release_steps(nested, {}),
                         [["umount", "/mnt/home/photos/"], ["umount", "/mnt/home"], ["umount", "/mnt"]])

    def test_filesystems_come_off_before_any_device(self) -> None:
        tools = [step[0] for step in disks.release_steps(self.tree(), self.GROUPS)]
        self.assertEqual(tools[:3], ["umount"] * 3)
        self.assertNotIn("umount", tools[3:])

    def test_an_array_is_stopped_once_though_each_member_lists_it(self) -> None:
        steps = disks.release_steps(self.tree(), self.GROUPS)
        self.assertEqual(steps.count(["mdadm", "--stop", "/dev/md127"]), 1)

    def test_releasing_erases_nothing(self) -> None:
        tools = {step[0] for step in disks.release_steps(self.tree(), self.GROUPS)}
        self.assertEqual(tools, {"umount", "swapoff", "mdadm", "vgchange", "cryptsetup"})

    def test_a_physical_volume_without_a_group_is_left_alone(self) -> None:
        steps = disks.release_steps(self.tree(), {})
        self.assertNotIn("vgchange", [step[0] for step in steps])

    def test_a_blank_disk_needs_nothing(self) -> None:
        blank = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": None, "mountpoints": []}
        self.assertEqual(disks.release_steps(blank, {}), [])
        self.assertEqual(disks.stacked(blank), [])
        self.assertEqual(disks.partitions(blank), [])

    def test_what_is_stacked_on_the_disk_is_named(self) -> None:
        self.assertEqual(disks.stacked(self.tree()), [
            "/dev/md127", "/dev/mapper/oldcrypt", "/dev/mapper/cryptvg-root",
            "/dev/mapper/cryptvg-swap", "/dev/mapper/oldvg-data"])

    def test_a_volume_group_on_the_whole_disk_counts_as_stacked(self) -> None:
        whole = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": "LVM2_member", "mountpoints": [],
                 "children": [{"name": "vg-lv", "path": "/dev/mapper/vg-lv", "type": "lvm", "fstype": "ext4",
                               "mountpoints": []}]}
        self.assertEqual(disks.stacked(whole), ["/dev/mapper/vg-lv"])
        self.assertEqual(disks.release_steps(whole, {"/dev/sda": "vg"}), [["vgchange", "--activate", "n", "vg"]])

    def test_every_partition_is_wiped(self) -> None:
        self.assertEqual(disks.partitions(self.tree()), [f"/dev/sda{n}" for n in range(1, 6)])

    def test_the_tree_is_asked_for_as_a_tree(self) -> None:
        # Without NAME lsblk prints a flat list, and nothing below a
        # partition would be found.
        self.assertIn("NAME", disks.RELEASE_COLUMNS.split(","))

    def test_volume_groups_are_read_from_pvs(self) -> None:
        output = "  /dev/mapper/oldcrypt cryptvg\n  /dev/sda5            oldvg  \n  /dev/sdb1            \n"
        self.assertEqual(disks.parse_groups(output), self.GROUPS)

    def test_nothing_is_erased_before_the_disk_is_free(self) -> None:
        daemon = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        body = daemon[daemon.index("def release_disk("):daemon.index("def secret_file(")]
        self.assertLess(body.index("disks.stacked("), body.index("'wipefs'"))


class EndUsers(unittest.TestCase):
    """A program that still has a file open on the disk is ended, once the
    user has confirmed the erase. What must never happen is that a program
    using the live session's own filesystem is taken for one."""
    DISK = {"name": "sda", "path": "/dev/sda", "maj:min": "8:0", "type": "disk", "children": [
        {"name": "sda1", "path": "/dev/sda1", "maj:min": "8:1", "type": "part", "children": [
            {"name": "vg-lv", "path": "/dev/mapper/vg-lv", "maj:min": "252:3", "type": "lvm"}]}]}
    MOUNTINFO = ("30 1 0:27 / / rw - btrfs /dev/zram0 rw\n"
                 "41 30 0:25 / /run rw - tmpfs tmpfs rw\n"
                 "90 30 8:1 / /run/media/live/old rw - ext4 /dev/sda1 rw\n"
                 "91 30 0:55 / /run/media/live/data rw - btrfs /dev/mapper/vg-lv rw\n")
    NUMBERS = {"/dev/zram0": os.makedev(251, 0), "/dev/sda1": os.makedev(8, 1),
               "/dev/mapper/vg-lv": os.makedev(252, 3)}

    def test_the_disk_and_everything_on_it_has_a_number(self) -> None:
        self.assertEqual(disks.device_numbers(self.DISK),
                         {os.makedev(8, 0), os.makedev(8, 1), os.makedev(252, 3)})

    def test_only_filesystems_mounted_from_the_disk_count(self) -> None:
        found = disks.filesystems_on(disks.device_numbers(self.DISK), self.MOUNTINFO, self.NUMBERS.__getitem__)
        # ext4 has its partition's number, btrfs one of its own. The live
        # root (0:27) and /run (0:25) are not among them.
        self.assertEqual(found, {os.makedev(8, 1), os.makedev(0, 55)})

    def test_a_disk_with_nothing_mounted_names_no_filesystem(self) -> None:
        mounted = "30 1 0:27 / / rw - btrfs /dev/zram0 rw\n41 30 0:25 / /run rw - tmpfs tmpfs rw\n"
        self.assertEqual(disks.filesystems_on(disks.device_numbers(self.DISK), mounted, self.NUMBERS.__getitem__), set())

    def proc(self, tmp: str, processes: dict[int, dict[str, str]]) -> str:
        for pid, links in processes.items():
            base = Path(tmp, str(pid))
            (base / "fd").mkdir(parents=True)
            (base / "comm").write_text(links.pop("comm") + "\n")
            for name, target in links.items():
                (base / name).symlink_to(target)
        Path(tmp, "self").mkdir()
        return tmp

    def status(self, on_disk: set[str], devices: set[str]):
        def stat_of(path: str) -> types.SimpleNamespace:
            target = os.readlink(path)
            return types.SimpleNamespace(
                st_mode=0o060000 if target in devices else 0o100000,
                st_dev=2049 if target in on_disk else 27,
                st_rdev=os.makedev(252, 3) if target in devices else 0)
        return stat_of

    def test_what_uses_the_disk_is_found_and_nothing_else(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.proc(tmp, {
                1: {"comm": "systemd", "cwd": "/old"},
                200: {"comm": "bash", "cwd": "/old/photos", "exe": "/usr/bin/bash"},
                201: {"comm": "papers", "cwd": "/home/live", "fd/7": "/old/manual.pdf"},
                202: {"comm": "dd", "cwd": "/home/live", "fd/3": "/dev/mapper/vg-lv"},
                203: {"comm": "gnome-shell", "cwd": "/home/live", "fd/5": "/usr/lib/libfoo.so"},
                204: {"comm": "daemon", "cwd": "/old"},
            })
            status = self.status({"/old", "/old/photos", "/old/manual.pdf"}, {"/dev/mapper/vg-lv"})
            found = disks.users({2049}, {os.makedev(252, 3)}, proc, status, spare=frozenset({204}))
        self.assertEqual(found, {200: "bash", 201: "papers", 202: "dd"})

    def test_a_program_is_only_ended_after_a_polite_try(self) -> None:
        daemon = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        body = daemon[daemon.index("def release_disk("):daemon.index("def secret_file(")]
        self.assertLess(body.index("run(*step)"), body.index("end_users(disk)"))
        ending = daemon[daemon.index("def end_users("):daemon.index("def release_disk(")]
        self.assertLess(ending.index("signal.SIGTERM"), ending.index("signal.SIGKILL"))
        self.assertIn("/proc/self/mountinfo", ending)


class LiveSession(unittest.TestCase):
    """The live user has no password, so the session must never need one."""
    INSTALLER = ROOT / "files/live-iso/installer"

    def test_the_live_user_is_root_without_a_password(self) -> None:
        self.assertIn("live ALL=(ALL) NOPASSWD: ALL\n", (self.INSTALLER / "data/sudoers-live").read_text())
        rule = (self.INSTALLER / "data/polkit-live.rules").read_text()
        self.assertIn('subject.user == "live"', rule)
        self.assertIn("polkit.Result.YES", rule)

    def test_those_rights_end_with_the_live_session(self) -> None:
        element = (ROOT / "elements/iso/installer.bst").read_text()
        for path in ("/etc/sudoers.d/zz-dakota-live", "/etc/polkit-1/rules.d/49-dakota-live.rules"):
            self.assertIn(path.replace("/etc", "$etc", 1), element)
            self.assertIn(f"grep -qx {path} cleanup-paths", element)

    def test_an_install_ends_the_timed_login(self) -> None:
        # Otherwise GDM logs the live user in again in the middle of account setup.
        daemon = (self.INSTALLER / "daemon.py").read_text()
        body = daemon[daemon.index("def strip_autologin("):daemon.index("def strip_autologin(") + 900]
        self.assertIn("'TimedLogin'", body)
        self.assertIn("'reload', 'gdm.service'", body)

    def test_the_live_session_neither_locks_nor_suspends(self) -> None:
        import configparser
        settings = configparser.ConfigParser()
        settings.read_string((self.INSTALLER / "data/dconf-live.ini").read_text())
        self.assertEqual(settings["org/gnome/desktop/screensaver"]["lock-enabled"], "false")
        self.assertEqual(settings["org/gnome/desktop/lockdown"]["disable-lock-screen"], "true")
        power = settings["org/gnome/settings-daemon/plugins/power"]
        self.assertEqual(power["sleep-inactive-ac-type"], "'nothing'")
        self.assertEqual(power["sleep-inactive-battery-type"], "'nothing'")

    def test_the_disk_is_written_with_sleep_and_shutdown_blocked(self) -> None:
        # The install outlives the live session, so a session's block would
        # end at account setup: the daemon holds it, for the whole install.
        daemon = (self.INSTALLER / "daemon.py").read_text()
        blocked = daemon[daemon.index("BLOCKED = ("):daemon.index("def log(")]
        for what in ("sleep", "shutdown", "handle-lid-switch", "handle-suspend-key"):
            self.assertIn(what, blocked)
        install = daemon[daemon.index("    def _install(self"):daemon.index("    def _install_blocked(")]
        self.assertIn("blocker = block_sleep()", install)
        self.assertIn("finally:\n            unblock(blocker)", install)

    def test_the_installed_disk_keeps_no_live_boot_entry(self) -> None:
        daemon = (self.INSTALLER / "daemon.py").read_text()
        for entry in ("dakota-live.conf", "dakota-live-basic-graphics.conf"):
            self.assertIn(f"loader/entries/{entry}'", daemon)
        # Booting the basic graphics entry must not leave the installed
        # system without its GPU driver.
        self.assertIn("and a not in ('dakota.live', 'ro', 'rw', 'nomodeset')]", daemon)


class Unlock(unittest.TestCase):
    """How an encrypted disk opens at startup: by itself, or with a
    passphrase the user chose in the installer."""
    INSTALLER = ROOT / "files/live-iso/installer"

    def daemon(self) -> str:
        return (self.INSTALLER / "daemon.py").read_text()

    def test_the_choice_is_a_row_of_its_own_under_the_switch(self) -> None:
        page = (self.INSTALLER / "ui/disk-selector.ui").read_text()
        order = [page.index(f'id="{row}"') for row in
                 ("EncryptionRow", "UnlockRow", "PassphraseRow", "ConfirmRow", "SecureBootRow")]
        self.assertEqual(order, sorted(order))
        # Not behind a dialog or an expander.
        self.assertNotIn("AdwExpanderRow", page)

    def test_the_security_chip_stays_the_default(self) -> None:
        application = (self.INSTALLER / "ui/installer.py").read_text()
        self.assertIn("UNLOCK_CHOICES = ('tpm', 'passphrase')", application)
        self.assertIn("self.unlock = 'tpm'", application)
        self.assertIn("options.get('unlock', UNLOCK_TPM)", self.daemon())

    def test_application_and_daemon_judge_the_passphrase_alike(self) -> None:
        application = (self.INSTALLER / "ui/installer.py").read_text()
        self.assertNotIn("MIN_PASSPHRASE", application + self.daemon())
        self.assertIn("level, reason = strength.level(first) if typed else (0, '')", application)
        self.assertIn("weak = typed and level <= strength.REFUSED", application)
        self.assertIn("self._install_button.set_sensitive(not (weak or differs))", application)
        self.assertIn("weak = strength.refusal(passphrase) if unlock == UNLOCK_PASSPHRASE else ''",
                      self.daemon())
        element = (ROOT / "elements/iso/installer.bst").read_text()
        self.assertIn(" strength.py\n", element)

    def test_the_strength_bar_is_under_the_passphrase(self) -> None:
        page = (self.INSTALLER / "ui/disk-selector.ui").read_text()
        self.assertLess(page.index('id="PassphraseRow"'), page.index('id="StrengthRow"'))
        self.assertLess(page.index('id="StrengthRow"'), page.index('id="ConfirmRow"'))
        self.assertIn('<property name="max-value">5</property>', page)

    def test_the_policy_refuses_a_weak_passphrase(self) -> None:
        self.assertEqual(strength.level(""), (0, ""))
        self.assertEqual(strength.level("short"), (strength.REFUSED, "The password is shorter than 8 characters"))
        self.assertEqual(strength.refusal("short"), "The password is shorter than 8 characters")
        self.assertEqual(strength.refusal(""), "The passphrase is empty.")

    def test_an_allowed_passphrase_gets_a_level(self) -> None:
        self.assertEqual(strength.level("eightchr"), (4, ""))
        self.assertEqual(strength.level("a much longer one"), (strength.TOP, ""))
        self.assertEqual(strength.refusal("eightchr"), "")

    def test_a_computer_without_a_tpm_can_still_encrypt(self) -> None:
        daemon = self.daemon()
        application = (self.INSTALLER / "ui/installer.py").read_text()
        # No choice to offer there: the switch says how the disk will open.
        self.assertIn("unlock.set_visible(encrypt and not no_chip)", application)
        self.assertNotIn("encryption.set_sensitive(False)", application)
        self.assertIn("if unlock == UNLOCK_TPM and not has_tpm2():", daemon)
        self.assertNotIn("if encrypt and not has_tpm2():", daemon)

    def test_the_passphrase_is_never_kept(self) -> None:
        daemon = self.daemon()
        saved = daemon[daemon.index("def _save("):daemon.index("def _restore(")]
        self.assertNotIn("passphrase", saved)
        self.assertNotIn("passphrase}", daemon.replace("with a passphrase", ""))
        added = daemon[daemon.index("def _add_passphrase("):daemon.index("def _move(")]
        self.assertIn("os.unlink(passfile)", added)
        self.assertIn("self._passphrase = ''", added)

    def test_a_retry_still_has_the_passphrase(self) -> None:
        # Preparing the disk can fail and be tried again, with the fields
        # still filled in. The passphrase goes only once the install is on
        # its way.
        application = (self.INSTALLER / "ui/installer.py").read_text()
        install = application[application.index("    def install(self, name, ident"):application.index("    def unlock_of_install(")]
        self.assertNotIn("self.passphrase = ''", install)
        hand_over = application[application.index("    def _maybe_hand_over("):application.index("    def _forget_passphrase(")]
        self.assertLess(hand_over.index("!= 'installing'"), hand_over.index("self._forget_passphrase()"))
        forget = application[application.index("    def _forget_passphrase("):application.index("    def _hand_over(")]
        self.assertIn("PassphraseRow.set_text('')", forget)
        self.assertIn("ConfirmRow.set_text('')", forget)

    def test_only_a_disk_that_unlocks_by_itself_is_resealed(self) -> None:
        self.assertIn("if self._unlock == UNLOCK_TPM and not secure_boot_enabled():", self.daemon())

    def test_the_startup_prompt_waits_for_its_answer(self) -> None:
        daemon = self.daemon()
        self.assertIn("UNLOCK_WAITS = 'rootflags=x-systemd.device-timeout=infinity'", daemon)
        # The live session's own rootflags are dropped before ours is added.
        self.assertIn("'rootflags='", daemon)
        self.assertIn("kargs.append(UNLOCK_WAITS)", daemon)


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


class WithoutAWindow(unittest.TestCase):
    """After the install the application can stay around without a window,
    to say when the Flatpaks are in. Starting it again in that state, or
    clicking its notification, must not end that or open a broken page."""

    def application(self) -> str:
        return (ROOT / "files/live-iso/installer/ui/installer.py").read_text()

    def activation(self) -> str:
        source = self.application()
        return source[source.index("    def on_activate_installer("):source.index("        provider = Gtk.CssProvider()")]

    def test_an_open_window_is_brought_forward(self) -> None:
        body = self.activation()
        self.assertIn("window = self.get_active_window()", body)
        self.assertLess(body.index("window.present()"), body.index("Installer(self._on_finished"))

    def test_a_dismissed_install_keeps_waiting_for_the_apps(self) -> None:
        body = self.activation()
        failed = body[body.index("except dbus.DBusException:"):]
        self.assertLess(failed.index("if self._window_closed:"), failed.index("self.quit()"))

    def test_reopening_the_final_page_gives_the_window_the_say_again(self) -> None:
        body = self.activation()
        self.assertIn("self._window_closed = False\n            self.release()", body)

    def test_a_reopened_page_watches_its_own_window(self) -> None:
        source = self.application()
        watch = source[source.index("    def _watch_apps("):source.index("    def _update_apps(")]
        self.assertLess(watch.index("'close-request'"), watch.index("if self._apps_watched:"))
        self.assertIn("self._show_apps(self._apps)", watch)

    def test_hold_and_release_stay_in_step(self) -> None:
        # One hold when the window goes, and one release on each way out of
        # that state: the apps finished, or a window came back.
        source = self.application()
        self.assertEqual(source.count("self.hold()"), 1)
        self.assertEqual(source.count("self.release()"), 2)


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

    def test_monitor_none_is_omitted_when_extra_provides_monitor(self) -> None:
        extra = ["-monitor", "unix:/tmp/m.sock,server,nowait"]
        command = smoke.command(Path("x.iso"), "usb", "code.fd", Path("vars.fd"), Path("serial.log"), extra=extra)
        self.assertEqual(command.count("-monitor"), 1)
        self.assertEqual(command[command.index("-monitor") + 1], "unix:/tmp/m.sock,server,nowait")

    def test_disk_snapshot_can_be_disabled_for_multi_boot_checks(self) -> None:
        default_cmd = smoke.command(Path("d.raw"), "disk", "code.fd", Path("vars.fd"), Path("serial.log"))
        persist_cmd = smoke.command(Path("d.raw"), "disk", "code.fd", Path("vars.fd"), Path("serial.log"),
                                    snapshot=False)
        self.assertIn("if=none,id=iso,format=raw,snapshot=on,file=d.raw", default_cmd)
        self.assertIn("if=none,id=iso,format=raw,file=d.raw", persist_cmd)
        self.assertNotIn("snapshot=on", " ".join(persist_cmd))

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

    def test_the_disk_installed_on_is_a_used_one(self) -> None:
        for tool in ("mount ", "mdadm --create", "cryptsetup open", "vgcreate", "swapon"):
            self.assertIn(tool, install_guest.USED_DISK)
        # And something keeps it busy, which the install has to end.
        guest = (ROOT / "scripts/iso_install_guest.py").read_text()
        self.assertIn('cwd="/run/used/plain"', guest)
        self.assertIn("a program that kept the disk busy is still running", guest)
        self.assertEqual(install_guest.partition_prefix("/dev/vdb"), "/dev/vdb")
        self.assertEqual(install_guest.partition_prefix("/dev/nvme0n1"), "/dev/nvme0n1p")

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

    def test_second_disk_helpers(self) -> None:
        plain = disks.home_partition(False)
        self.assertIn("Type=linux-generic\n", plain)
        self.assertIn("Label=var-home\n", plain)
        self.assertIn("Format=btrfs\n", plain)
        self.assertIn("GrowFileSystem=no\n", plain)
        self.assertNotIn("Encrypt=", plain)
        enc = disks.home_partition(True)
        self.assertIn("Encrypt=key-file\n", enc)

        root = disk("sda", serial="r")
        home = disk("sdb", serial="h")
        listed = offer([root, home])
        self.assertEqual(disks.choose_pair(listed, "sda", listed[0].ident), (listed[0], None))
        self.assertEqual(disks.choose_pair(listed, "sda", listed[0].ident, "sdb", listed[1].ident),
                         (listed[0], listed[1]))
        with self.assertRaises(disks.Refused):
            disks.choose_pair(listed, "sda", listed[0].ident, "sda", listed[0].ident)
        with self.assertRaises(disks.Refused):
            disks.choose_pair(listed, "sda", listed[0].ident, "sdb", "stale")

        unit_plain = disks.var_home_mount("/dev/disk/by-uuid/abc", encrypted=False)
        self.assertIn("Before=home.mount\n", unit_plain)
        self.assertIn("WantedBy=local-fs.target\n", unit_plain)
        self.assertNotIn("RequiredBy=", unit_plain)
        self.assertNotIn("After=systemd-cryptsetup@home.service", unit_plain)
        self.assertNotIn("nofail", unit_plain)
        self.assertNotIn("x-systemd", unit_plain)

        unit_enc = disks.var_home_mount("/dev/mapper/home", encrypted=True)
        self.assertIn("After=systemd-cryptsetup@home.service\n", unit_enc)
        self.assertIn("nofail,x-systemd.device-timeout=15s", disks.crypttab_entry("uuid-123"))
        self.assertIn("JobTimeoutSec=15s", disks.home_device_timeout_dropin())
        self.assertIn("banner-message-enable=true", disks.home_disk_check_script())
        self.assertIn("mkdir -p /run/motd.d \"$SRC_DIR\" /etc/dconf/profile", disks.home_disk_check_script())
        self.assertIn("Before=display-manager.service gdm.service", disks.home_disk_check_unit())

    def test_unmount_home_target_handles_unencrypted_and_same_device(self) -> None:
        # Load daemon helper without connecting to D-Bus.
        daemon_src = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        self.assertIn("def unmount_home_target():", daemon_src)
        self.assertIn("unmount_home_target()", daemon_src[daemon_src.index("def _failed"):daemon_src.index("def _prepare")])
        self.assertIn("unmount_home_target()", daemon_src[daemon_src.index("def _prepare("):daemon_src.index("def _prepare_home")])
        self.assertIn("mount', '--bind', '/var/home', '/home'", daemon_src)

        ns: dict = {}
        calls: list[tuple[str, ...]] = []
        sources = {"/var": "/dev/vda2", "/var/home": "/dev/vdb1"}

        def fake_quiet(*args):
            calls.append(args)
            if args[:4] == ("findmnt", "-rn", "-o", "SOURCE"):
                return types.SimpleNamespace(returncode=0, stdout=sources[args[4]] + "\n")
            if args == ("findmnt", "-rn", "/home"):
                return types.SimpleNamespace(returncode=1, stdout="")
            return types.SimpleNamespace(returncode=0, stdout="")

        ns["quiet"] = fake_quiet
        start = daemon_src.index("def unmount_home_target():")
        end = daemon_src.index("\n\ndef close_mapping(")
        exec(daemon_src[start:end], ns)
        self.assertTrue(ns["unmount_home_target"]())
        self.assertIn(("umount", "/home"), calls)
        self.assertIn(("umount", "/var/home"), calls)
        self.assertIn(("mount", "--bind", "/var/home", "/home"), calls)

        calls.clear()
        sources["/var/home"] = "/dev/vda2[/home]"
        self.assertFalse(ns["unmount_home_target"]())
        self.assertNotIn(("umount", "/var/home"), calls)

    def test_cleanup_hidden_home(self) -> None:
        calls = []

        def fake_runner(cmd, **kwargs):
            calls.append(cmd)
            if cmd[:2] == ["mount", "--bind"]:
                tmp = Path(cmd[3])
                (tmp / "home/live").mkdir(parents=True)
                (tmp / "home/linuxbrew").mkdir(parents=True)
                (tmp / "home/keep").mkdir(parents=True)
            elif cmd[0] == "umount":
                import shutil
                tmp = Path(cmd[1])
                self.assertFalse((tmp / "home/live").exists())
                self.assertFalse((tmp / "home/linuxbrew").exists())
                self.assertTrue((tmp / "home/keep").exists())
                shutil.rmtree(tmp / "home")
            return types.SimpleNamespace(returncode=0, stderr="")

        self.assertTrue(cleanup.clean_hidden_home(ismount=lambda _: False, runner=fake_runner))
        self.assertEqual(calls, [])
        self.assertTrue(cleanup.clean_hidden_home(ismount=lambda _: True, runner=fake_runner))
        self.assertEqual(calls[0][:2], ["mount", "--bind"])
        self.assertEqual(calls[1][0], "umount")

    def test_cleanup_unit_ordering_and_retries(self) -> None:
        unit = (ROOT / "files/live-iso/installer/data/dakota-live-cleanup.service").read_text()
        self.assertIn("After=local-fs.target var-home.mount home.mount bluefin-migrate-var-home-passwd.service", unit)
        self.assertIn("PrivateTmp=yes", unit)

        userdel_calls = []
        sleeps = []

        def fake_userdel(cmd, **kwargs):
            userdel_calls.append(cmd)
            rc = 1 if len(userdel_calls) < 3 else 0
            return types.SimpleNamespace(returncode=rc, stderr="cannot lock /etc/passwd" if rc else "")

        self.assertTrue(cleanup.delete_live_user(runner=fake_userdel, sleep=sleeps.append))
        self.assertEqual(len(userdel_calls), 3)
        self.assertEqual(len(sleeps), 2)

        umount_attempts = 0
        umount_sleeps = []

        def fake_umount_retry(cmd, **kwargs):
            nonlocal umount_attempts
            if cmd[:2] == ["mount", "--bind"]:
                return types.SimpleNamespace(returncode=0, stderr="")
            umount_attempts += 1
            rc = 32 if umount_attempts < 2 else 0
            return types.SimpleNamespace(returncode=rc, stderr="target is busy" if rc else "")

        self.assertTrue(cleanup.clean_hidden_home(
            ismount=lambda _: True, runner=fake_umount_retry, sleep=umount_sleeps.append))
        self.assertEqual(umount_attempts, 2)
        self.assertEqual(len(umount_sleeps), 1)

    def test_two_disk_arguments_and_post_results(self) -> None:
        self.assertIn("serial=dakota-install-home,bootindex=3", " ".join(install_test.home_arguments(Path("home.raw"))))
        self.assertIn("tpm-tis", " ".join(install_test.tpm_arguments(Path("/tmp/swtpm.sock"))))
        cfg = {"second_disk": True, "encrypt": "tpm", "passphrase": ""}
        items = install_test.credentials(cfg)
        self.assertIn(install_test.CONFIG_CREDENTIAL, items)
        self.assertIn(f"LoadCredential={install_test.CONFIG_CREDENTIAL}", items["systemd.extra-unit.dakota-install-check.service"])
        self.assertIsNone(install_test.post_result(f"{install_test.POST_PASSED} ok\n"))
        self.assertEqual(install_test.post_result(f"{install_test.POST_PASSED} ok\n{install_test.POST_END}\n"), (True, "ok"))
        self.assertEqual(install_test.post_result(f"{smoke.EMERGENCY}\n"), (False, "the system dropped to emergency mode"))
        self.assertIn("banner-message-enable", install_test.post_check_script("missing", False))
        # systemd-boot menu output may omit a trailing newline before the first serial line.
        self.assertEqual(install_test.result(f"──{install_guest.FAILED} sudo denied\n{install_guest.END}\n"),
                         (False, "sudo denied"))
        self.assertEqual(install_test.post_result(f"──{install_test.POST_PASSED} ok\n{install_test.POST_END}\n"),
                         (True, "ok"))

    def test_monitor_and_ppm_to_png(self) -> None:
        self.assertEqual(install_test.monitor_arguments(Path("/tmp/mon.sock")),
                         ["-monitor", "unix:/tmp/mon.sock,server,nowait"])
        with tempfile.TemporaryDirectory() as tmp:
            ppm = Path(tmp) / "shot.ppm"
            png = Path(tmp) / "shot.png"
            # 2x2 P6 PPM with a comment line
            pixels = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
            ppm.write_bytes(b"P6\n# test comment\n2 2\n255\n" + pixels)
            install_test.ppm_to_png(ppm, png)
            out = png.read_bytes()
            self.assertEqual(out[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(out[12:16], b"IHDR")
            self.assertEqual(int.from_bytes(out[16:20], "big"), 2)
            self.assertEqual(int.from_bytes(out[20:24], "big"), 2)

    def test_capture_screen_creates_parent_and_removes_ppm(self) -> None:
        import socket
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            sock_path = Path(tmp) / "mon.sock"
            nested_png = Path(tmp) / "nested" / "dir" / "shot.png"
            ppm_path = nested_png.with_suffix(".ppm")
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(1)

            def serve() -> None:
                conn, _ = server.accept()
                with conn:
                    req = conn.recv(4096).decode()
                    if req.startswith("screendump "):
                        target = Path(req.split(" ", 1)[1].strip())
                        pixels = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
                        target.write_bytes(b"P6\n2 2\n255\n" + pixels)
                server.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()
            try:
                self.assertFalse(nested_png.parent.exists())
                self.assertTrue(install_test.capture_screen(sock_path, nested_png))
                self.assertTrue(nested_png.is_file())
                self.assertEqual(nested_png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertFalse(ppm_path.exists())
            finally:
                t.join(timeout=5)

    def test_home_icon_uses_standard_adwaita_name(self) -> None:
        ui = (ROOT / "files/live-iso/installer/ui/disk-selector.ui").read_text()
        self.assertIn("user-home-symbolic", ui)
        self.assertNotIn("folder-home-symbolic", ui)

    def test_shared_recovery_key_for_both_disks(self) -> None:
        status_ui = (ROOT / "files/live-iso/installer/ui/status-display.ui").read_text()
        daemon_src = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        guest_src = (ROOT / "scripts/iso_install_guest.py").read_text()
        self.assertNotIn("HomeRecoveryKeyDisplay", status_ui)
        self.assertNotIn("GetHomeKey", daemon_src)
        self.assertNotIn("_home_key", daemon_src)
        self.assertIn("secret_file(home_key, self._key)", daemon_src)
        self.assertNotIn("GetHomeKey", guest_src)
        self.assertIn("shared recovery key on home", guest_src)
        self.assertIn("shared recovery key on root", guest_src)

    def test_install_rereads_serial_on_clean_exit(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            tmpl = work / "vars.fd"
            tmpl.write_bytes(b"")
            iso = work / "test.iso"
            disk = work / "target.raw"
            serial = work / "install-serial.log"

            class FakeProc:
                returncode = 0

                def __init__(self) -> None:
                    self.polls = 0

                def poll(self):
                    self.polls += 1
                    # Simulate the guest writing PASS+end and powering off right
                    # between the initial serial read and process.poll().
                    serial.write_text(f"{install_guest.PASSED} installed on vdb in 10 seconds\n{install_guest.END}\n")
                    return 0

                def wait(self, timeout=None):
                    return 0

                def terminate(self):
                    pass

                def kill(self):
                    pass

            with mock.patch.object(smoke, "firmware", return_value=("code.fd", str(tmpl))), \
                    mock.patch.object(smoke, "command", return_value=["fake-qemu"]), \
                    mock.patch.object(install_test.subprocess, "Popen", return_value=FakeProc()), \
                    mock.patch.object(install_test.time, "sleep"):
                err = install_test.install(iso, disk, 30, None, work)
            self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
