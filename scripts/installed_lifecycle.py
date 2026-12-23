#!/usr/bin/env python3
"""Installed-system bootc lifecycle harness (#1926).

Installs the current :testing baseline to a disk, then boots through four
phases in QEMU (baseline -> staged -> upgraded -> rollback), injecting each
phase's probe as a systemd credential so no SSH keys or guest login are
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

FIRMWARE = iso_smoke_boot.firmware
STATUS_BEGIN = "DAKOTA_LIFECYCLE_STATUS_BEGIN"
STATUS_END = "DAKOTA_LIFECYCLE_STATUS_END"
BLS_BEGIN = "DAKOTA_LIFECYCLE_BLS_BEGIN"
BLS_END = "DAKOTA_LIFECYCLE_BLS_END"
PHASE_OK = "DAKOTA_LIFECYCLE_PHASE_OK"
PHASE_FAIL = "DAKOTA_LIFECYCLE_FAIL"
FAIL_SIGNATURES = ("Entering emergency mode", "Kernel panic", "Dracut Emergency Shell")
PHASES = ("baseline", "staged", "upgraded", "rollback")


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(command, text=True, capture_output=True, check=True, **kwargs)


def skopeo_digest(ref: str) -> str:
    out = run(["skopeo", "inspect", "--no-tags", f"docker://{ref}"]).stdout
    return json.loads(out)["Digest"]


def guest_unit(phase: str, candidate: str) -> dict[str, str]:
    """Systemd credentials that run one lifecycle phase inside the guest."""
    q_candidate = shlex.quote(candidate)
    q_phase = shlex.quote(phase)
    script = "\n".join([
        "set -euo pipefail",
        "fail() { echo '" + PHASE_FAIL + ": $*' > /dev/ttyS0; exit 1; }",
        f'if [ "{q_phase}" = staged ]; then',
        f'  bootc switch {q_candidate} || fail "bootc switch failed"',
        "fi",
        f"echo '{STATUS_BEGIN}' > /dev/ttyS0",
        "bootc status --format=json > /dev/ttyS0 || fail 'bootc status failed'",
        f"echo '{STATUS_END}' > /dev/ttyS0",
        f"echo '{BLS_BEGIN}' > /dev/ttyS0",
        "for f in /boot/loader/entries/*.conf; do",
        "  [ -f \"$f\" ] || continue",
        "  echo \"=== ENTRY $f ===\" > /dev/ttyS0",
        "  cat \"$f\" > /dev/ttyS0",
        "  echo '=== END ===' > /dev/ttyS0",
        "  for p in $(sed -n 's/^linux //p; s/^initrd //p' \"$f\"); do",
        '    if [ -e "/boot/efi$p" ] || [ -e "/boot$p" ]; then',
        '      echo "STAT $f $p present" > /dev/ttyS0',
        "    else",
        '      echo "STAT $f $p missing" > /dev/ttyS0',
        "    fi",
        "  done",
        "done",
        f"echo '{BLS_END}' > /dev/ttyS0",
        f'if [ "{q_phase}" = upgraded ]; then',
        '  bootc rollback || fail "bootc rollback failed"',
        "fi",
        f"echo '{PHASE_OK}' > /dev/ttyS0",
    ])
    # systemd's shell quoting for ExecStart: wrap in single quotes, doubling
    # any inner single quotes (none appear in our generated script).
    unit = "\n".join([
        "[Unit]",
        "Description=Dakota installed lifecycle probe",
        "After=multi-user.target graphical.target",
        "Requires=multi-user.target",
        "",
        "[Service]",
        "Type=oneshot",
        "StandardOutput=file:/dev/ttyS0",
        "TimeoutStartSec=600",
        "ExecStart=/usr/bin/bash -c '" + script.replace("'", "'\\''") + "'",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
    ])
    return {
        "systemd.extra-unit.dakota-lifecycle.service": unit,
        "systemd.unit-dropin.multi-user.target": "[Unit]\nWants=dakota-lifecycle.service\n",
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
               timeout: int) -> tuple[bool, str]:
    code, firmware_vars = FIRMWARE
    serial = work / f"{phase}-serial.log"
    serial.touch()
    proc = subprocess.Popen(
        qemu_command(disk, code, firmware_vars, serial, phase, candidate),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = serial.read_text(errors="replace")
            for sig in FAIL_SIGNATURES:
                if sig in text:
                    return False, f"serial shows failed boot: {sig}"
            if PHASE_FAIL in text:
                return False, text.split(PHASE_FAIL, 1)[1].splitlines()[0].strip(" :")
            if PHASE_OK in text:
                break
            if proc.poll() is not None:
                return False, f"QEMU exited early ({proc.returncode})"
            time.sleep(2)
        else:
            return False, f"phase {phase} did not report within {timeout}s"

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
        ok, reason = lifecycle.validate_bootmgr_entries(status_raw, bls_raw)
        if not ok:
            return False, reason
        return True, reason
    finally:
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
        run(["fallocate", "-l", "30G", str(disk)])
    run(["sudo", "podman", "pull", "--quiet", baseline_ref])
    run(["sudo", "podman", "tag", baseline_ref, "localhost/dakota:latest"])
    try:
        run(["just", "generate-bootable-image", "default"], cwd=ROOT,
            env={**os.environ, "BUILD_BASE_DIR": str(work)})
    finally:
        subprocess.run(["sudo", "podman", "rmi", "-f", "localhost/dakota:latest", baseline_ref],
                       check=False, capture_output=True)
    run(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", str(disk)])
    return disk


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="ghcr.io/projectbluefin/dakota:testing")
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
            "status": "SKIPPED", "reason": "candidate digest equals baseline :testing digest",
        }, indent=2) + "\n")
        print("LIFECYCLE_SKIPPED: candidate equals baseline :testing")
        return 2

    with tempfile.TemporaryDirectory(prefix="dakota-lifecycle-") as directory:
        work = Path(directory)
        disk = install_baseline_disk(f"{args.baseline.split(':')[0]}@{baseline_digest}", work)
        for phase in PHASES:
            ok, reason = boot_phase(disk, work, args.evidence, phase, args.candidate,
                                    baseline_digest, candidate_digest, args.timeout)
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
