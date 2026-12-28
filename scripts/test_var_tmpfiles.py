"""Unit tests for scripts/var_tmpfiles.py and its bluefin-stack.bst wiring."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from scripts import var_tmpfiles

REPO = Path(__file__).resolve().parents[1]


class VarTmpfilesTests(unittest.TestCase):
    def _make_root(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "etc").mkdir(parents=True)
        (root / "usr" / "lib" / "tmpfiles.d").mkdir(parents=True)
        (root / "var").mkdir(parents=True)
        uid = os.getuid()
        gid = os.getgid()
        passwd_lines = ["root:x:0:0::/root:/bin/bash"]
        group_lines = ["root:x:0:"]
        if uid != 0:
            passwd_lines.append(f"rpcuser:x:{uid}:{gid}:RPC Service User:/var/lib/nfs:/usr/bin/nologin")
        else:
            passwd_lines.append("rpcuser:x:29:29:RPC Service User:/var/lib/nfs:/usr/bin/nologin")
        if gid != 0:
            group_lines.append(f"rpcuser:x:{gid}:")
        else:
            group_lines.append("rpcuser:x:29:")
        (root / "etc" / "passwd").write_text("\n".join(passwd_lines) + "\n", encoding="utf-8")
        (root / "etc" / "group").write_text("\n".join(group_lines) + "\n", encoding="utf-8")
        return root

    def _review(self, **modes: int):
        """Treat extra fixture directories as reviewed for the rest of the test."""
        patcher = mock.patch.dict(
            var_tmpfiles.REVIEWED_DIR_MODES,
            {f"/var/{name}": mode for name, mode in modes.items()},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_uncovered_directories_use_reviewed_modes_owners_and_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"

            self._review(sgid=0o2775, sticky=0o1777)
            # Staged as 0755, like every BuildStream artifact.
            for rel in ("lib/samba/private", "log/journal", "sticky", "sgid"):
                p = root / "var" / rel
                p.mkdir(parents=True, exist_ok=True)
                os.chmod(p, 0o755)

            # /var itself covered by var.conf
            (root / "usr" / "lib" / "tmpfiles.d" / "var.conf").write_text(
                "q /var 0755 - - -\nd /var/lib 0755 - - -\nd /var/log 0755 - - -\n",
                encoding="utf-8",
            )

            rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 0)
            lines = [
                line
                for line in out.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")
            ]
            owner = "root" if os.getuid() == 0 else "rpcuser"
            group = "root" if os.getgid() == 0 else "rpcuser"
            self.assertEqual(
                lines,
                [
                    f"d /var/lib/samba :0755 :{owner} :{group} -",
                    f"d /var/lib/samba/private :0700 :{owner} :{group} -",
                    f"d /var/log/journal :2755 :{owner} :{group} -",
                    f"d /var/sgid :2775 :{owner} :{group} -",
                    f"d /var/sticky :1777 :{owner} :{group} -",
                ],
            )

    def test_directory_without_reviewed_mode_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"
            (root / "usr" / "lib" / "tmpfiles.d" / "var.conf").write_text(
                "q /var 0755 - - -\nd /var/lib 0755 - - -\n", encoding="utf-8"
            )
            (root / "var" / "lib" / "udisks2").mkdir(parents=True)
            (root / "var" / "lib" / "newdaemon").mkdir()

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())
            err = stderr.getvalue()
            self.assertIn("/var/lib/newdaemon (directory, no reviewed mode)", err)
            self.assertNotIn("/var/lib/udisks2", err)

            # A package rule covers it without a reviewed mode.
            (root / "usr" / "lib" / "tmpfiles.d" / "newdaemon.conf").write_text(
                "d /var/lib/newdaemon 0700 root root -\n", encoding="utf-8"
            )
            self.assertEqual(
                var_tmpfiles.main(["--root", str(root), "--output", str(out)]), 0
            )

    def test_private_directories_stay_private(self):
        for path in (
            "/var/db/sudo/lectured",
            "/var/lib/AccountsService/users",
            "/var/lib/NetworkManager",
            "/var/lib/libvirt/network",
            "/var/lib/samba/private",
            "/var/lib/udisks2",
            "/var/log/libvirt",
            "/var/log/samba",
        ):
            self.assertEqual(var_tmpfiles.REVIEWED_DIR_MODES[path], 0o700, path)

    def test_uid_gid_resolution_numeric_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            users = var_tmpfiles._load_id_map(root / "etc" / "passwd")
            groups = var_tmpfiles._load_id_map(root / "etc" / "group")
            self.assertEqual(var_tmpfiles._resolve_id(0, users), "root")
            self.assertEqual(var_tmpfiles._resolve_id(9999, users), "9999")
            self.assertEqual(var_tmpfiles._resolve_id(9999, groups), "9999")
            self.assertEqual(var_tmpfiles._resolve_id(0, {}), "root")

    def test_covering_types_and_non_creating_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"

            covered_examples = [
                ("d", "d /var/d 0755 root root -"),
                ("dmod", "d$ /var/dmod/ 0755 root root -"),
                ("D", "D! /var/D 0700 root root -"),
                ("q", "q /var/q 0755 root root -"),
                ("Q", "Q /var/Q 0700 root root -"),
                ("v", "v /var/v 0755 root root -"),
                ("C", "C! /var/C 0755 root root - /usr/share/foo"),
                ("L", "L+ /var/L - - - - ../run"),
            ]
            # e, z, Z adjust existing paths and never create missing directories.
            non_covering_examples = [
                ("e", "e /var/e 0755 root root 30d"),
                ("z", "z- /var/z 2755 root root -"),
                ("Z", "Z /var/Z - root root -"),
                ("x", "x /var/x"),
                ("X", "X /var/X"),
                ("r", "r! /var/r"),
                ("R", "R! /var/R"),
                ("h", "h /var/h - - - - +C"),
                ("aplus", "a+ /var/aplus - - - - d:group::r-x"),
            ]
            self._review(**{name: 0o755 for name, _ in non_covering_examples})
            rules = ["q /var 0755 - - -"]
            for name, rule in covered_examples + non_covering_examples:
                (root / "var" / name).mkdir()
                rules.append(rule)
            (root / "usr" / "lib" / "tmpfiles.d" / "test.conf").write_text(
                "\n".join(rules) + "\n", encoding="utf-8"
            )

            rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 0)
            lines = [
                line
                for line in out.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")
            ]
            paths = {line.split()[1] for line in lines}
            self.assertEqual(
                paths, {f"/var/{name}" for name, _ in non_covering_examples}
            )

    def test_precedence_dev_null_mask_dangling_symlink_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"
            (root / "etc" / "tmpfiles.d").mkdir(parents=True)
            (root / "run" / "tmpfiles.d").mkdir(parents=True)
            self._review(
                **{"masked": 0o755, "rel-masked": 0o755, "overridden": 0o755, "rerun": 0o755}
            )

            for name in ("var", "masked", "rel-masked", "overridden", "run-covered", "rerun"):
                p = root / "var" if name == "var" else root / "var" / name
                p.mkdir(parents=True, exist_ok=True)

            (root / "usr" / "lib" / "tmpfiles.d" / "var.conf").write_text(
                "q /var 0755 - - -\n", encoding="utf-8"
            )
            # Masked by absolute symlink to /dev/null in /etc/tmpfiles.d
            (root / "usr" / "lib" / "tmpfiles.d" / "masked.conf").write_text(
                "d /var/masked 0755 root root -\n", encoding="utf-8"
            )
            os.symlink("/dev/null", root / "etc" / "tmpfiles.d" / "masked.conf")

            # Masked by relative symlink to ../../dev/null in /etc/tmpfiles.d
            (root / "usr" / "lib" / "tmpfiles.d" / "rel-masked.conf").write_text(
                "d /var/rel-masked 0755 root root -\n", encoding="utf-8"
            )
            os.symlink("../../dev/null", root / "etc" / "tmpfiles.d" / "rel-masked.conf")

            # Dangling symlink must be ignored without crashing
            os.symlink("/does/not/exist.conf", root / "etc" / "tmpfiles.d" / "dangling.conf")

            # Overridden in /etc/tmpfiles.d to exclude directory rule
            (root / "usr" / "lib" / "tmpfiles.d" / "override.conf").write_text(
                "d /var/overridden 0755 root root -\n", encoding="utf-8"
            )
            (root / "etc" / "tmpfiles.d" / "override.conf").write_text(
                "x /var/overridden\n", encoding="utf-8"
            )

            # Covered in /run/tmpfiles.d
            (root / "run" / "tmpfiles.d" / "run.conf").write_text(
                "d /var/run-covered 0755 root root -\n", encoding="utf-8"
            )

            # Pre-existing output file should be ignored when scanning
            out.write_text("d /var/rerun 0755 root root -\n", encoding="utf-8")

            rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 0)
            lines = [
                line
                for line in out.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")
            ]
            paths = {line.split()[1] for line in lines}
            self.assertEqual(
                paths, {"/var/masked", "/var/rel-masked", "/var/overridden", "/var/rerun"}
            )

    def test_escaped_paths_in_existing_rules_match_real_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"
            (root / "var" / "my dir").mkdir()
            (root / "var" / "100%").mkdir()
            (root / "var" / r"a\b").mkdir()
            (root / "usr" / "lib" / "tmpfiles.d" / "escaped.conf").write_text(
                "q /var 0755 - - -\n"
                r"d /var/my\x20dir 0755 root root -" "\n"
                "d /var/100%% 0755 root root -\n"
                r"d /var/a\\b 0755 root root -" "\n",
                encoding="utf-8",
            )
            rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 0)
            lines = [
                line
                for line in out.read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")
            ]
            self.assertEqual(lines, [])

    def test_symlinks_covered_by_L_pass_without_recursing_and_uncovered_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"
            (root / "usr" / "lib" / "tmpfiles.d" / "var.conf").write_text(
                "q /var 0755 - - -\nL /var/run - - - - ../run\n", encoding="utf-8"
            )
            # Symlink to a directory that contains a file; scan_var must NOT recurse into it.
            (root / "run").mkdir()
            (root / "run" / "daemon.pid").write_text("1234\n", encoding="utf-8")
            os.symlink("../run", root / "var" / "run")

            self.assertEqual(
                var_tmpfiles.main(["--root", str(root), "--output", str(out)]), 0
            )

            os.symlink("../other", root / "var" / "stray-link")
            out.unlink()
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())
            self.assertIn("/var/stray-link", stderr.getvalue())
            self.assertIn("symlink", stderr.getvalue())

    def test_safe_to_drop_and_C_rules_pass_while_unaccounted_files_and_fifos_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_root(tmp)
            out = root / "usr" / "lib" / "tmpfiles.d" / "zz-dakota-var.conf"
            (root / "usr" / "lib" / "tmpfiles.d" / "var.conf").write_text(
                "q /var 0755 - - -\n"
                "d /var/cache 0755 - - -\n"
                "d /var/lib 0755 - - -\n"
                "d /var/log 0755 - - -\n"
                "C /var/cache/seeded 0644 root root - /usr/lib/seeded\n"
                "f /var/log/only-f 0644 root root -\n",
                encoding="utf-8",
            )
            for rel in (
                "var/db/Makefile",
                "var/lib/passim/data/a948904f2f0f479b8f8197694b30184b0d2ed1c1cd2a1ec0fb85d299a192a447-HELLO.md",
                "var/cache/seeded",
            ):
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("ok\n", encoding="utf-8")

            self.assertEqual(
                var_tmpfiles.main(["--root", str(root), "--output", str(out)]), 0
            )

            # Unaccounted regular file with only an `f` rule + FIFO must fail
            only_f = root / "var" / "log" / "only-f"
            only_f.parent.mkdir(parents=True, exist_ok=True)
            only_f.write_text("unexpected\n", encoding="utf-8")
            os.mkfifo(root / "var" / "test.fifo")
            out.unlink()

            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = var_tmpfiles.main(["--root", str(root), "--output", str(out)])
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())
            err = stderr.getvalue()
            self.assertIn("/var/log/only-f", err)
            self.assertIn("/var/test.fifo", err)
            self.assertIn("fifo", err)

    def test_path_escaping(self):
        self.assertEqual(
            var_tmpfiles.escape_tmpfiles_path("/var/lib/a b%c\\d"),
            r"/var/lib/a\x20b%%c\\d",
        )

    def test_repo_wiring(self):
        stack = (REPO / "elements/oci/layers/bluefin-stack.bst").read_text(
            encoding="utf-8"
        )
        tool = (REPO / "elements/oci/var-tmpfiles-tool.bst").read_text(
            encoding="utf-8"
        )
        libvirt = (REPO / "elements/bluefin/libvirt.bst").read_text(encoding="utf-8")
        base = (REPO / "elements/oci/bluefin-base.bst").read_text(encoding="utf-8")
        nvidia_base = (REPO / "elements/oci/bluefin-nvidia-base.bst").read_text(
            encoding="utf-8"
        )

        self.assertIn("oci/var-tmpfiles-tool.bst", stack)
        gen_idx = stack.index("var_tmpfiles.py --root / --output /usr/lib/tmpfiles.d/zz-dakota-var.conf")
        rm_idx = stack.index("rm -rfv /home /root /opt /mnt /srv /var /ostree /usr/local")
        self.assertLess(gen_idx, rm_idx)
        self.assertIn("devel:", tool)
        self.assertIn("/usr/lib/dakota-build", tool)

        self.assertIn("d %{localstatedir}/lib/swtpm-localca 0750 tss root -", libvirt)
        self.assertIn("d %{localstatedir}/log/swtpm/libvirt/qemu 0750 tss tss -", libvirt)

        for content in (base, nvidia_base):
            self.assertIn("oci/mandb-prebuild-tool.bst", content)
            self.assertIn("sh /mandb-tool/prebuild-mandb.sh /layer", content)
            self.assertLess(
                content.index("prebuild-mandb.sh"), content.index("build-oci")
            )


if __name__ == "__main__":
    unittest.main()
