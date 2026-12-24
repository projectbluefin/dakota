#!/usr/bin/env python3
"""Validate `bootc status --format=json` and systemd-boot BLS lifecycle phases.

Dakota port of utah's lifecycle rules (#1926): baseline -> staged -> upgraded
-> rollback, plus BLS entry matching by composefs verity digest (the key
Dakota's systemd-boot Type #1 entries carry). Pure stdlib, no host tools.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict
import json
from pathlib import Path
import sys
from typing import Any


@dataclass(frozen=True)
class DeploymentInfo:
    slot: str
    image: str
    digest: str
    composefs_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LoaderEntry:
    filename: str
    fields: dict[str, str]
    missing_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "fields": dict(self.fields),
            "missing_paths": list(self.missing_paths),
        }


def image_repository(ref: str) -> str:
    ref = ref.strip().split("@", 1)[0]
    head, sep, last = ref.rpartition("/")
    if ":" in last:
        last = last.split(":", 1)[0]
    return f"{head}{sep}{last}"


def _extract_slot(slot: str, entry: dict[str, Any] | None) -> DeploymentInfo | None:
    if not isinstance(entry, dict):
        return None
    img = entry.get("image")
    if not isinstance(img, dict):
        return None
    ref = img.get("image")
    image = ref.get("image", "") if isinstance(ref, dict) else (ref if isinstance(ref, str) else "")
    digest = (
        img.get("imageDigest") or img.get("image_digest") or img.get("digest")
        or entry.get("imageDigest") or entry.get("image_digest") or ""
    )
    composefs = entry.get("composefs") or entry.get("Composefs") or {}
    verity = composefs.get("verity") or composefs.get("Verity") if isinstance(composefs, dict) else None
    return DeploymentInfo(slot=slot, image=str(image), digest=str(digest),
                          composefs_digest=str(verity) if verity else None)


def parse_bootc_status(raw: str | dict[str, Any]) -> dict[str, DeploymentInfo]:
    data = json.loads(raw) if isinstance(raw, str) else raw
    host = data.get("status", data) if isinstance(data, dict) else None
    if not isinstance(host, dict):
        raise ValueError("invalid bootc status structure")
    slots: dict[str, DeploymentInfo] = {}
    for slot in ("booted", "staged", "rollback"):
        dep = _extract_slot(slot, host.get(slot))
        if dep is not None:
            slots[slot] = dep
    return slots


def parse_loader_listing(text: str) -> list[LoaderEntry]:
    """Parse '=== ENTRY <path> ===' blocks with optional 'STAT <path> missing' lines."""
    entries: list[LoaderEntry] = []
    name: str | None = None
    fields: dict[str, str] = {}
    missing: list[str] = []
    in_body = False
    for line in text.splitlines():
        if line.startswith("=== ENTRY "):
            if name is not None:
                entries.append(LoaderEntry(name, fields, tuple(missing)))
            name = line[len("=== ENTRY "):].strip().removesuffix("===").strip()
            fields, missing, in_body = {}, [], True
            continue
        if line.strip() == "=== END ===":
            in_body = False
            continue
        if name is None:
            continue
        if line.startswith("STAT "):
            parts = line.split(maxsplit=3)
            if len(parts) == 4 and parts[3] == "missing":
                missing.append(parts[2])
            continue
        if in_body:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key, sep, value = stripped.partition(" ")
            if sep and key not in fields:
                fields[key] = value.strip()
    if name is not None:
        entries.append(LoaderEntry(name, fields, tuple(missing)))
    return entries


def composefs_key(options: str) -> str | None:
    for token in options.split():
        key, sep, value = token.partition("=")
        if not sep:
            continue
        if key == "composefs":
            return value.lstrip("?") or None
        if key == "composefs.digest":
            return value.lstrip("?").split("-sha512-12:", 1)[-1] or None
    return None


def validate_bootmgr_entries(status: str | dict[str, Any], listing: str,
                             slots: tuple[str, ...] = ("booted", "staged", "rollback")) -> tuple[bool, str]:
    deployments = parse_bootc_status(status)
    entries = parse_loader_listing(listing)
    failures: list[str] = []
    if "booted" not in deployments:
        failures.append("No booted deployment in bootc status")
    unparseable = [e.filename for e in entries if composefs_key(e.fields.get("options", "")) is None]
    if unparseable:
        failures.append(f"BLS entries without a composefs karg: {', '.join(unparseable)}")
    by_key: dict[str, list[LoaderEntry]] = {}
    for entry in entries:
        key = composefs_key(entry.fields.get("options", ""))
        if key:
            by_key.setdefault(key, []).append(entry)
    for slot in slots:
        dep = deployments.get(slot)
        if dep is None:
            continue
        key = dep.composefs_digest
        if not key:
            failures.append(f"{slot} deployment has no composefs verity digest to match BLS entries")
            continue
        matching = by_key.get(key, [])
        if not matching:
            failures.append(f"No BLS entry found for {slot} deployment (composefs digest {key})")
            continue
        entry = matching[0]
        if not entry.fields.get("linux"):
            failures.append(f"BLS entry '{entry.filename}' for {slot} has no 'linux' line")
        if not entry.fields.get("initrd") and not entry.fields.get("options"):
            failures.append(f"BLS entry '{entry.filename}' for {slot} has neither 'initrd' nor 'options'")
        if entry.missing_paths:
            failures.append(f"BLS entry '{entry.filename}' for {slot} points at missing files: {list(entry.missing_paths)}")
    if failures:
        return False, "; ".join(failures)
    return True, f"All {len(slots)} expected deployments have a valid composefs BLS entry"


def validate_phase_transition(phase: str, status: str | dict[str, Any],
                              baseline_digest: str | None = None,
                              candidate_digest: str | None = None,
                              candidate_image: str | None = None) -> tuple[bool, str]:
    deployments = parse_bootc_status(status)
    booted, staged, rollback = (deployments.get(s) for s in ("booted", "staged", "rollback"))

    if phase == "baseline":
        if not booted or not booted.digest:
            return False, "No booted deployment with an image digest at baseline"
        if baseline_digest and booted.digest != baseline_digest:
            return False, f"Baseline booted '{booted.digest}' != expected '{baseline_digest}'"
        return True, f"Baseline active with digest {booted.digest}"

    if phase == "staged":
        if not booted:
            return False, "No booted deployment during staging"
        if baseline_digest and booted.digest != baseline_digest:
            return False, f"Booted digest changed before reboot (expected {baseline_digest}, got {booted.digest})"
        if not staged:
            return False, "No staged deployment after bootc switch"
        if candidate_image and image_repository(candidate_image) != image_repository(staged.image):
            return False, f"Staged image '{staged.image}' is not from candidate '{candidate_image}'"
        _, pinned, pinned_digest = (candidate_image or "").partition("@")
        if pinned and staged.digest != pinned_digest:
            return False, f"Staged digest '{staged.digest}' does not match candidate '{pinned_digest}'"
        if candidate_digest and staged.digest != candidate_digest:
            return False, f"Staged digest '{staged.digest}' does not match candidate '{candidate_digest}'"
        if baseline_digest and staged.digest == baseline_digest:
            return False, f"Staged digest {staged.digest} is the baseline digest; nothing was upgraded"
        return True, f"Upgrade staged with digest {staged.digest}"

    if phase == "upgraded":
        if not booted:
            return False, "No booted deployment after upgrade reboot"
        if candidate_digest and booted.digest != candidate_digest:
            return False, f"Upgraded boot failed: booted '{booted.digest}' != candidate '{candidate_digest}'"
        if not rollback:
            return False, "Rollback deployment missing after upgrade"
        if baseline_digest and rollback.digest != baseline_digest:
            return False, f"Rollback slot '{rollback.digest}' does not point to baseline '{baseline_digest}'"
        return True, f"Upgraded deployment active with digest {booted.digest}"

    if phase == "rollback":
        if not booted:
            return False, "No booted deployment after rollback reboot"
        if baseline_digest and booted.digest != baseline_digest:
            return False, f"Rollback booted '{booted.digest}' != baseline '{baseline_digest}'"
        return True, f"Rollback restored baseline {booted.digest}"

    return False, f"Unknown lifecycle phase: {phase}"


def generate_lifecycle_summary(evidence_dir: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {"status": "PASS", "phases": {}}
    for phase in ("baseline", "staged", "upgraded", "rollback"):
        record = evidence_dir / f"lifecycle-{phase}.json"
        if not record.is_file():
            summary["status"] = "FAIL"
            summary["phases"][phase] = {"status": "MISSING"}
            continue
        data = json.loads(record.read_text())
        summary["phases"][phase] = data
        if data.get("status") != "PASS":
            summary["status"] = "FAIL"
    (evidence_dir / "lifecycle-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_phase = sub.add_parser("validate-phase")
    p_phase.add_argument("phase", choices=("baseline", "staged", "upgraded", "rollback"))
    p_phase.add_argument("--status", required=True)
    p_phase.add_argument("--baseline-digest")
    p_phase.add_argument("--candidate-digest")
    p_phase.add_argument("--candidate-image")
    p_bls = sub.add_parser("validate-bootmgr")
    p_bls.add_argument("--status", required=True)
    p_bls.add_argument("--listing", required=True)
    p_bls.add_argument("--slots", default="booted,staged,rollback")
    p_sum = sub.add_parser("summary")
    p_sum.add_argument("--evidence-dir", required=True, type=Path)
    args = parser.parse_args(argv)

    if args.command == "validate-phase":
        raw = sys.stdin.read() if args.status == "-" else Path(args.status).read_text()
        ok, msg = validate_phase_transition(args.phase, raw, args.baseline_digest,
                                            args.candidate_digest, args.candidate_image)
        print(f"{'PASS' if ok else 'FAIL'}: {msg}", file=sys.stderr if not ok else sys.stdout)
        return 0 if ok else 1
    if args.command == "validate-bootmgr":
        status = sys.stdin.read() if args.status == "-" else Path(args.status).read_text()
        listing = sys.stdin.read() if args.listing == "-" else Path(args.listing).read_text()
        slots = tuple(s.strip() for s in args.slots.split(",") if s.strip())
        ok, msg = validate_bootmgr_entries(status, listing, slots)
        print(f"{'PASS' if ok else 'FAIL'}: {msg}", file=sys.stderr if not ok else sys.stdout)
        return 0 if ok else 1
    if args.command == "summary":
        summary = generate_lifecycle_summary(args.evidence_dir)
        print(f"Lifecycle status: {summary['status']}")
        return 0 if summary["status"] == "PASS" else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
