#!/usr/bin/env python3
"""Installed-system bootc lifecycle harness (#1926).

Installs the baseline image (default :stable) to a disk, then boots through
four phases in QEMU (baseline -> staged -> upgraded -> rollback), injecting
each phase's probe as a systemd credential so no SSH keys or guest login are
needed. Every phase captures `bootc status --format=json` and the ESP's BLS
entries on the serial console; scripts/bootc_lifecycle.py validates them.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bootc_lifecycle as lifecycle  # noqa: E402
import iso_smoke_boot  # noqa: E402

PROBE_CREDENTIAL = "dakota-lifecycle-probe"
STATUS_BEGIN = "DAKOTA_LIFECYCLE_STATUS_BEGIN"
STATUS_END = "DAKOTA_LIFECYCLE_STATUS_END"
BLS_BEGIN = "DAKOTA_LIFECYCLE_BLS_BEGIN"
BLS_END = "DAKOTA_LIFECYCLE_BLS_END"
PHASE_OK = "DAKOTA_LIFECYCLE_PHASE_OK"
PHASE_FAIL = "DAKOTA_LIFECYCLE_FAIL"
FAIL_SIGNATURES = (
    iso_smoke_boot.EMERGENCY,
    "Entering emergency mode",
    "Kernel panic",
    "Dracut Emergency Shell",
)
# Exit status when both images are the same. Not 2, which argparse uses for bad
# arguments: a caller must not take those for a skip.
EXIT_SKIPPED = 77
PHASES = ("baseline", "staged", "upgraded", "rollback")
# On bootc composefs + systemd-boot, a staged deployment's BLS entry is written
# during shutdown finalization, so before reboot only the booted entry exists.
PHASE_BLS_SLOTS: dict[str, tuple[str, ...]] = {
    "baseline": ("booted",),
    "staged": ("booted",),
    "upgraded": ("booted", "rollback"),
    "rollback": ("booted",),
}
SUDO = ["sudo"] if os.geteuid() != 0 else []


def run_capture(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, text=True, capture_output=True, check=True, **kwargs)


def run_stream(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, text=True, check=True, **kwargs)


def skopeo_digest(ref: str) -> str:
    out = run_capture(["skopeo", "inspect", "--no-tags", f"docker://{ref}"]).stdout
    return json.loads(out)["Digest"]


def probe_script(phase: str, candidate: str) -> str:
    """Bash probe executed inside the guest via systemd LoadCredential."""
    q_candidate = shlex.quote(candidate)
    q_phase = shlex.quote(phase)
    return "\n".join([
        "#!/usr/bin/bash",
        "set -euo pipefail",
        f'fail() {{ echo "{PHASE_FAIL}: $*" > /dev/ttyS0; sync; systemctl poweroff --no-block || true; exit 1; }}',
        "status_tmp=$(mktemp)",
        "trap 'rm -f \"$status_tmp\"' EXIT",
        f'if [ {q_phase} = staged ]; then',
        f'  bootc switch {q_candidate} > /dev/ttyS0 2>&1 || fail "bootc switch failed"',
        "fi",
        'if ! bootc status --format=json > "$status_tmp" 2> "${status_tmp}.err"; then',
        '  cat "${status_tmp}.err" > /dev/ttyS0 || true',
        '  rm -f "${status_tmp}.err"',
        '  fail "bootc status failed"',
        "fi",
        'if [ -s "${status_tmp}.err" ]; then cat "${status_tmp}.err" > /dev/ttyS0 || true; fi',
        'rm -f "${status_tmp}.err"',
        f"echo '{STATUS_BEGIN}' > /dev/ttyS0",
        'cat "$status_tmp" > /dev/ttyS0',
        "echo '' > /dev/ttyS0",
        f"echo '{STATUS_END}' > /dev/ttyS0",
        f"echo '{BLS_BEGIN}' > /dev/ttyS0",
        "seen_roots=''",
        "for candidate_root in "
        "$(bootctl --print-esp-path 2>/dev/null || true) "
        "$(bootctl --print-boot-path 2>/dev/null || true) "
        "/boot/efi /efi /boot; do",
        '  [ -d "$candidate_root/loader/entries" ] || continue',
        '  real_root="$(readlink -f "$candidate_root" || printf "%s" "$candidate_root")"',
        '  case " $seen_roots " in *" $real_root "*) continue ;; esac',
        '  seen_roots="$seen_roots $real_root"',
        '  for f in "$real_root"/loader/entries/*.conf; do',
        '    [ -f "$f" ] || continue',
        '    echo "=== ENTRY $f ===" > /dev/ttyS0',
        '    cat "$f" > /dev/ttyS0',
        "    echo '=== END ===' > /dev/ttyS0",
        "    for p in $(sed -n 's/^linux[[:space:]]\\+//p; s/^initrd[[:space:]]\\+//p' \"$f\"); do",
        '      if [ -e "$real_root$p" ] || [ -e "/boot/efi$p" ] || [ -e "/efi$p" ] || [ -e "/boot$p" ]; then',
        '        echo "STAT $f $p present" > /dev/ttyS0',
        "      else",
        '        echo "STAT $f $p missing" > /dev/ttyS0',
        "      fi",
        "    done",
        "  done",
        "done",
        f"echo '{BLS_END}' > /dev/ttyS0",
        f'if [ {q_phase} = upgraded ]; then',
        '  bootc rollback > /dev/ttyS0 2>&1 || fail "bootc rollback failed"',
        "fi",
        f"echo '{PHASE_OK}' > /dev/ttyS0",
        "sync",
        "systemctl poweroff --no-block",
        "",
    ])


def guest_unit(phase: str, candidate: str) -> dict[str, str]:
    """Systemd credentials that run one lifecycle phase inside the guest."""
    unit = "\n".join([
        "[Unit]",
        "Description=Dakota installed lifecycle probe",
        "Wants=network-online.target",
        "After=network-online.target multi-user.target",
        "",
        "[Service]",
        "Type=oneshot",
        "StandardOutput=file:/dev/ttyS0",
        "StandardError=file:/dev/ttyS0",
        "TimeoutStartSec=600",
        f"LoadCredential={PROBE_CREDENTIAL}",
        f"ExecStart=/usr/bin/bash %d/{PROBE_CREDENTIAL}",
        "",
    ])
    return {
        "systemd.extra-unit.dakota-lifecycle.service": unit,
        "systemd.extra-unit.dakota-boot-emergency.service": iso_smoke_boot.EMERGENCY_UNIT,
        "systemd.unit-dropin.graphical.target": "[Unit]\nWants=dakota-lifecycle.service\n",
        "systemd.unit-dropin.emergency.target": "[Unit]\nWants=dakota-boot-emergency.service\n",
        PROBE_CREDENTIAL: probe_script(phase, candidate),
    }


def qemu_command(disk: Path, code: str, variables: Path, serial: Path, phase: str,
                 candidate: str) -> list[str]:
    return [
        "qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host",
        "-smp", "4", "-m", "6G",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={variables}",
        "-drive", f"if=none,id=disk,format=raw,file={disk}",
        "-device", "virtio-blk-pci,drive=disk,bootindex=1",
        # Outbound user-mode network lets bootc switch reach GHCR.
        "-nic", "user",
        *iso_smoke_boot.credentials(guest_unit(phase, candidate)),
        "-display", "none", "-monitor", "none", "-serial", f"file:{serial}",
        "-no-reboot",
    ]


def extract_between(text: str, begin: str, end: str) -> str | None:
    if begin not in text or end not in text:
        return None
    return text.split(begin, 1)[1].split(end, 1)[0].strip()


def boot_phase(disk: Path, work: Path, evidence: Path, phase: str,
               candidate: str, baseline_digest: str, candidate_digest: str,
               timeout: int, code: str, firmware_vars: Path) -> tuple[bool, str]:
    serial = work / f"{phase}-serial.log"
    qemu_stderr = work / f"{phase}-qemu.stderr"
    serial.touch()
    with qemu_stderr.open("w") as stderr_file:
        proc = subprocess.Popen(
            qemu_command(disk, code, firmware_vars, serial, phase, candidate),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
            text=True,
        )
        try:
            deadline = time.monotonic() + timeout
            phase_ok = False
            while time.monotonic() < deadline:
                text = serial.read_text(errors="replace")
                for sig in FAIL_SIGNATURES:
                    if sig in text:
                        return False, f"serial shows failed boot: {sig}"
                if PHASE_FAIL in text:
                    return False, text.split(PHASE_FAIL, 1)[1].splitlines()[0].strip(" :")
                if PHASE_OK in text:
                    phase_ok = True
                    break
                if proc.poll() is not None:
                    # Do one final read in case PHASE_OK/PHASE_FAIL flushed right before exit.
                    text = serial.read_text(errors="replace")
                    for sig in FAIL_SIGNATURES:
                        if sig in text:
                            return False, f"serial shows failed boot: {sig}"
                    if PHASE_FAIL in text:
                        return False, text.split(PHASE_FAIL, 1)[1].splitlines()[0].strip(" :")
                    if PHASE_OK in text:
                        phase_ok = True
                        break
                    stderr_file.flush()
                    err = qemu_stderr.read_text(errors="replace").strip()
                    detail = f": {err[-400:]}" if err else ""
                    return False, f"QEMU exited early ({proc.returncode}){detail}"
                time.sleep(2)
            else:
                return False, f"phase {phase} did not report within {timeout}s"

            if phase_ok:
                # Let the guest finish `sync && systemctl poweroff` cleanly so
                # btrfs/ESP metadata for staged/rollback deployments persists.
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    print(f"warning: phase {phase} guest did not power off within 120s", file=sys.stderr)

            text = serial.read_text(errors="replace")
            status_raw = extract_between(text, STATUS_BEGIN, STATUS_END)
            bls_raw = extract_between(text, BLS_BEGIN, BLS_END)
            if not status_raw or not bls_raw:
                return False, f"phase {phase} did not emit status JSON and BLS listing"
            (evidence / f"phase-{phase}.json").write_text(status_raw + "\n")
            (evidence / f"bls-{phase}.txt").write_text(bls_raw + "\n")

            ok, reason = lifecycle.validate_phase_transition(
                phase, status_raw,
                baseline_digest=baseline_digest,
                candidate_digest=candidate_digest,
                candidate_image=candidate,
            )
            if not ok:
                return False, reason
            ok, reason = lifecycle.validate_bootmgr_entries(
                status_raw, bls_raw, PHASE_BLS_SLOTS[phase]
            )
            if not ok:
                return False, reason
            return True, reason
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            shutil.copyfile(serial, evidence / f"serial-{phase}.log")


def record_phase(evidence: Path, phase: str, status: str, reason: str) -> None:
    (evidence / f"lifecycle-{phase}.json").write_text(
        json.dumps({"phase": phase, "status": status, "reason": reason}, indent=2) + "\n"
    )


def install_baseline_disk(baseline_ref: str, work: Path) -> Path:
    disk = work / "bootable.raw"
    if not disk.exists():
        run_stream(["fallocate", "-l", "30G", str(disk)])
    run_stream([*SUDO, "podman", "pull", "--quiet", baseline_ref])
    run_stream([*SUDO, "podman", "tag", baseline_ref, "localhost/dakota:latest"])
    try:
        run_stream(
            ["just", "generate-bootable-image", "default"],
            cwd=ROOT,
            env={**os.environ, "BUILD_BASE_DIR": str(work)},
        )
    finally:
        subprocess.run(
            [*SUDO, "podman", "rmi", "-f", "localhost/dakota:latest", baseline_ref],
            check=False,
            capture_output=True,
        )
    if SUDO:
        run_stream([*SUDO, "chown", f"{os.getuid()}:{os.getgid()}", str(disk)])
    return disk


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="ghcr.io/projectbluefin/dakota:stable")
    parser.add_argument("--candidate", required=True,
                        help="Candidate image reference (tag or @sha256: digest)")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(argv)

    if not Path("/dev/kvm").exists():
        print("ERROR: no /dev/kvm on this runner; installed lifecycle needs KVM", file=sys.stderr)
        return 1
    args.evidence.mkdir(parents=True, exist_ok=True)

    baseline_digest = skopeo_digest(args.baseline)
    candidate_digest = skopeo_digest(args.candidate)
    (args.evidence / "digests.json").write_text(json.dumps({
        "baseline": args.baseline, "baseline_digest": baseline_digest,
        "candidate": args.candidate, "candidate_digest": candidate_digest,
    }, indent=2) + "\n")
    if baseline_digest == candidate_digest:
        # Utah's rule: an identical candidate is a deliberate skip, not a pass.
        (args.evidence / "lifecycle-summary.json").write_text(json.dumps({
            "status": "SKIPPED", "reason": "candidate digest equals baseline digest",
        }, indent=2) + "\n")
        print("LIFECYCLE_SKIPPED: candidate equals baseline")
        return EXIT_SKIPPED

    code, vars_template = iso_smoke_boot.firmware()
    baseline_pinned = f"{lifecycle.image_repository(args.baseline)}@{baseline_digest}"

    with tempfile.TemporaryDirectory(prefix="dakota-lifecycle-") as directory:
        work = Path(directory)
        firmware_vars = work / "vars.fd"
        shutil.copyfile(vars_template, firmware_vars)
        disk = install_baseline_disk(baseline_pinned, work)
        for phase in PHASES:
            ok, reason = boot_phase(
                disk, work, args.evidence, phase, args.candidate,
                baseline_digest, candidate_digest, args.timeout,
                code, firmware_vars,
            )
            record_phase(args.evidence, phase, "PASS" if ok else "FAIL", reason)
            print(f"{'PASS' if ok else 'FAIL'} {phase}: {reason}", file=sys.stderr if not ok else sys.stdout)
            if not ok:
                break
        disk.unlink(missing_ok=True)

    summary = lifecycle.generate_lifecycle_summary(args.evidence)
    print(f"Lifecycle status: {summary['status']}")
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
