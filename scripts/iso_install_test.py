#!/usr/bin/env python3
"""Install from a live ISO in QEMU, hand over to account setup, boot the result.

usage: iso_install_test.py ISO [--timeout SECONDS] [--log FILE] [--work DIR]

The ISO is booted the way iso_smoke_boot.py boots it, with a blank disk
beside it. iso_install_guest.py then runs inside the live session and does
what the installer application does over D-Bus: starts an install on that
disk, hands the screen over to account setup once the session is moving,
and waits for the install to finish. Its docstring says what it checks about
the hand-over. When it has passed and powered the guest off, the installed
disk is booted on its own and has to reach the display manager.

Nothing clicks and nothing is typed, so no account is made: the installed
disk starts account setup again. The disk is not encrypted, because the
test machine has no TPM. The guest has no network, so the image's Flatpaks
are not installed.

It needs what iso_smoke_boot.py needs, and about 16 GB in the work
directory for the installed disk.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import iso_install_guest as guest
import iso_smoke_boot as smoke

SCRIPTS = Path(__file__).resolve().parent
DISK_SIZE = 40 * 1024**3  # sparse; the install writes about 14 GB of it
CREDENTIAL = "dakota-install-check"
CHECK_UNIT = f"""[Unit]
Description=Install from the live session and report on the serial port
After=display-manager.service dakota-installer.service

[Service]
Type=oneshot
TimeoutStartSec=infinity
StandardOutput=file:/dev/ttyS0
StandardError=file:/dev/ttyS0
LoadCredential={CREDENTIAL}
ExecStart=/usr/bin/python3 %d/{CREDENTIAL}
"""


def credentials() -> dict[str, str]:
    """The units and the script the guest's systemd is handed."""
    return {
        "systemd.extra-unit.dakota-install-check.service": CHECK_UNIT,
        "systemd.extra-unit.dakota-boot-emergency.service": smoke.EMERGENCY_UNIT,
        "systemd.unit-dropin.graphical.target": "[Unit]\nWants=dakota-install-check.service\n",
        "systemd.unit-dropin.emergency.target": "[Unit]\nWants=dakota-boot-emergency.service\n",
        CREDENTIAL: (SCRIPTS / "iso_install_guest.py").read_text(),
    }


def target_arguments(disk: Path) -> list[str]:
    """The disk to install on. The serial number gives the installer an
    identity to check before it erases the disk."""
    return ["-drive", f"if=none,id=target,format=raw,file={disk}",
            "-device", "virtio-blk-pci,drive=target,serial=dakota-install-target,bootindex=2"]


def reports(console: str) -> list[str]:
    """The guest's report lines. The first one can follow the boot menu on
    the same line, because the menu does not end its last line."""
    return [line[line.index(guest.PREFIX):] for line in console.splitlines() if guest.PREFIX in line]


def result(console: str) -> tuple[bool, str] | None:
    """(passed, what the guest said), once the guest has reported."""
    if smoke.EMERGENCY in console:
        return False, "the system dropped to emergency mode"
    if guest.END not in console:
        return None
    for line in reports(console):
        if line.startswith(guest.PASSED):
            return True, line[len(guest.PASSED):].strip()
        if line.startswith(guest.FAILED):
            return False, line[len(guest.FAILED):].strip()
    return False, "the guest ended without a result"


def progress(console: str, seen: int) -> int:
    """Print the guest's report lines that are new since `seen`."""
    lines = reports(console)
    for line in lines[seen:]:
        print(line, flush=True)
    return len(lines)


def install(iso: Path, disk: Path, timeout: int, log: Path | None, work: Path) -> str:
    """Run the install in the guest. Returns "" or what went wrong."""
    code, variables_template = smoke.firmware()
    variables = work / "install-vars.fd"
    shutil.copyfile(variables_template, variables)
    serial = work / "install-serial.log"
    serial.write_text("")
    command = smoke.command(iso, "usb", code, variables, serial,
                            extra=target_arguments(disk), items=credentials())
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    started = time.monotonic()
    outcome: tuple[bool, str] | None = None
    seen = 0
    try:
        while time.monotonic() - started < timeout:
            time.sleep(2)
            # Before reading the console: the guest can report and power off
            # between the two, and its report has to win.
            ended = process.poll() is not None
            console = serial.read_text(errors="replace")
            seen = progress(console, seen)
            outcome = result(console)
            if outcome is not None:
                break
            if ended:
                outcome = (False, f"QEMU exited with status {process.returncode} before the guest reported")
                break
        if outcome is None:
            outcome = (False, f"the guest did not report within {timeout} seconds")
        elif outcome[0]:
            # The guest powers off once its writes are on the disk.
            try:
                process.wait(timeout=120)
            except subprocess.TimeoutExpired:
                outcome = (False, "the guest did not power off after the install")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(serial, log)
    passed, said = outcome
    if not passed:
        print(serial.read_text(errors="replace")[-3000:], file=sys.stderr)
        return said
    print(f"PASS (install): {said}")
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--timeout", type=int, default=2700)
    parser.add_argument("--log", type=Path, help="keep the install's serial log here; the installed disk's boot log goes beside it")
    parser.add_argument("--work", type=Path, help="where the installed disk is written (default: a temporary directory)")
    args = parser.parse_args()
    if not args.iso.is_file():
        sys.exit(f"{args.iso}: not a file")
    if shutil.which("qemu-system-x86_64") is None:
        sys.exit("qemu-system-x86_64 is not installed")

    with tempfile.TemporaryDirectory(dir=args.work) as tmp:
        work = Path(tmp)
        disk = work / "installed.raw"
        with disk.open("wb") as image:
            image.truncate(DISK_SIZE)
        problem = install(args.iso, disk, args.timeout, args.log, work)
        if problem:
            print(f"FAIL (install): {problem}", file=sys.stderr)
            return 1
        boot = [sys.executable, str(SCRIPTS / "iso_smoke_boot.py"), str(disk), "--media", "disk"]
        if args.log:
            boot += ["--log", str(args.log.with_name(args.log.stem + "-installed-disk.log"))]
        return subprocess.run(boot).returncode


if __name__ == "__main__":
    raise SystemExit(main())
