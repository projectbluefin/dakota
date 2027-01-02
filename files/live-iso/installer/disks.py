"""Which disks Bluefin can be installed on, and how one is partitioned.

The install daemon is the only judge of that: it lists the disks for the
application, and checks the chosen one again before it erases anything.
Nothing here talks to D-Bus, so it runs under the unit tests.

Three sources, each for what it knows best. systemd-repart partitions the
disk, so it says which devices it can partition. lsblk says what is on
them. The daemon says which ones the live session runs from.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import dataclass

# What the message below says, in the units disks are sold in.
MIN_BYTES = 10 * 1000**3
LSBLK_COLUMNS = "NAME,TYPE,SIZE,RO,MODEL,SERIAL,WWN,TRAN,PTTYPE,FSTYPE"
# NAME is what makes lsblk print a tree: without it the JSON is a flat list.
RELEASE_COLUMNS = "NAME,PATH,MAJ:MIN,TYPE,FSTYPE,MOUNTPOINTS"
REPART = "/usr/bin/systemd-repart"


def root_partition(encrypt: bool, tpm: bool = True) -> str:
    """The systemd-repart definition of the root partition.

    Encrypted, it opens with the recovery key (the key file), and with the
    TPM when the disk is to unlock by itself. Without the TPM the daemon
    adds the user's passphrase afterwards. Either way the initramfs finds
    the partition by its type, so the loader entry names no root device.
    """
    definition = "[Partition]\nType=root\nLabel=root\nFormat=btrfs\n"
    if not encrypt:
        return definition
    return definition + ("Encrypt=key-file+tpm2\n" if tpm else "Encrypt=key-file\n")


def home_partition(encrypt: bool) -> str:
    """The systemd-repart definition of the second disk's /var/home partition.

    Uses Type=linux-generic rather than Type=home so systemd-gpt-auto-generator
    does not mount it directly at /home and collide with Dakota's home.mount
    bind mount from /var/home. Encrypted, it opens with the recovery key and a
    keyfile stored on the encrypted root disk.
    """
    definition = (
        "[Partition]\n"
        "Type=linux-generic\n"
        "Label=var-home\n"
        "Format=btrfs\n"
        "GrowFileSystem=no\n"
    )
    if not encrypt:
        return definition
    return definition + "Encrypt=key-file\n"


def var_home_mount(what: str, encrypted: bool = False) -> str:
    """Generate /etc/systemd/system/var-home.mount for a second disk.

    Ordered before home.mount so /home binds to the second disk. WantedBy
    (not RequiredBy) keeps a missing second disk from dropping the boot into
    emergency mode. Native .mount units must not carry fstab-only options like
    nofail or x-systemd.device-timeout=.
    """
    after = "After=systemd-cryptsetup@home.service\n" if encrypted else ""
    return (
        "[Unit]\n"
        "Description=User data on a second disk\n"
        "Before=home.mount\n"
        f"{after}"
        "JobTimeoutSec=20s\n"
        "\n"
        "[Mount]\n"
        f"What={what}\n"
        "Where=/var/home\n"
        "Type=btrfs\n"
        "\n"
        "[Install]\n"
        "WantedBy=local-fs.target\n"
    )


def home_device_timeout_dropin() -> str:
    """Device unit drop-in so a missing unencrypted home disk times out fast."""
    return "[Unit]\nJobTimeoutSec=15s\n"


def crypttab_entry(luks_uuid: str, keyfile: str = "/etc/cryptsetup-keys.d/home.key") -> str:
    """/etc/crypttab line for an encrypted second disk opened by keyfile."""
    return f"home UUID={luks_uuid} {keyfile} luks,discard,nofail,x-systemd.device-timeout=15s\n"


def home_disk_check_script() -> str:
    """Script run before GDM to show or clear the missing home disk banner."""
    return """#!/bin/sh
set -eu

GDM_PROFILE=/etc/dconf/profile/gdm
MARKER="# managed by dakota-home-disk-check"
DB=/run/dakota-home-missing.db
SRC_DIR=/run/dakota-home-missing.d
MOTD=/run/motd.d/99-dakota-home-missing
MSG="Your home disk could not be mounted.
Reconnect the disk where your personal files are stored and restart your computer."

if mountpoint -q /var/home; then
    if [ -f "$GDM_PROFILE" ] && grep -qxF "$MARKER" "$GDM_PROFILE"; then
        rm -f "$GDM_PROFILE"
    fi
    rm -rf "$DB" "$SRC_DIR" "$MOTD"
    exit 0
fi

logger -t dakota-home-disk -p user.err "$MSG" || true
printf 'dakota-home-disk: %s\\n' "$MSG" >/dev/console 2>/dev/null || true
mkdir -p /run/motd.d "$SRC_DIR" /etc/dconf/profile
printf '%s\\n' "$MSG" >"$MOTD"

cat >"$SRC_DIR/99-dakota-home-missing" <<'EOF'
[org/gnome/login-screen]
banner-message-enable=true
banner-message-text='Your home disk could not be mounted.\\nReconnect the disk where your personal files are stored and restart your computer.'
EOF
dconf compile "$DB" "$SRC_DIR"
chmod 0644 "$DB"

cat >"$GDM_PROFILE" <<EOF
$MARKER
user-db:user
file-db:$DB
file-db:/usr/share/gdm/greeter-dconf-defaults
EOF
chmod 0644 "$GDM_PROFILE"
"""


def home_disk_check_unit() -> str:
    """Systemd unit that runs the missing home disk check before GDM."""
    return (
        "[Unit]\n"
        "Description=Check whether the second disk for /var/home is mounted\n"
        "ConditionKernelCommandLine=!dakota.live\n"
        "After=local-fs.target var-home.mount home.mount\n"
        "Before=display-manager.service gdm.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "ExecStart=/bin/sh /etc/systemd/dakota-home-disk-check\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


class Refused(Exception):
    """The disk cannot be installed on. The message is shown to the user."""


@dataclass(frozen=True)
class Disk:
    name: str        # kernel name, such as "nvme0n1"
    ident: str       # what tells this disk from another that gets the same name
    model: str
    transport: str   # "usb", "nvme", "sata", ...
    size: int
    has_data: bool   # partitions, or a filesystem on the whole disk
    problem: str     # why it cannot be chosen, or ""


def lsblk() -> list[dict]:
    """The block device tree, whole disks at the top."""
    out = subprocess.run(
        ["lsblk", "--json", "--bytes", "--output", LSBLK_COLUMNS],
        capture_output=True, text=True, check=True).stdout
    return json.loads(out)["blockdevices"]


def parse_candidates(output: str) -> dict[str, int]:
    """{kernel name: disk sequence number} from ListCandidateDevices.

    One JSON object per device, each behind a record separator. The kernel
    gives a disk a new sequence number every time one is attached, so the
    number tells two disks apart that are alike in everything else.
    """
    found = {}
    for record in output.replace("\x1e", "\n").splitlines():
        if record.strip():
            device = json.loads(record)
            found[device["node"].removeprefix("/dev/")] = int(device["diskseq"])
    return found


def candidates() -> dict[str, int]:
    """The devices systemd-repart can partition, without empty drives."""
    r = subprocess.run(
        ["varlinkctl", "call", "--more", "--json=short", REPART,
         "io.systemd.Repart.ListCandidateDevices", '{"ignoreEmpty":true}'],
        capture_output=True, text=True)
    if r.returncode != 0:
        if "NoCandidateDevices" in r.stderr + r.stdout:
            return {}
        raise RuntimeError(f"systemd-repart: {(r.stderr or r.stdout).strip()}")
    return parse_candidates(r.stdout)


def _names(device: dict) -> set[str]:
    names = {device["name"]}
    for child in device.get("children", []):
        names |= _names(child)
    return names


def _true(value) -> bool:
    # lsblk prints booleans as true/false, older releases as "1"/"0".
    return value in (True, 1, "1")


def describe(tree: list[dict], in_use: set[str], partitionable: dict[str, int]) -> list[Disk]:
    """The disks to offer, from an lsblk tree.

    `in_use` holds the kernel names of the devices the live session runs
    from. A disk that carries one of them is the install media (or, after an
    install, the installed disk) and is left out. So is a drive with nothing
    in it, and everything that is not a whole disk.

    `partitionable` is what `candidates` returned. A disk that is not in it
    is left out too. A disk that is too small, or large enough and
    read-only, is shown with the reason and cannot be chosen.

    A disk has data when it has partitions or a filesystem. That is the line
    systemd-repart, bootc and GNOME's installer draw: a partition table
    without partitions is an empty disk.
    """
    disks = []
    for device in tree:
        name = device["name"]
        size = int(device.get("size") or 0)
        if device.get("type") != "disk" or not size or _names(device) & in_use:
            continue
        problem = ""
        if _true(device.get("ro")):
            # systemd-repart does not list these. The boot areas of an eMMC
            # are read-only disks of a few megabytes: nothing to tell.
            if size < MIN_BYTES:
                continue
            problem = "This disk is read-only."
        elif name not in partitionable:
            continue
        elif size < MIN_BYTES:
            problem = "This disk is too small. Bluefin needs at least 10 GB."
        model = (device.get("model") or "").strip()
        unique = device.get("wwn") or device.get("serial") or ""
        disks.append(Disk(
            name=name,
            ident=f"{partitionable.get(name, '')}|{unique}|{model}|{size}",
            model=model,
            transport=device.get("tran") or "",
            size=size,
            has_data=bool(device.get("fstype") or device.get("children")),
            problem=problem,
        ))
    return disks


def choose(disks: list[Disk], name: str, ident: str) -> Disk:
    """The disk the user confirmed, or Refused.

    The name alone is not enough: unplug one USB disk, plug in another, and
    the same name is a different disk. `ident` is what the user was shown.
    """
    for disk in disks:
        if disk.name != name:
            continue
        if disk.ident != ident:
            break
        if disk.problem:
            raise Refused(disk.problem)
        return disk
    raise Refused("The disks of this computer changed. Choose the disk again.")


def choose_pair(disks: list[Disk], root_name: str, root_ident: str,
                home_name: str = "", home_ident: str = "") -> tuple[Disk, Disk | None]:
    """Validate the root disk and optional second disk for /var/home."""
    root = choose(disks, root_name, root_ident)
    if not home_name:
        return root, None
    if home_name == root.name:
        raise Refused("Choose a different disk for personal files.")
    home = choose(disks, home_name, home_ident)
    return root, home


def release_steps(device: dict, groups: dict[str, str]) -> list[list[str]]:
    """The commands that take everything on a disk out of use.

    `device` is the disk's lsblk tree with RELEASE_COLUMNS, and `groups`
    names the LVM volume group of each physical volume. The kernel keeps a
    partition for as long as something is stacked on it: a mounted
    filesystem, active swap, a volume group, an unlocked LUKS volume or a
    RAID array. Each comes off from the top down, so the volumes of a group
    that sits on LUKS are unmounted first, then the group is deactivated,
    then the LUKS volume is closed. Filesystems come off before any device.

    A group or an array with members on other disks is stopped as a whole:
    it loses this disk either way. Nothing here erases anything.
    """
    steps: list[list[str]] = []
    mounted: list[str] = []

    def add(step: list[str]) -> None:
        # An array shows up under each of its members, and a logical volume
        # under each physical volume of its group.
        if step not in steps:
            steps.append(step)

    def release(node: dict) -> None:
        for child in node.get("children", []):
            release(child)
        path, kind = node["path"], node.get("type") or ""
        for mountpoint in node.get("mountpoints") or []:
            if mountpoint == "[SWAP]":
                add(["swapoff", path])
            elif mountpoint and mountpoint not in mounted:
                mounted.append(mountpoint)
        if node.get("fstype") == "LVM2_member" and groups.get(path):
            add(["vgchange", "--activate", "n", groups[path]])
        if kind == "crypt":
            add(["cryptsetup", "close", path.removeprefix("/dev/mapper/")])
        elif kind.startswith("raid"):
            add(["mdadm", "--stop", path])

    release(device)
    # Every filesystem comes off before any device, the deepest mount point
    # first: one partition of the disk can be mounted inside another, and
    # the outer one is busy for as long as the inner one is there.
    deepest_first = sorted(mounted, key=lambda mountpoint: -mountpoint.rstrip("/").count("/"))
    return [["umount", mountpoint] for mountpoint in deepest_first] + steps


def stacked(device: dict) -> list[str]:
    """The devices that sit on the disk's partitions, or on the disk itself:
    what `release_steps` is there to remove."""
    found: list[str] = []

    def walk(node: dict, below: bool) -> None:
        for child in node.get("children", []):
            if below or child.get("type") != "part":
                if child["path"] not in found:
                    found.append(child["path"])
                walk(child, True)
            else:
                walk(child, False)

    walk(device, False)
    return found


def partitions(device: dict) -> list[str]:
    """The disk's partitions. Each can carry a signature (LVM, RAID, LUKS,
    a filesystem) that outlives the partition table and comes back to life
    when a new partition starts at the same place."""
    return [child["path"] for child in device.get("children", [])
            if child.get("type") == "part"]


def parse_groups(output: str) -> dict[str, str]:
    """{physical volume: volume group} from `pvs -o pv_name,vg_name`."""
    groups = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) == 2:
            groups[fields[0]] = fields[1]
    return groups


def device_numbers(device: dict) -> set[int]:
    """The device numbers of the disk and of everything on it."""
    numbers = set()

    def walk(node: dict) -> None:
        major, _, minor = (node.get("maj:min") or "").partition(":")
        if major.strip().isdigit() and minor.strip().isdigit():
            numbers.add(os.makedev(int(major), int(minor)))
        for child in node.get("children", []):
            walk(child)

    walk(device)
    return numbers


def filesystems_on(devices: set[int], mountinfo: str, number=None) -> set[int]:
    """The device numbers of the filesystems mounted from `devices`.

    Read from /proc/self/mountinfo, which names for every mount both the
    filesystem's own device number and the device it was mounted from. The
    two differ for btrfs. Going by the mount table, and not by a path that
    may have been unmounted a moment ago, is what keeps this from ever
    naming the filesystem the live session itself runs from.
    """
    if number is None:
        def number(path: str) -> int:
            return os.stat(path).st_rdev
    found = set()
    for line in mountinfo.splitlines():
        before, separator, after = line.partition(" - ")
        fields, source = before.split(), after.split()
        if not separator or len(fields) < 3 or len(source) < 2 or not source[1].startswith("/"):
            continue
        try:
            if number(source[1]) not in devices:
                continue
        except OSError:
            continue
        major, _, minor = fields[2].partition(":")
        found.add(os.makedev(int(major), int(minor)))
    return found


def users(filesystems: set[int], devices: set[int], proc: str = "/proc",
          status=os.stat, spare: frozenset[int] = frozenset()) -> dict[int, str]:
    """{process ID: name} of the processes that keep a disk in use.

    A process does that with a working directory, a root directory, a
    program or an open file on one of its `filesystems`, or with one of its
    `devices` open. Filesystems are told apart by device number, which is
    the same in every mount namespace, so a sandboxed application is found
    too. PID 1 and the processes in `spare` are never named.
    """
    found = {}
    for entry in os.listdir(proc):
        if not entry.isdigit() or int(entry) == 1 or int(entry) in spare:
            continue
        base = os.path.join(proc, entry)
        try:
            held = [os.path.join(base, link) for link in ("cwd", "root", "exe")]
            held += [os.path.join(base, "fd", fd) for fd in os.listdir(os.path.join(base, "fd"))]
        except OSError:
            continue  # gone already, or a kernel thread
        for path in held:
            try:
                result = status(path)
            except OSError:
                continue
            if result.st_dev in filesystems or (
                    stat.S_ISBLK(result.st_mode) and result.st_rdev in devices):
                try:
                    with open(os.path.join(base, "comm")) as handle:
                        found[int(entry)] = handle.read().strip()
                except OSError:
                    found[int(entry)] = "?"
                break
    return found
