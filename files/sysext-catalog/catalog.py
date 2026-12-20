#!/usr/bin/python3 -I
"""Select pinned optional systemd images. Only installed on catalog test images."""
import fcntl
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

LIB = Path('/usr/lib/dakota-catalog')
STATE = Path('/var/lib/dakota-catalog')
LINKS = Path('/run/extensions')
RELEASES = Path('/usr/lib/extension-release.d')
BINDIR = Path('/usr/bin')
POLICY = 'root=signed+absent:usr=signed+absent'
ID = re.compile(r'[a-z][a-z0-9-]{0,46}')
VERSION = re.compile(r'[0-9]+(?:\.[0-9]+){1,3}')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_identity(entry):
    require(isinstance(entry['id'], str) and ID.fullmatch(entry['id']), 'Invalid catalog ID')
    require(isinstance(entry['name'], str) and 0 < len(entry['name']) <= 64 and entry['name'].isprintable(),
            'Invalid display name')
    require(isinstance(entry['binaries'], list) and entry['binaries']
            and all(isinstance(name, str) and ID.fullmatch(name) for name in entry['binaries'])
            and len(set(entry['binaries'])) == len(entry['binaries']), 'Invalid binary names')


def validate(entry):
    require(set(entry) == {'id', 'name', 'level', 'version', 'sha256', 'binaries'}, 'Invalid catalog fields')
    validate_identity(entry)
    require(VERSION.fullmatch(entry['version']) and VERSION.fullmatch(entry['level'])
            and re.fullmatch('[0-9a-f]{64}', entry['sha256']), 'Invalid catalog identity')


def load():
    data = json.loads((LIB / 'catalog.json').read_bytes())
    require(data.keys() == {'schema', 'entries'} and data['schema'] == 1, 'Unsupported catalog version')
    host = platform.freedesktop_os_release()
    require(host.get('ID') == 'bluefin-dakota', 'Unsupported host')
    level = host.get('SYSEXT_LEVEL')
    result = {}
    for entry in data['entries']:
        validate(entry)
        require(entry['id'] not in result and entry['level'] == level, 'Duplicate or incompatible entry')
        result[entry['id']] = entry
    return result


def run(*args, expect_empty=False):
    result = subprocess.run(args, check=True, stdout=subprocess.PIPE if expect_empty else sys.stderr,
                            timeout=180, env={'PATH': '/usr/bin:/usr/sbin', 'LANG': 'C', 'SYSTEMD_PAGER': 'cat'})
    if expect_empty:
        require(not result.stdout.strip(), 'Extension is still mounted. Retry after restart.')


def owned(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022, f'Unsafe object: {path}')


def secure_dir(path):
    # Do not follow a pre-existing link at any managed directory boundary.
    for part in [*reversed(path.parents), path]:
        part.mkdir(exist_ok=True, mode=0o755)
        owned(part, directory=True)


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Selection:
    def __init__(self, entry):
        self.entry = entry
        self.name = entry['id']
        self.wanted = STATE / 'enabled' / self.name
        self.directory = STATE / 'cache' / self.name / entry['level']
        self.image = self.directory / f"{self.name}_{entry['version']}.raw"
        self.link = LINKS / f'{self.name}.raw'
        self.release = RELEASES / f'extension-release.{self.name}'
        self.binaries = [BINDIR / n for n in entry['binaries']]

    def state(self):
        if self.release.exists():
            return 'active' if (self.link.is_symlink() and self.link.readlink() == self.image
                                and all(p.is_file() for p in self.binaries)) else 'conflict'
        if any(os.path.lexists(p) for p in self.binaries):
            return 'built-in'
        if self.wanted.exists():
            return 'unavailable'
        return 'cached' if self.image.is_file() else 'absent'

    def inspect(self, root, seen, *, checkout=False):
        # Deliberately narrow initial profile: named tools, their licenses and
        # dormant, matching units. Never accept arbitrary /usr integration.
        marker = self.release.relative_to('/')
        allowed = {p.relative_to('/') for p in self.binaries}
        optional = {Path(f'usr/lib/systemd/{scope}/{self.name}.service')
                    for scope in ('system', 'user')}
        optional.add(Path(f'usr/lib/systemd/user-preset/80-{self.name}.preset'))
        licenses = (Path('usr/share/licenses') / self.name, Path('usr/share/licenses/bluefin') / self.name)
        parents = {p for f in allowed | optional | {marker, *licenses} for p in f.parents}
        # A rootless BuildStream checkout belongs to the builder. Repart
        # normalizes it to root:root. Mounted DDIs must already be root-owned.
        owner = (os.getuid(), os.getgid()) if checkout else (0, 0)
        found = set()
        for path in sorted(root.rglob('*')):
            rel = path.relative_to(root)
            st = path.lstat()
            mode = stat.S_IMODE(st.st_mode)
            require((st.st_uid, st.st_gid) == owner and not os.listxattr(path, follow_symlinks=False),
                    f'Unexpected ownership or attributes: {rel}')
            dest = Path('/') / rel
            license_file = any(rel.is_relative_to(p) for p in licenses)
            if stat.S_ISDIR(st.st_mode):
                require(mode == 0o755 and (rel in parents or license_file), f'Unsafe directory: {rel}')
                if not checkout and os.path.lexists(dest):
                    owned(dest, directory=True)
                    base = dest.lstat()
                    require(base.st_gid == 0 and stat.S_IMODE(base.st_mode) == mode, f'Ancestor mismatch: {rel}')
            else:
                require(stat.S_ISREG(st.st_mode) and mode == (0o755 if rel in allowed else 0o644),
                        f'Unsafe file: {rel}')
                require(rel in allowed or rel in optional or rel == marker or license_file, f'Unexpected path: {rel}')
                require(rel not in seen and (checkout or not os.path.lexists(dest)), f'Collision: {rel}')
                found.add(rel)
        require(allowed | {marker} <= found, 'Missing extension files')
        arch = {'x86_64': 'x86-64', 'aarch64': 'arm64'}[platform.machine()]
        expected = (f"ID=bluefin-dakota\nSYSEXT_LEVEL={self.entry['level']}\nSYSEXT_ID={self.name}\n"
                    f"SYSEXT_VERSION_ID={self.entry['version']}\nARCHITECTURE={arch}\n")
        if Path(f'usr/lib/systemd/system/{self.name}.service') in found:
            expected += 'EXTENSION_RELOAD_MANAGER=1\n'
        require((root / marker).read_text() == expected, 'Wrong extension identity')
        return found

    def verify(self, seen):
        owned(self.image)
        with self.image.open('rb') as src:
            require(hashlib.file_digest(src, 'sha256').hexdigest() == self.entry['sha256'],
                    f'Unexpected image for {self.name}')
        with tempfile.TemporaryDirectory(dir='/run') as tmp:
            run('/usr/bin/systemd-dissect', '--read-only', '--image-policy=' + POLICY, '--mount', self.image, tmp)
            try:
                found = self.inspect(Path(tmp), seen)
            finally:
                run('/usr/bin/systemd-dissect', '--umount', tmp)
        seen.update(found)

    def fetch(self):
        secure_dir(self.directory)
        if not self.image.exists():
            # Only this component's exact incomplete transfer can be retried.
            partial = self.directory / ('.sysupdate.partial.' + self.image.name)
            if os.path.lexists(partial):
                owned(partial)
                partial.unlink()
            run('/usr/lib/systemd/systemd-sysupdate', '--component=dakota-'+self.name,
                '--verify=yes', '--cleanup=no', 'update', self.entry['version'])
        self.verify(set())

    def busy(self):
        paths = {str(p) for p in self.binaries}
        for exe in Path('/proc').glob('[0-9]*/exe'):
            try:
                if str(exe.readlink()).removesuffix(' (deleted)') in paths:
                    return True
            except (FileNotFoundError, ProcessLookupError):
                continue
        return False

    def remove(self):
        # Explicit uninstall of a disabled revision only. Never vacuum all
        # versions or touch another deployment's intent or user data.
        require(not os.path.lexists(self.wanted) and not os.path.lexists(self.link)
                and self.state() == 'cached', 'Disable the extension first')
        secure_dir(self.directory)
        owned(self.image)
        require(self.image.stat().st_nlink == 1 and not self.busy(), 'Extension is in use')
        run('/usr/bin/losetup', '--list', '--noheadings', '--output', 'NAME',
            '--associated', self.image, expect_empty=True)
        self.image.unlink()
        sync_dir(self.directory)

    def link_to(self, target):
        if target is None:
            self.link.unlink(missing_ok=True)
        else:
            with tempfile.TemporaryDirectory(dir=LINKS.parent) as d:
                tmp = Path(d) / self.link.name
                tmp.symlink_to(target)
                tmp.replace(self.link)

    def apply(self, enable, seen=None):
        require(self.state() not in ('built-in', 'conflict'), 'Already supplied by the host or another extension')
        require(not os.path.lexists(LINKS / self.name) and not any(
            os.path.lexists(p / self.link.name) or os.path.lexists(p / self.name)
            for p in (Path('/etc/extensions'), Path('/var/lib/extensions'))), 'Unmanaged extension')
        secure_dir(LINKS)
        secure_dir(self.wanted.parent)
        old = None
        if os.path.lexists(self.link):
            require(self.link.is_symlink() and self.link.readlink() == self.image, 'Unmanaged selection')
            old = self.image
        if seen is not None:
            if self.wanted.exists():
                owned(self.wanted)
                secure_dir(self.directory)
                self.verify(seen)
                self.link_to(self.image)
            return
        if enable:
            if self.state() != 'active':
                self.fetch()
        elif self.busy():
            raise ValueError('Stop the running application before disabling it')
        target = self.image if enable else None
        refresh = old != target or (enable and self.state() != 'active')
        previously_wanted = self.wanted.exists()
        try:
            if refresh:
                self.link_to(target)
                run('/usr/bin/systemd-sysext', 'refresh')
                if enable:
                    require(self.state() == 'active', 'Extension was not merged')
                else:
                    require(not self.release.exists() and not any(p.exists() for p in self.binaries),
                            'Extension is still visible')
            self.save_intent(enable)
        except Exception:
            if refresh:
                self.link_to(old)
                run('/usr/bin/systemd-sysext', 'refresh')
            if previously_wanted != self.wanted.exists():
                self.save_intent(previously_wanted)
            raise

    def save_intent(self, enable):
        if enable:
            if not self.wanted.exists():
                with self.wanted.open('xb') as marker:
                    os.fsync(marker.fileno())
        else:
            self.wanted.unlink(missing_ok=True)
        sync_dir(self.wanted.parent)


def main(args):
    catalog = load()
    if args == ['list']:
        print(json.dumps([dict(id=e['id'], name=e['name'], version=e['version'], state=Selection(e).state())
                          for e in catalog.values()]))
        return
    require(args == ['prepare'] or (len(args) == 2 and args[0] in ('enable', 'disable', 'remove')
                                    and args[1] in catalog), 'Unknown request')
    require(os.geteuid() == 0, 'Administrator authorization required')
    os.umask(0o022)
    secure_dir(STATE)
    fd = os.open(STATE / '.lock', os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(fd, 'r+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args == ['prepare']:
            seen = set()
            for entry in catalog.values():
                try:
                    Selection(entry).apply(True, seen=seen)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    print(f"Skipping {entry['id']}: {error}", file=sys.stderr)
            return
        item = Selection(catalog[args[1]])
        if args[0] == 'remove':
            item.remove()
        else:
            item.apply(args[0] == 'enable')


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
