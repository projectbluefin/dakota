"""Choose the installed system's update origin based on GPU hardware.

The unified live ISO is built from the NVIDIA image so NVIDIA machines get
working graphics out of the box while non-NVIDIA machines still boot cleanly.
When installed on a machine without a GPU the NVIDIA driver supports, this
module rewrites the deployed .origin file's container-image-reference to the
matching non-NVIDIA image so the first bootc upgrade automatically rebases to
the lighter image. That includes older NVIDIA cards: the driver does not run
them, and its image blocks nouveau, which does.

Until that upgrade is applied the machine still runs the NVIDIA image, whose
units and module list expect the hardware. hold_nvidia_back() keeps them from
failing in the meantime and has the update run soon after startup.

Nothing here talks to D-Bus, so it runs directly under the unit tests.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

PCI_DEVICES = Path("/sys/bus/pci/devices")
DISPLAY_CLASS = 0x03
NVIDIA_VENDOR = "0x10de"
# The driver's own list of cards, from bluefin-nvidia/nvidia-drivers.bst.
SUPPORTED_GPUS = Path("/usr/share/nvidia/supported-gpus.json")
ORIGIN_KEY = re.compile(r"^(container-image-reference\s*=\s*)(\S+)(.*)$", re.MULTILINE)

# What the NVIDIA image loads and starts without asking whether the hardware
# is there: /etc/modules-load.d/nvidia.conf, and units enabled by preset that
# fail or load the driver by name (which no deny-list stops).
NVIDIA_MODULES = ("nvidia", "nvidia_modeset", "nvidia_drm", "nvidia_uvm")
NVIDIA_UNITS = ("nvidia-cdi-refresh.path", "nvidia-cdi-refresh.service",
                "nvidia-device-nodes.service")
# Only an NVIDIA image has this file, so it tells the two images apart.
NVIDIA_IMAGE_MARKER = "/usr/lib/systemd/system/nvidia-cdi-refresh.service"
DENYLIST = "modprobe.d/dakota-no-nvidia-gpu.conf"
UPDATE_TIMER = "dakota-nvidia-switch.timer"
CLEANUP_UNIT = "dakota-nvidia-switch-cleanup.service"

UPDATE_TIMER_TEXT = f"""[Unit]
Description=Update to the image without NVIDIA drivers soon after startup
ConditionPathExists={NVIDIA_IMAGE_MARKER}

[Timer]
OnBootSec=2min
Unit=uupd.service

[Install]
WantedBy=timers.target
"""

# %s is every path hold_nvidia_back() wrote, this unit included.
CLEANUP_UNIT_TEXT = f"""[Unit]
Description=Remove the settings that kept NVIDIA drivers from loading
ConditionPathExists=!{NVIDIA_IMAGE_MARKER}

[Service]
Type=oneshot
ExecStart=/usr/bin/rm -f %s

[Install]
WantedBy=multi-user.target
"""


def supported_devices(path: Path = SUPPORTED_GPUS) -> set[str] | None:
    """Return the PCI device IDs the image's NVIDIA driver supports.

    NVIDIA lists every card it ever supported. The image has the open kernel
    modules of the current driver branch, so leave out cards that only the
    closed modules drive and cards that moved to a legacy branch. The second
    check matters: legacy cards can be marked as working with the open modules.

    None means the image has no list, as images from before it was added.
    A list without any usable entry raises ValueError; build.py runs this on
    the image, so that fails the ISO build and not an installation.
    """
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    try:
        devices = {chip["devid"].lower() for chip in json.loads(text)["chips"]
                   if "kernelopen" in chip["features"] and "legacybranch" not in chip}
    except (AttributeError, KeyError, TypeError) as e:
        raise ValueError(f"{path}: unexpected format: {e!r}") from e
    if not devices or not all(re.fullmatch("0x[0-9a-f]{4}", device) for device in devices):
        raise ValueError(f"{path}: no valid list of supported devices")
    return devices


def has_supported_gpu(pci_root: Path = PCI_DEVICES,
                      supported_gpus: Path = SUPPORTED_GPUS) -> bool:
    """Return True if the NVIDIA driver supports any display device here.

    One supported card is enough, whatever else is installed. Without a list
    of supported cards every NVIDIA (0x10de) display device counts.

    Covers VGA (0x0300), XGA (0x0301), 3D controllers (0x0302, e.g. Optimus
    laptops), and generic display controllers (0x0380), while ignoring
    non-display NVIDIA PCI functions such as HDMI audio (0x0403).
    """
    if not pci_root.is_dir():
        return False
    supported = supported_devices(supported_gpus)
    for device in sorted(pci_root.iterdir()):
        try:
            class_code = int((device / "class").read_text().strip(), 16)
            if (class_code >> 16) != DISPLAY_CLASS:
                continue
            if (device / "vendor").read_text().strip().lower() != NVIDIA_VENDOR:
                continue
            if supported is None or (device / "device").read_text().strip().lower() in supported:
                return True
        except (OSError, ValueError):
            continue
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


def configure_target(fs_root: str | Path, pci_root: Path = PCI_DEVICES,
                     supported_gpus: Path = SUPPORTED_GPUS) -> list[tuple[str, str]]:
    """Switch deployed .origin files to the non-NVIDIA image without a supported GPU.

    Returns a list of ``(old_ref, new_ref)`` pairs for every origin rewritten.
    """
    if has_supported_gpu(pci_root, supported_gpus):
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


def held_back_paths() -> list[str]:
    """Every path hold_nvidia_back() writes, relative to /etc."""
    units = "systemd/system"
    return [
        DENYLIST,
        *(f"{units}/{unit}" for unit in NVIDIA_UNITS),
        f"{units}/{UPDATE_TIMER}",
        f"{units}/timers.target.wants/{UPDATE_TIMER}",
        f"{units}/{CLEANUP_UNIT}",
        f"{units}/multi-user.target.wants/{CLEANUP_UNIT}",
    ]


def hold_nvidia_back(etc: str | Path = "/etc") -> None:
    """Keep an NVIDIA image quiet on a machine its driver does not support.

    For a system whose origin configure_target() switched: it starts from the
    NVIDIA image and stays on it until the first update is applied. Without
    this, systemd-modules-load and the units in NVIDIA_UNITS fail on every
    start until then, and the driver taints the kernel.

    The modules are deny-listed, which systemd-modules-load skips without an
    error, and the units are masked. A timer starts the update two minutes
    after startup instead of at the updater's next scheduled run. All of it is
    in /etc, which an update carries over, so a unit removes every one of
    these files on the first start of an image that is not an NVIDIA one.
    """
    etc = Path(etc)
    units = etc / "systemd/system"
    for wants in ("timers.target.wants", "multi-user.target.wants"):
        (units / wants).mkdir(parents=True, exist_ok=True)
    (etc / DENYLIST).parent.mkdir(parents=True, exist_ok=True)
    (etc / DENYLIST).write_text(
        "# This computer has no GPU that the NVIDIA driver in the image it was\n"
        f"# installed from supports. {CLEANUP_UNIT} removes this file.\n"
        + "".join(f"blacklist {module}\n" for module in NVIDIA_MODULES))
    (units / UPDATE_TIMER).write_text(UPDATE_TIMER_TEXT)
    (units / CLEANUP_UNIT).write_text(
        CLEANUP_UNIT_TEXT % " ".join(f"/etc/{path}" for path in held_back_paths()))
    links = {units / unit: "/dev/null" for unit in NVIDIA_UNITS}
    links[units / "timers.target.wants" / UPDATE_TIMER] = f"../{UPDATE_TIMER}"
    links[units / "multi-user.target.wants" / CLEANUP_UNIT] = f"../{CLEANUP_UNIT}"
    for link, target in links.items():
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
