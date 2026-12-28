#!/usr/bin/python3
"""The guest's half of iso_install_test.py: install from the live session.

Runs as root inside the live ISO, from a unit that iso_install_test.py hands
to systemd as a credential, and reports on the serial port. It drives the
install daemon over D-Bus the way the installer application does, without
the application: Install, then HandOver once the session is moving to the
disk, then it waits for the install to finish and powers the guest off.

Before the install it checks the live session itself:

- The live user is root without a password, through sudo and polkit. The
  account has none, so a prompt would be a dead end.
- The live session comes back after it ended. Without that the screen stays
  on a login prompt the live user cannot pass.

The disk it installs on is not blank. It carries what a used disk can: a
mounted filesystem, a RAID array, LVM on LUKS with swap on, and plain LVM.
Each of them keeps the kernel from letting go of a partition. Two programs
keep it busy on top of that, the way a terminal left in a folder or a
running copy would: the install has to end them, because the user confirmed
the erase.

What it holds the hand-over to:

- Account setup is running before the live session ends. The other order
  leaves the screen black until GDM has started account setup.
- The screen goes to account setup and stays there, not to a login screen.
- The account setup session keeps its input devices.
- The install still finishes, and schedules the live session's removal.

The disk is installed without encryption: the test machine has no TPM.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Callable, NamedTuple

PREFIX = "dakota-install-check:"
PASSED = f"{PREFIX} PASS"
FAILED = f"{PREFIX} FAIL"
END = f"{PREFIX} end"
BUS = "org.gnome.Installer1"
OBJECT = "/org/gnome/Installer"
LIVE_USER = "live"
SETUP_USER = "gnome-initial-setup"
SEAT = "seat0"
CLEANUP_MARKER = "/etc/dakota-live-cleanup-pending"
# GNOME Shell logs these when a session is given the screen back without
# having noticed that it lost it. It then never reopens its input devices.
LOST_INPUT = ("meta_seat_native_reclaim_devices", "meta_renderer_resume")
# What GNOME Disks needs to format an internal disk. An installed system asks
# an administrator for the password.
POLKIT_ACTION = "org.freedesktop.udisks2.modify-device-system"
# Run with the disk as $1 and the prefix of its partitions as $2.
USED_DISK = """
set -eu
disk=$1 part=$2
mkdir -p /run/used/plain /run/used/raid /run/used/volume
parted --script "$disk" mklabel gpt mkpart plain 1MiB 1GiB mkpart raid-a 1GiB 2GiB \\
    mkpart raid-b 2GiB 3GiB mkpart luks 3GiB 6GiB mkpart lvm 6GiB 9GiB
udevadm settle
# A mounted filesystem.
mkfs.ext4 -q -F "${part}1"
mount "${part}1" /run/used/plain
# A RAID array, mounted.
mdadm --create /dev/md/used --run --quiet --level=1 --raid-devices=2 --metadata=1.2 "${part}2" "${part}3"
udevadm settle
mkfs.ext4 -q -F /dev/md/used
mount /dev/md/used /run/used/raid
# LVM on LUKS, with a mounted volume and swap that is on.
printf used | cryptsetup luksFormat --batch-mode --pbkdf pbkdf2 --pbkdf-force-iterations 1000 "${part}4" -
printf used | cryptsetup open "${part}4" used-luks -
pvcreate -q -ff -y /dev/mapper/used-luks
vgcreate -q used-on-luks /dev/mapper/used-luks
lvcreate -q -y -L 1G -n root used-on-luks
lvcreate -q -y -L 512M -n swap used-on-luks
mkfs.ext4 -q -F /dev/used-on-luks/root
mount /dev/used-on-luks/root /run/used/volume
mkswap -q /dev/used-on-luks/swap
swapon /dev/used-on-luks/swap
# Plain LVM, active and not mounted.
pvcreate -q -ff -y "${part}5"
vgcreate -q used-plain "${part}5"
lvcreate -q -y -L 1G -n data used-plain
udevadm settle
"""


# The programs use_disk starts to keep the disk busy.
BUSY: list[subprocess.Popen] = []


class Failed(Exception):
    pass


class Session(NamedTuple):
    ident: str
    user: str
    seat: str


def parse_sessions(listing: str) -> list[Session]:
    """`loginctl list-sessions --no-legend`: SESSION UID USER SEAT ..."""
    sessions = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 4:
            sessions.append(Session(fields[0], fields[2], fields[3]))
    return sessions


def on_seat(sessions: list[Session], user: str) -> bool:
    """Whether `user` has a session on the screen's seat. A user also has a
    session for its service manager, which is on no seat."""
    return any(s.user == user and s.seat == SEAT for s in sessions)


def hand_over_problem(samples: list[tuple[bool, bool]]) -> str:
    """What was wrong with the order of the hand-over, or "".

    Each sample is (the live session is on the seat, account setup is on
    the seat), taken from the HandOver call until the live session ended or
    time ran out.
    """
    if not samples or samples[-1][0]:
        return "the live session did not end"
    if not any(live and setup for live, setup in samples):
        return "the live session ended before account setup was running"
    return ""


def say(text: str) -> None:
    print(f"{PREFIX} {text}", flush=True)


def output(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True).stdout


def sessions() -> list[Session]:
    return parse_sessions(output("loginctl", "list-sessions", "--no-legend"))


def active_user() -> str:
    ident = output("loginctl", "show-seat", SEAT, "--property=ActiveSession", "--value").strip()
    return next((s.user for s in sessions() if s.ident == ident), "")


def wait(seconds: float, condition: Callable[[], object], every: float = 0.5) -> object:
    deadline = time.monotonic() + seconds
    while True:
        value = condition()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(every)


def as_live(*command: str) -> subprocess.CompletedProcess:
    """Run a command the way the live user's applications run."""
    # systemd would expand "$$" in the command itself.
    return subprocess.run(["systemd-run", "--quiet", "--user", f"--machine={LIVE_USER}@", "--wait", "--pipe",
                           "--collect", "--expand-environment=no", *command], capture_output=True, text=True)


def partition_prefix(disk: str) -> str:
    """What a partition number is appended to: /dev/vdb1, /dev/nvme0n1p1."""
    return f"{disk}p" if disk[-1].isdigit() else disk


def check_live_session() -> None:
    # The session is listed about half a second before the live user's service
    # manager takes requests, and as_live fails until then. Wait for that with
    # a plain command, so that a refusal by sudo below is a real one.
    if not wait(60, lambda: as_live("true").returncode == 0):
        raise Failed(f"nothing can be run as the live user: {as_live('true').stderr.strip()}")
    asked = as_live("sudo", "--non-interactive", "true")
    if asked.returncode != 0:
        raise Failed(f"the live user cannot use sudo without a password: {(asked.stdout + asked.stderr).strip()}")
    asked = as_live("sh", "-c", f"pkcheck --action-id {POLKIT_ACTION} --process $$")
    if asked.returncode != 0:
        raise Failed(f"polkit asks the live user for a password: {(asked.stdout + asked.stderr).strip()}")
    say("the live user is root without a password")
    subprocess.run(["loginctl", "terminate-user", LIVE_USER], check=True)
    if not wait(30, lambda: not on_seat(sessions(), LIVE_USER)):
        raise Failed("the live session could not be ended")
    if not wait(90, lambda: on_seat(sessions(), LIVE_USER)):
        raise Failed(f"the live session did not come back after it ended; the screen is with {active_user() or 'nobody'}")
    say("the live session came back after it ended")


def use_disk(name: str) -> None:
    """Put on the disk what a disk that was in use carries."""
    disk = f"/dev/{name}"
    made = subprocess.run(["bash", "-c", USED_DISK, "used-disk", disk, partition_prefix(disk)],
                          capture_output=True, text=True)
    if made.returncode != 0:
        raise Failed(f"the used disk could not be prepared: {(made.stderr or made.stdout).strip().splitlines()[-1]}")
    # A working directory on a mounted filesystem, and a volume held open.
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    BUSY.append(subprocess.Popen(["sleep", "3600"], cwd="/run/used/plain", **quiet))
    BUSY.append(subprocess.Popen(["sh", "-c", "exec 3</dev/used-plain/data; exec sleep 3600"], **quiet))
    say(f"{name} is in use: {' '.join(output('lsblk', '-ln', '-o', 'TYPE', disk).split())}")


def installer():
    import dbus
    try:
        proxy = dbus.SystemBus().get_object(BUS, OBJECT)
        interface = dbus.Interface(proxy, dbus_interface=BUS)
        interface.GetStatus()
        return interface
    except dbus.DBusException:
        return None


def check() -> None:
    import dbus
    started = time.monotonic()
    if not wait(300, lambda: on_seat(sessions(), LIVE_USER)):
        raise Failed("the live session did not start")
    check_live_session()
    daemon = wait(60, installer)
    if not daemon:
        raise Failed("the install daemon does not answer")

    def offered() -> list:
        return [disk for disk in daemon.GetDisks() if not disk[6]]

    if not offered():
        raise Failed("the installer offers no disk to install on")
    use_disk(str(offered()[0][0]))
    # What the user is shown, and confirms, describes the disk as it is now.
    if not offered():
        raise Failed("the installer no longer offers the disk once it is in use")
    name, ident = str(offered()[0][0]), str(offered()[0][1])
    daemon.Install(name, ident, dbus.Dictionary(
        {"encrypt": dbus.Boolean(False), "secure-boot": dbus.Boolean(False)}, signature="sv"))
    say(f"installing on {name}")

    def state() -> str:
        return str(daemon.GetStatus()[0])

    # Until the session moves, HandOver is refused.
    wait(300, lambda: state() != "preparing", every=1)
    if state() != "installing":
        raise Failed(f"the install did not start: it is {state()} ({daemon.GetStatus()[5]})")
    if any(program.poll() is None for program in BUSY):
        raise Failed("a program that kept the disk busy is still running")
    if not on_seat(sessions(), LIVE_USER):
        raise Failed("freeing the disk ended the live session")

    daemon.HandOver()
    say("handed over")
    samples: list[tuple[bool, bool]] = []
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        now = sessions()
        samples.append((on_seat(now, LIVE_USER), on_seat(now, SETUP_USER)))
        if not samples[-1][0]:
            break
        time.sleep(0.2)
    problem = hand_over_problem(samples)
    if problem:
        raise Failed(problem)
    if not wait(60, lambda: active_user() == SETUP_USER):
        raise Failed(f"the screen went to {active_user() or 'nobody'}, not to account setup")
    # A login screen would take the screen a moment after the live session ends.
    time.sleep(15)
    if active_user() != SETUP_USER:
        raise Failed(f"the screen was taken from account setup by {active_user() or 'nobody'}")
    journal = output("journalctl", "--boot", "--no-pager", "--identifier=gnome-shell")
    lost = [line for line in journal.splitlines() if any(mark in line for mark in LOST_INPUT)]
    if lost:
        raise Failed(f"account setup lost its input devices: {lost[-1]}")
    say("account setup has the screen")

    step = ""
    deadline = time.monotonic() + 1800
    while state() == "installing":
        if time.monotonic() >= deadline:
            raise Failed(f"the install did not finish in 30 minutes; it was at: {step}")
        now = str(daemon.GetStatus()[1])
        if now != step:
            step = now
            say(f"step: {step}")
        time.sleep(5)
    if state() != "finished":
        raise Failed(f"the install {state()}: {daemon.GetStatus()[5]}")
    if not os.path.exists(CLEANUP_MARKER):
        raise Failed("the install did not schedule the live session's removal")
    if active_user() != SETUP_USER:
        raise Failed(f"after the install the screen is with {active_user() or 'nobody'}")
    print(f"{PASSED} installed on {name} in {int(time.monotonic() - started)} seconds", flush=True)


def main() -> int:
    try:
        check()
    except Failed as failure:
        print(f"{FAILED} {failure}", flush=True)
    except Exception as error:  # report it: nobody is watching this console
        print(f"{FAILED} {type(error).__name__}: {error}", flush=True)
    finally:
        print(END, flush=True)
        subprocess.run(["sync"])
        subprocess.run(["systemctl", "poweroff"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
