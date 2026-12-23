#!/usr/bin/env python3
"""Install from a live ISO in QEMU, hand over to account setup, boot the result.

usage: iso_install_test.py ISO [--second-disk] [--encrypt none|tpm|passphrase]
                           [--skip-missing-disk-check] [--timeout SECONDS]
                           [--log FILE] [--work DIR]

The ISO is booted the way iso_smoke_boot.py boots it, with a blank disk
beside it (and optionally a second disk for /var/home). iso_install_guest.py
then runs inside the live session and does what the installer application does
over D-Bus: starts an install on the target disk(s), hands the screen over to
account setup once the session is moving, and waits for the install to finish.
When it has passed and powered the guest off, the installed disk(s) are booted
and checked.

With --second-disk, three post-install boots run by default:
  1. Both disks attached: /var/home and /home live on disk 2 with Homebrew and
     the test account, root leftovers are cleaned, and no missing-disk banner.
  2. Disk 2 detached: no emergency mode, GDM reaches active with the missing
     home disk banner and MOTD/console message.
  3. Disk 2 re-attached: /var/home and /home mount again and the banner clears.

With --encrypt tpm, a local swtpm emulator is attached to both install and
post-install boots.
"""
from __future__ import annotations

import argparse
import json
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
HOME_DISK_SIZE = 20 * 1024**3
CREDENTIAL = "dakota-install-check"
CONFIG_CREDENTIAL = "dakota-install-config"
POST_CREDENTIAL = "dakota-post-check"
POST_PREFIX = "dakota-post-check:"
POST_PASSED = f"{POST_PREFIX} PASS"
POST_FAILED = f"{POST_PREFIX} FAIL"
POST_END = f"{POST_PREFIX} end"
TEST_PASSPHRASE = "Correct-Horse-Battery-Staple-42!"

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

POST_CHECK_UNIT = f"""[Unit]
Description=Verify the installed multi-disk system and report on the serial port
After=display-manager.service local-fs.target dakota-home-disk-check.service dakota-live-cleanup.service

[Service]
Type=oneshot
TimeoutStartSec=300
StandardOutput=file:/dev/ttyS0
StandardError=file:/dev/ttyS0
LoadCredential={POST_CREDENTIAL}
ExecStart=/usr/bin/bash %d/{POST_CREDENTIAL}
"""


def credentials(config: dict | None = None) -> dict[str, str]:
    """The units and the script the guest's systemd is handed."""
    unit = CHECK_UNIT
    items = {
        "systemd.extra-unit.dakota-install-check.service": unit,
        "systemd.extra-unit.dakota-boot-emergency.service": smoke.EMERGENCY_UNIT,
        "systemd.unit-dropin.graphical.target": "[Unit]\nWants=dakota-install-check.service\n",
        "systemd.unit-dropin.emergency.target": "[Unit]\nWants=dakota-boot-emergency.service\n",
        CREDENTIAL: (SCRIPTS / "iso_install_guest.py").read_text(),
    }
    if config:
        items["systemd.extra-unit.dakota-install-check.service"] = unit.replace(
            f"LoadCredential={CREDENTIAL}\n",
            f"LoadCredential={CREDENTIAL}\nLoadCredential={CONFIG_CREDENTIAL}\n",
        )
        items[CONFIG_CREDENTIAL] = json.dumps(config)
    return items


def target_arguments(disk: Path) -> list[str]:
    """The disk to install on. The serial number gives the installer an
    identity to check before it erases the disk."""
    return ["-drive", f"if=none,id=target,format=raw,file={disk}",
            "-device", "virtio-blk-pci,drive=target,serial=dakota-install-target,bootindex=2"]


def home_arguments(home_disk: Path) -> list[str]:
    """The optional second disk for /var/home."""
    return ["-drive", f"if=none,id=home,format=raw,file={home_disk}",
            "-device", "virtio-blk-pci,drive=home,serial=dakota-install-home,bootindex=3"]


def tpm_arguments(socket_path: Path) -> list[str]:
    """Attach a swtpm TPM 2.0 emulator to QEMU."""
    return [
        "-chardev", f"socket,id=chrtpm,path={socket_path}",
        "-tpmdev", "emulator,id=tpm0,chardev=chrtpm",
        "-device", "tpm-tis,tpmdev=tpm0",
    ]


def start_swtpm(state_dir: Path) -> tuple[subprocess.Popen, Path]:
    if shutil.which("swtpm") is None:
        sys.exit("swtpm is not installed (required for --encrypt tpm)")
    state_dir.mkdir(parents=True, exist_ok=True)
    sock = state_dir / "swtpm.sock"
    sock.unlink(missing_ok=True)
    proc = subprocess.Popen(
        ["swtpm", "socket", "--tpmstate", f"dir={state_dir}",
         "--ctrl", f"type=unixio,path={sock}", "--tpm2", "--log", "level=0"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 10
    while not sock.exists():
        if proc.poll() is not None:
            err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            raise RuntimeError(f"swtpm exited early: {err.strip()}")
        if time.monotonic() >= deadline:
            proc.terminate()
            raise RuntimeError("swtpm socket did not appear within 10s")
        time.sleep(0.1)
    return proc, sock


def stop_swtpm(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def result(console: str) -> tuple[bool, str] | None:
    """(passed, what the guest said), once the guest has reported."""
    if smoke.EMERGENCY in console:
        return False, "the system dropped to emergency mode"
    if guest.END not in console:
        return None
    for line in console.splitlines():
        if guest.PASSED in line:
            return True, line.split(guest.PASSED, 1)[1].strip()
        if guest.FAILED in line:
            return False, line.split(guest.FAILED, 1)[1].strip()
    return False, "the guest ended without a result"


def post_result(console: str) -> tuple[bool, str] | None:
    if smoke.EMERGENCY in console:
        return False, "the system dropped to emergency mode"
    if POST_END not in console:
        return None
    for line in console.splitlines():
        if POST_PASSED in line:
            return True, line.split(POST_PASSED, 1)[1].strip()
        if POST_FAILED in line:
            return False, line.split(POST_FAILED, 1)[1].strip()
    return False, "the guest ended without a post-boot result"


def progress(console: str, seen: int, prefix: str = guest.PREFIX) -> int:
    """Print the guest's report lines that are new since `seen`."""
    lines = [line for line in console.splitlines() if line.startswith(prefix)]
    for line in lines[seen:]:
        print(line, flush=True)
    return len(lines)


def post_check_script(mode: str, encrypted: bool) -> str:
    """Shell check script run inside the installed multi-disk VM."""
    if mode == "both":
        expect_src = "/dev/mapper/home" if encrypted else ""
        return f"""set -uo pipefail
say() {{ echo "{POST_PREFIX} $*"; }}
fail() {{ echo "{POST_FAILED} $*"; echo "{POST_END}"; sync; systemctl poweroff; exit 0; }}
trap 'sync; systemctl poweroff' EXIT

sleep 10
systemctl is-active --quiet display-manager.service || fail "display-manager.service is not active"
FAILED=$(systemctl list-units --failed --no-legend --plain | awk '{{print $1}}' | tr '\\n' ' ')
[ -z "${{FAILED// /}}" ] || fail "failed units: $FAILED"

SRC_VAR_HOME=$(findmnt -rn -o SOURCE /var/home || true)
SRC_HOME=$(findmnt -rn -o SOURCE /home || true)
say "var-home=$SRC_VAR_HOME home=$SRC_HOME"
[ -n "$SRC_VAR_HOME" ] || fail "/var/home is not mounted"
[ -n "$SRC_HOME" ] || fail "/home is not mounted"
ROOT_SRC=$(findmnt -rn -o SOURCE /var || true)
[ "$SRC_VAR_HOME" != "$ROOT_SRC" ] || fail "/var/home is still on the root filesystem ($ROOT_SRC)"
if [ -n "{expect_src}" ]; then
  [ "$SRC_VAR_HOME" = "{expect_src}" ] || fail "expected /var/home from {expect_src}, got $SRC_VAR_HOME"
fi

[ -d /home/linuxbrew ] || fail "/home/linuxbrew missing on second disk"
[ -d /home/testuser ] || fail "/home/testuser missing on second disk"
[ "$(stat -c %d /home/testuser)" = "$(stat -c %d /var/home)" ] || fail "/home/testuser is not on /var/home disk"
[ ! -e /etc/dakota-live-cleanup-pending ] || fail "cleanup marker still exists"
! id live >/dev/null 2>&1 || fail "live user was not removed"
[ ! -e /etc/dconf/profile/gdm ] || fail "unexpected /etc/dconf/profile/gdm when home disk is mounted"

MNT=$(mktemp -d)
mount --bind /var "$MNT" || fail "cannot bind-mount /var"
UNDER_LIVE=$([ -e "$MNT/home/live" ] && echo yes || echo no)
UNDER_BREW=$([ -e "$MNT/home/linuxbrew" ] && echo yes || echo no)
umount "$MNT"
rmdir "$MNT"
[ "$UNDER_LIVE" = "no" ] || fail "hidden root /var/home/live was not cleaned"
[ "$UNDER_BREW" = "no" ] || fail "hidden root /var/home/linuxbrew was not cleaned"

say "lsblk: $(lsblk -ln -o NAME,TYPE,SIZE,MOUNTPOINTS | tr '\\n' ';')"
echo "{POST_PASSED} both-disks-ok ($SRC_VAR_HOME)"
echo "{POST_END}"
"""
    if mode == "missing":
        return f"""set -uo pipefail
say() {{ echo "{POST_PREFIX} $*"; }}
fail() {{ echo "{POST_FAILED} $*"; echo "{POST_END}"; sync; systemctl poweroff; exit 0; }}
trap 'sync; systemctl poweroff' EXIT

sleep 10
systemctl is-active --quiet display-manager.service || fail "display-manager.service is not active without second disk"
! mountpoint -q /var/home || fail "/var/home should not be mounted when second disk is absent"
[ -f /etc/dconf/profile/gdm ] || fail "/etc/dconf/profile/gdm missing"
[ -f /run/dakota-home-missing.db ] || fail "/run/dakota-home-missing.db missing"
[ -f /run/motd.d/99-dakota-home-missing ] || fail "/run/motd.d/99-dakota-home-missing missing"

ENABLED=$(DCONF_PROFILE=/etc/dconf/profile/gdm gsettings get org.gnome.login-screen banner-message-enable 2>&1 || true)
TEXT=$(DCONF_PROFILE=/etc/dconf/profile/gdm gsettings get org.gnome.login-screen banner-message-text 2>&1 || true)
say "banner-enable=$ENABLED banner-text=$TEXT"
[ "$ENABLED" = "true" ] || fail "GDM banner not enabled: $ENABLED"
echo "$TEXT" | grep -qi "home disk" || fail "GDM banner text does not mention missing home disk: $TEXT"

echo "{POST_PASSED} missing-disk-banner-ok"
echo "{POST_END}"
"""
    if mode == "recovered":
        return f"""set -uo pipefail
say() {{ echo "{POST_PREFIX} $*"; }}
fail() {{ echo "{POST_FAILED} $*"; echo "{POST_END}"; sync; systemctl poweroff; exit 0; }}
trap 'sync; systemctl poweroff' EXIT

sleep 10
systemctl is-active --quiet display-manager.service || fail "display-manager.service is not active after recovery"
FAILED=$(systemctl list-units --failed --no-legend --plain | awk '{{print $1}}' | tr '\\n' ' ')
[ -z "${{FAILED// /}}" ] || fail "failed units after recovery: $FAILED"
mountpoint -q /var/home || fail "/var/home did not remount after disk 2 returned"
[ -d /home/testuser ] || fail "/home/testuser missing after recovery"
[ ! -e /etc/dconf/profile/gdm ] || fail "/etc/dconf/profile/gdm was not cleared after recovery"
[ ! -e /run/dakota-home-missing.db ] || fail "/run/dakota-home-missing.db was not cleared after recovery"

echo "{POST_PASSED} recovery-ok"
echo "{POST_END}"
"""
    raise ValueError(f"unknown post-check mode: {mode}")


def run_post_boot(label: str, disk: Path, home_disk: Path | None, mode: str,
                  encrypted: bool, variables: Path, tpm_state: Path | None,
                  log: Path | None, work: Path, timeout: int = 300) -> str:
    code, _ = smoke.firmware()
    serial = work / f"post-{label}.log"
    serial.write_text("")
    extra = []
    if home_disk is not None:
        extra += home_arguments(home_disk)
    swtpm_proc = None
    if tpm_state is not None:
        swtpm_proc, tpm_sock = start_swtpm(tpm_state)
        extra += tpm_arguments(tpm_sock)
    items = {
        "systemd.extra-unit.dakota-post-check.service": POST_CHECK_UNIT,
        "systemd.extra-unit.dakota-boot-emergency.service": smoke.EMERGENCY_UNIT,
        "systemd.unit-dropin.graphical.target": "[Unit]\nWants=dakota-post-check.service\n",
        "systemd.unit-dropin.emergency.target": "[Unit]\nWants=dakota-boot-emergency.service\n",
        POST_CREDENTIAL: post_check_script(mode, encrypted),
    }
    command = smoke.command(disk, "disk", code, variables, serial,
                            extra=extra or None, items=items)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    started = time.monotonic()
    outcome: tuple[bool, str] | None = None
    seen = 0
    try:
        while time.monotonic() - started < timeout:
            time.sleep(2)
            console = serial.read_text(errors="replace")
            seen = progress(console, seen, POST_PREFIX)
            outcome = post_result(console)
            if outcome is not None:
                break
            if process.poll() is not None:
                outcome = (False, f"QEMU exited with status {process.returncode} before reporting")
                break
        if outcome is None:
            outcome = (False, f"the guest did not report within {timeout} seconds")
        elif outcome[0]:
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                outcome = (False, "the guest did not power off after post-boot check")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        stop_swtpm(swtpm_proc)
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(serial, log)
    passed, said = outcome
    if not passed:
        print(serial.read_text(errors="replace")[-3000:], file=sys.stderr)
        return f"{label}: {said}"
    print(f"PASS ({label}): {said}")
    return ""


def install(iso: Path, disk: Path, timeout: int, log: Path | None, work: Path,
            home_disk: Path | None = None, encrypt: str = "none",
            tpm_state: Path | None = None) -> str:
    """Run the install in the guest. Returns "" or what went wrong."""
    code, variables_template = smoke.firmware()
    variables = work / "install-vars.fd"
    shutil.copyfile(variables_template, variables)
    serial = work / "install-serial.log"
    serial.write_text("")
    extra = target_arguments(disk)
    if home_disk is not None:
        extra += home_arguments(home_disk)
    swtpm_proc = None
    if tpm_state is not None:
        swtpm_proc, tpm_sock = start_swtpm(tpm_state)
        extra += tpm_arguments(tpm_sock)
    config = None
    if home_disk is not None or encrypt != "none":
        config = {
            "second_disk": home_disk is not None,
            "encrypt": encrypt,
            "passphrase": TEST_PASSPHRASE if encrypt == "passphrase" else "",
        }
    command = smoke.command(iso, "usb", code, variables, serial,
                            extra=extra, items=credentials(config))
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    started = time.monotonic()
    outcome: tuple[bool, str] | None = None
    seen = 0
    try:
        while time.monotonic() - started < timeout:
            time.sleep(2)
            console = serial.read_text(errors="replace")
            seen = progress(console, seen)
            outcome = result(console)
            if outcome is not None:
                break
            if process.poll() is not None:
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
        stop_swtpm(swtpm_proc)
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
    parser.add_argument("--second-disk", action="store_true", help="attach a second disk and install /var/home on it")
    parser.add_argument("--encrypt", choices=("none", "tpm", "passphrase"), default="none",
                        help="encryption mode for the install (default: none)")
    parser.add_argument("--skip-missing-disk-check", action="store_true",
                        help="skip the detached second disk banner and recovery boots")
    parser.add_argument("--timeout", type=int, default=2700)
    parser.add_argument("--log", type=Path, help="keep the install's serial log here; boot logs go beside it")
    parser.add_argument("--work", type=Path, help="where the installed disk(s) are written (default: a temporary directory)")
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
        home_disk: Path | None = None
        if args.second_disk:
            home_disk = work / "home.raw"
            with home_disk.open("wb") as image:
                image.truncate(HOME_DISK_SIZE)
        tpm_state = (work / "swtpm") if args.encrypt == "tpm" else None
        problem = install(args.iso, disk, args.timeout, args.log, work,
                          home_disk=home_disk, encrypt=args.encrypt,
                          tpm_state=tpm_state)
        if problem:
            print(f"FAIL (install): {problem}", file=sys.stderr)
            return 1
        if not args.second_disk:
            boot = [sys.executable, str(SCRIPTS / "iso_smoke_boot.py"), str(disk), "--media", "disk"]
            if args.log:
                boot += ["--log", str(args.log.with_name(args.log.stem + "-installed-disk.log"))]
            return subprocess.run(boot).returncode
        if args.encrypt == "passphrase":
            print("PASS: passphrase two-disk install verified in-guest (unattended reboot requires interactive passphrase)")
            return 0
        _, variables_template = smoke.firmware()
        variables = work / "post-vars.fd"
        shutil.copyfile(variables_template, variables)
        encrypted = args.encrypt != "none"
        phases = [("both-disks", home_disk, "both")]
        if not args.skip_missing_disk_check:
            phases += [("missing-disk", None, "missing"), ("recovered", home_disk, "recovered")]
        for label, attached_home, mode in phases:
            phase_log = args.log.with_name(f"{args.log.stem}-{label}.log") if args.log else None
            err = run_post_boot(label, disk, attached_home, mode, encrypted,
                                variables, tpm_state, phase_log, work)
            if err:
                print(f"FAIL ({err})", file=sys.stderr)
                return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
