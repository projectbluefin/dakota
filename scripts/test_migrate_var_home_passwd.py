#!/usr/bin/env python3
"""Tests for files/migrate-var-home-passwd/bluefin-migrate-var-home-passwd."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "files/migrate-var-home-passwd/bluefin-migrate-var-home-passwd"

# The real usermod needs root. This stand-in handles the one call the script
# makes: usermod --prefix DIR -d HOME LOGIN. Like usermod, it replaces the file.
FAKE_USERMOD = """#!/usr/bin/env python3
import os, sys
_, flag, prefix, d, home, login = sys.argv
assert (flag, d) == ("--prefix", "-d"), sys.argv
path = prefix + "/etc/passwd"
rows = [line.split(":") for line in open(path).read().splitlines()]
for row in rows:
    if row[0] == login:
        row[5] = home
with open(path + ".new", "w") as out:
    out.write("".join(":".join(row) + "\\n" for row in rows))
os.replace(path + ".new", path)
"""


class MigrateVarHomePasswdTests(unittest.TestCase):
    def homes_after(self, **homes: str) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            passwd = Path(tmp, "etc/passwd")
            passwd.parent.mkdir()
            passwd.write_text("".join(f"{u}:x:1000:1000::{h}:/bin/bash\n" for u, h in homes.items()))
            usermod = Path(tmp, "bin/usermod")
            usermod.parent.mkdir()
            usermod.write_text(FAKE_USERMOD)
            usermod.chmod(0o755)
            env = {**os.environ, "MIGRATE_PREFIX": tmp, "PATH": f"{usermod.parent}:{os.environ['PATH']}"}
            res = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            rows = [line.split(":") for line in passwd.read_text().splitlines()]
            return {row[0]: row[5] for row in rows}

    def test_migrates_user_when_root_is_already_migrated(self) -> None:
        self.assertEqual(
            self.homes_after(root="/root", alice="/var/home/alice"),
            {"root": "/root", "alice": "/home/alice"},
        )

    def test_migrates_root_and_user_together(self) -> None:
        self.assertEqual(
            self.homes_after(root="/var/roothome", alice="/var/home/alice"),
            {"root": "/root", "alice": "/home/alice"},
        )

    def test_leaves_migrated_homes_alone(self) -> None:
        homes = {"root": "/root", "alice": "/home/alice"}
        self.assertEqual(self.homes_after(**homes), homes)


if __name__ == "__main__":
    unittest.main()
