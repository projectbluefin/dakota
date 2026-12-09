#!/usr/bin/python3
"""The guest's half of iso_install_test.py: install from the live session.

Runs as root inside the live ISO, from a unit that iso_install_test.py hands
to systemd as a credential, and reports on the serial port. It drives the
install daemon over D-Bus the way the installer application does, without
the application: Install, then HandOver once the session is moving to the
disk, then it waits for the install to finish and powers the guest off.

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
    daemon = wait(60, installer)
    if not daemon:
        raise Failed("the install daemon does not answer")
    disks = [disk for disk in daemon.GetDisks() if not disk[6]]
    if not disks:
        raise Failed("the installer offers no disk to install on")
    name, ident = str(disks[0][0]), str(disks[0][1])
    daemon.Install(name, ident, dbus.Dictionary(
        {"encrypt": dbus.Boolean(False), "secure-boot": dbus.Boolean(False)}, signature="sv"))
    say(f"installing on {name}")

    def state() -> str:
        return str(daemon.GetStatus()[0])

    # Until the session moves, HandOver is refused.
    wait(300, lambda: state() != "preparing", every=1)
    if state() != "installing":
        raise Failed(f"the install did not start: it is {state()} ({daemon.GetStatus()[5]})")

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
