"""Choose the installed system's update origin based on GPU hardware.

The unified live ISO is built from the NVIDIA image so NVIDIA machines get
working graphics out of the box while non-NVIDIA machines still boot cleanly.
When installed on a machine without an NVIDIA GPU, this module rewrites the
deployed .origin file's container-image-reference to the matching non-NVIDIA
image so the first bootc upgrade automatically rebases to the lighter image.

Nothing here talks to D-Bus, so it runs directly under the unit tests.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

PCI_DEVICES = Path("/sys/bus/pci/devices")
DISPLAY_CLASS = 0x03
NVIDIA_VENDOR = "0x10de"
ORIGIN_KEY = re.compile(r"^(container-image-reference\s*=\s*)(\S+)(.*)$", re.MULTILINE)


def has_nvidia_gpu(pci_root: Path = PCI_DEVICES) -> bool:
    """Return True if any PCI display-class device (0x03xxxx) is NVIDIA (0x10de).

    Covers VGA (0x0300), XGA (0x0301), 3D controllers (0x0302, e.g. Optimus
    laptops), and generic display controllers (0x0380), while ignoring
    non-display NVIDIA PCI functions such as HDMI audio (0x0403).
    """
    if not pci_root.is_dir():
        return False
    for device in sorted(pci_root.iterdir()):
        try:
            class_code = int((device / "class").read_text().strip(), 16)
            if (class_code >> 16) != DISPLAY_CLASS:
                continue
            vendor = (device / "vendor").read_text().strip().lower()
        except (OSError, ValueError):
            continue
        if vendor == NVIDIA_VENDOR:
            return True
    return False


def non_nvidia_reference(reference: str) -> str:
    """Return the non-NVIDIA counterpart of an OCI image reference.

    Only strips ``-nvidia`` (or ``-nvidia-open``) from the repository name
    (the final path segment before ``:tag`` or ``@digest``). Already
    non-NVIDIA references are returned unchanged.
    """
    prefix, sep, rest = reference.rpartition("://")
    transport = prefix + sep if sep else ""
    base, slash, tail = rest.rpartition("/")
    if not slash:
        return reference
    # Split repo name from :tag or @digest without touching registry ports.
    split_at = len(tail)
    for marker in ("@", ":"):
        pos = tail.find(marker)
        if pos != -1 and pos < split_at:
            split_at = pos
    repo, suffix = tail[:split_at], tail[split_at:]
    stripped = re.sub(r"-nvidia(?:-open)?(?=-|$)", "", repo, count=1)
    if not stripped or stripped == repo:
        return reference
    return f"{transport}{base}/{stripped}{suffix}"


def rewrite_origin(text: str) -> tuple[str, str, str] | None:
    """Rewrite container-image-reference in a bootc .origin file for non-NVIDIA.

    Returns ``(new_text, old_ref, new_ref)`` when the reference changes, or
    ``None`` when no change is needed.
    """
    match = ORIGIN_KEY.search(text)
    if not match:
        return None
    old_ref = match.group(2)
    new_ref = non_nvidia_reference(old_ref)
    if new_ref == old_ref:
        return None
    replacement = f"{match.group(1)}{new_ref}{match.group(3)}"
    new_text = text[:match.start()] + replacement + text[match.end():]
    return new_text, old_ref, new_ref


def configure_target(fs_root: str | Path, pci_root: Path = PCI_DEVICES) -> list[tuple[str, str]]:
    """Switch deployed .origin files to the non-NVIDIA image on non-NVIDIA hardware.

    Returns a list of ``(old_ref, new_ref)`` pairs for every origin rewritten.
    """
    if has_nvidia_gpu(pci_root):
        return []
    deploy_root = Path(fs_root) / "state/deploy"
    if not deploy_root.is_dir():
        return []
    changes: list[tuple[str, str]] = []
    for path in sorted(deploy_root.glob("*/*.origin")):
        result = rewrite_origin(path.read_text())
        if result is None:
            continue
        new_text, old_ref, new_ref = result
        mode = path.stat().st_mode & 0o7777
        tmp = path.with_name(f".{path.name}.new")
        tmp.write_text(new_text)
        tmp.chmod(mode)
        os.replace(tmp, path)
        changes.append((old_ref, new_ref))
    return changes
