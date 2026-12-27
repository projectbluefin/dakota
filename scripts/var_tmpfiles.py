#!/usr/bin/env python3
"""Generate tmpfiles.d rules for uncovered /var directories and fail on unaccounted entries.

Runs during oci/layers/bluefin-stack.bst integration immediately before /var is wiped.
Because BuildStream stages artifacts as 0755 root:root before systemd-sysusers runs,
any /var directory that requires a non-root service account must ship an explicit
package tmpfiles.d rule. Every other uncovered directory needs a reviewed mode in
REVIEWED_DIR_MODES.
"""

import argparse
import os
import posixpath
import stat
import sys
from pathlib import Path

DEFAULT_OUTPUT = "/usr/lib/tmpfiles.d/zz-dakota-var.conf"

# Explicit allowlist of non-directory entries under /var that are intentionally
# dropped when bluefin-stack.bst wipes /var.
SAFE_TO_DROP_FILES: dict[str, str] = {
    "/var/db/Makefile": (
        "Installed by freedesktop-sdk.bst:bootstrap/glibc.bst for legacy nss_db; "
        "Dakota uses files/systemd NSS backends and ships no /var/db/*.db databases."
    ),
    "/var/lib/passim/data/a948904f2f0f479b8f8197694b30184b0d2ed1c1cd2a1ec0fb85d299a192a447-HELLO.md": (
        "Sample HELLO.md item installed by gnome-build-meta.bst:core-deps/passim.bst; "
        "not required for fwupd LAN caching (passim.service manages /var/lib/passim via StateDirectory=)."
    ),
}

# Reviewed mode for every /var directory without a package tmpfiles.d rule.
# BuildStream stages everything as 0755, so the staged mode cannot be trusted and
# an unlisted directory fails the build. Take the mode from the package's own
# install rules, daemon source or libvirt.spec.in, not from the staged tree.
REVIEWED_DIR_MODES: dict[str, int] = {
    "/var/cache/cups": 0o770,
    "/var/cache/cups/rss": 0o775,
    "/var/cache/libvirt": 0o711,
    "/var/cache/libvirt/qemu": 0o750,
    "/var/cache/lxc": 0o755,
    "/var/cache/samba": 0o755,
    "/var/db": 0o755,
    "/var/db/sudo": 0o711,
    "/var/db/sudo/lectured": 0o700,
    "/var/krb5kdc": 0o755,
    "/var/lib/AccountsService": 0o775,
    "/var/lib/AccountsService/icons": 0o775,
    "/var/lib/AccountsService/users": 0o700,
    "/var/lib/NetworkManager": 0o700,
    "/var/lib/isns": 0o700,
    "/var/lib/libvirt": 0o755,
    "/var/lib/libvirt/boot": 0o711,
    "/var/lib/libvirt/dnsmasq": 0o755,
    "/var/lib/libvirt/filesystems": 0o711,
    "/var/lib/libvirt/images": 0o711,
    "/var/lib/libvirt/lockd": 0o755,
    "/var/lib/libvirt/lockd/files": 0o755,
    "/var/lib/libvirt/network": 0o700,
    "/var/lib/libvirt/qemu": 0o751,
    "/var/lib/libvirt/qemu/channel": 0o755,
    "/var/lib/libvirt/qemu/channel/target": 0o755,
    "/var/lib/libvirt/qemu/checkpoint": 0o751,
    "/var/lib/libvirt/qemu/dump": 0o751,
    "/var/lib/libvirt/qemu/nvram": 0o751,
    "/var/lib/libvirt/qemu/ram": 0o751,
    "/var/lib/libvirt/qemu/save": 0o751,
    "/var/lib/libvirt/qemu/snapshot": 0o751,
    "/var/lib/libvirt/qemu/varstore": 0o751,
    "/var/lib/libvirt/swtpm": 0o711,
    "/var/lib/lxc": 0o755,
    "/var/lib/passim": 0o755,
    "/var/lib/passim/data": 0o755,
    "/var/lib/plymouth": 0o755,
    "/var/lib/samba": 0o755,
    "/var/lib/samba/bind-dns": 0o770,
    "/var/lib/samba/private": 0o700,
    "/var/lib/tpm2-tss": 0o755,
    "/var/lib/tpm2-tss/system": 0o755,
    "/var/lib/udisks2": 0o700,
    "/var/lib/upower": 0o755,
    "/var/lib/xfsprogs": 0o755,
    "/var/lock/samba": 0o755,
    "/var/log/journal": 0o2755,
    "/var/log/libvirt": 0o700,
    "/var/log/libvirt/qemu": 0o700,
    "/var/log/samba": 0o700,
    "/var/log/swtpm": 0o755,
    "/var/log/swtpm/libvirt": 0o755,
    "/var/spool/plymouth": 0o755,
}

# tmpfiles.d(5) base types that create a directory or path. Adjustment-only
# types (e, z, Z) and cleanup/exclusion/attribute-only types (x, X, r, R, h, a,
# t, w) are intentionally excluded because they never create missing directories.
_DIR_COVERING_TYPES = frozenset({"d", "D", "q", "Q", "v", "C", "L"})
_GLOB_CHARS = frozenset("*?[")

_SIMPLE_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
    " ": " ",
    "s": " ",
}

_HEADER = """\
# Generated during oci/layers/bluefin-stack.bst integration before /var is wiped.
# Covers /var directories without an explicit package tmpfiles.d rule.
# The ':' prefix applies mode/owner on initial creation only so runtime changes
# (StateDirectory=, daemon chown, etc.) persist across reboots.
"""


def _is_dev_null_mask(path: Path, root: Path) -> bool:
    if not path.is_symlink():
        return False
    try:
        target = os.readlink(path)
    except OSError:
        return False
    if target.startswith("/"):
        return posixpath.normpath(target) == "/dev/null"
    try:
        rel_parent = path.parent.relative_to(root).as_posix()
    except ValueError:
        return False
    return posixpath.normpath(posixpath.join("/", rel_parent, target)) == "/dev/null"


def _collect_tmpfiles_configs(root: Path, ignore_basename: str) -> list[Path]:
    """Return active tmpfiles.d config files honoring tmpfiles.d(5) precedence."""
    # Higher precedence first: /etc > /run > /usr/lib
    dirs = [
        root / "etc" / "tmpfiles.d",
        root / "run" / "tmpfiles.d",
        root / "usr" / "lib" / "tmpfiles.d",
    ]
    selected: dict[str, Path | None] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for entry in sorted(d.iterdir(), key=lambda p: p.name):
            if not entry.name.endswith(".conf"):
                continue
            if entry.name == ignore_basename:
                continue
            if entry.name in selected:
                continue
            if _is_dev_null_mask(entry, root):
                selected[entry.name] = None
            elif entry.is_file():
                selected[entry.name] = entry
    return [selected[name] for name in sorted(selected) if selected[name] is not None]


def _tokenize_tmpfiles_line(line: str) -> list[str]:
    """Split a tmpfiles.d line into fields, preserving backslash escapes."""
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        buf: list[str] = []
        quote: str | None = None
        while i < n:
            ch = line[i]
            if quote is not None:
                if ch == "\\" and i + 1 < n:
                    buf.append(ch)
                    buf.append(line[i + 1])
                    i += 2
                elif ch == quote:
                    quote = None
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            else:
                if ch.isspace():
                    break
                if ch in ('"', "'"):
                    quote = ch
                    i += 1
                elif ch == "\\" and i + 1 < n:
                    buf.append(ch)
                    buf.append(line[i + 1])
                    i += 2
                else:
                    buf.append(ch)
                    i += 1
        tokens.append("".join(buf))
    return tokens


def unescape_tmpfiles_path(raw: str) -> str:
    """Decode C-style escapes and '%%' specifiers in a tmpfiles.d(5) path field."""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "%" and i + 1 < n and raw[i + 1] == "%":
            out.extend(b"%")
            i += 2
        elif ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt == "x" and i + 3 < n:
                hex_part = raw[i + 2 : i + 4]
                try:
                    out.append(int(hex_part, 16))
                    i += 4
                    continue
                except ValueError:
                    pass
            if nxt in _SIMPLE_ESCAPES:
                out.extend(_SIMPLE_ESCAPES[nxt].encode("utf-8"))
                i += 2
            else:
                out.extend(ch.encode("utf-8"))
                i += 1
        else:
            out.extend(ch.encode("utf-8", errors="surrogateescape"))
            i += 1
    return out.decode("utf-8", errors="surrogateescape")


def parse_tmpfiles_coverage(
    root: Path, ignore_basename: str
) -> tuple[set[str], set[str], set[str]]:
    """Parse active tmpfiles.d configs into covered (dirs, symlinks, files) sets."""
    covered_dirs: set[str] = set()
    covered_symlinks: set[str] = set()
    covered_files: set[str] = set()

    for cfg in _collect_tmpfiles_configs(root, ignore_basename):
        with cfg.open("r", encoding="utf-8", errors="surrogateescape") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                tokens = _tokenize_tmpfiles_line(line)
                if len(tokens) < 2:
                    continue
                type_field, raw_path = tokens[0], tokens[1]
                base_type = type_field[0]
                if any(ch in _GLOB_CHARS for ch in raw_path):
                    continue
                norm = posixpath.normpath(unescape_tmpfiles_path(raw_path))
                if base_type in _DIR_COVERING_TYPES:
                    covered_dirs.add(norm)
                if base_type == "L":
                    covered_symlinks.add(norm)
                if base_type == "C":
                    covered_files.add(norm)

    return covered_dirs, covered_symlinks, covered_files


def _load_id_map(path: Path) -> dict[int, str]:
    mapping: dict[int, str] = {}
    if not path.is_file():
        return mapping
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(":")
            if len(parts) < 3:
                continue
            try:
                num_id = int(parts[2])
            except ValueError:
                continue
            mapping.setdefault(num_id, parts[0])
    return mapping


def _resolve_id(num_id: int, mapping: dict[int, str]) -> str:
    if num_id in mapping:
        return mapping[num_id]
    if num_id == 0:
        return "root"
    return str(num_id)


def escape_tmpfiles_path(path: str) -> str:
    """Escape a path field according to tmpfiles.d(5)."""
    out: list[str] = []
    for ch in path:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == "%":
            out.append("%%")
        elif ch.isspace() or ch in ('"', "'") or code < 0x20 or code == 0x7F:
            for byte in ch.encode("utf-8", errors="surrogateescape"):
                out.append(f"\\x{byte:02x}")
        else:
            out.append(ch)
    return "".join(out)


def _file_type_label(mode: int) -> str:
    if stat.S_ISFIFO(mode):
        return "fifo"
    if stat.S_ISSOCK(mode):
        return "socket"
    if stat.S_ISCHR(mode):
        return "char-device"
    if stat.S_ISBLK(mode):
        return "block-device"
    return "special"


def scan_var(
    root: Path,
    ignore_basename: str,
    safe_to_drop: frozenset[str],
) -> tuple[list[tuple[str, str, str, str]], list[tuple[str, str, str]]]:
    """Walk <root>/var without following symlinks.

    Returns (dir_rules, unaccounted) where:
      - dir_rules is a sorted list of (path, ":mode", ":user", ":group")
      - unaccounted is a sorted list of (path, type_label, detail)
    """
    var_dir = root / "var"
    if not var_dir.exists() and not var_dir.is_symlink():
        return [], []

    covered_dirs, covered_symlinks, covered_files = parse_tmpfiles_coverage(
        root, ignore_basename
    )
    users = _load_id_map(root / "etc" / "passwd")
    groups = _load_id_map(root / "etc" / "group")

    dir_rules: list[tuple[str, str, str, str]] = []
    unaccounted: list[tuple[str, str, str]] = []

    def visit(fs_path: Path, virt_path: str) -> None:
        st = os.lstat(fs_path)
        mode = st.st_mode
        if stat.S_ISDIR(mode):
            if virt_path not in covered_dirs:
                dir_mode = REVIEWED_DIR_MODES.get(virt_path)
                if dir_mode is None:
                    unaccounted.append((virt_path, "directory", "no reviewed mode"))
                else:
                    user = f":{_resolve_id(st.st_uid, users)}"
                    group = f":{_resolve_id(st.st_gid, groups)}"
                    dir_rules.append((virt_path, f":{dir_mode:04o}", user, group))
            for name in sorted(os.listdir(fs_path)):
                visit(fs_path / name, posixpath.join(virt_path, name))
        elif stat.S_ISLNK(mode):
            if virt_path not in covered_symlinks and virt_path not in safe_to_drop:
                target = os.readlink(fs_path)
                unaccounted.append((virt_path, "symlink", f"-> {target}"))
        elif stat.S_ISREG(mode):
            if virt_path not in covered_files and virt_path not in safe_to_drop:
                unaccounted.append(
                    (virt_path, "file", f"mode {stat.S_IMODE(mode):04o}")
                )
        else:
            if virt_path not in safe_to_drop:
                unaccounted.append(
                    (virt_path, _file_type_label(mode), f"mode {stat.S_IMODE(mode):04o}")
                )

    visit(var_dir, "/var")
    dir_rules.sort(key=lambda item: item[0])
    unaccounted.sort(key=lambda item: item[0])
    return dir_rules, unaccounted


def render_tmpfiles(dir_rules: list[tuple[str, str, str, str]]) -> str:
    lines = [_HEADER.rstrip("\n")]
    for path, mode, user, group in dir_rules:
        lines.append(f"d {escape_tmpfiles_path(path)} {mode} {user} {group} -")
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate tmpfiles.d rules for uncovered /var directories and reject unaccounted entries."
    )
    parser.add_argument(
        "--root",
        default="/",
        help="Sysroot directory containing var/, etc/, and tmpfiles.d directories (default: /).",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Output tmpfiles.d file path (default: {DEFAULT_OUTPUT}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = Path(args.root)
    output = Path(args.output)
    safe_to_drop = frozenset(SAFE_TO_DROP_FILES)

    dir_rules, unaccounted = scan_var(root, output.name, safe_to_drop)

    if unaccounted:
        print(
            "ERROR: Unaccounted entries found under /var before wipe:",
            file=sys.stderr,
        )
        for path, kind, detail in unaccounted:
            print(f"  - {path} ({kind}, {detail})", file=sys.stderr)
        print(
            "\nFor a directory, either:\n"
            "  1. Ship a tmpfiles.d rule in its owning element (required if a service account owns it).\n"
            "  2. Add its upstream mode to REVIEWED_DIR_MODES in scripts/var_tmpfiles.py.\n"
            "\nFor anything else, either:\n"
            "  1. Move static payload under /usr and copy/link it via a tmpfiles.d C/L rule.\n"
            "  2. Remove the file in its owning element's install-commands.\n"
            "  3. Add it to SAFE_TO_DROP_FILES in scripts/var_tmpfiles.py with justification.",
            file=sys.stderr,
        )
        return 1

    output.parent.mkdir(parents=True, exist_ok=True)
    content = render_tmpfiles(dir_rules)
    output.write_text(content, encoding="utf-8")
    os.chmod(output, 0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
