#!/usr/bin/env python3
"""Offline safety tests for ownership sidecar metadata."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ownership_metadata", ROOT / "scripts/ownership_metadata.py")
assert SPEC and SPEC.loader
metadata = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metadata)


def finalize_fixture(root, basis_path, arch, variant, output):
    """Construct an exact snapshot for unit tests without a production CLI mode."""
    owners, _, layer_artifact, basis_digest = metadata._load_basis(basis_path)
    payload = metadata._final_payload(metadata.snapshot(root), owners, layer_artifact,
                                      basis_digest, arch, variant, "sha256:" + "0" * 64)
    metadata._write_json(output, payload)


class OwnershipMetadataTests(unittest.TestCase):
    def make_root(self, directory: Path) -> Path:
        root = directory / "root"
        (root / "usr/lib").mkdir(parents=True)
        (root / "usr/bin").mkdir()
        (root / "usr/lib/os-release").write_text("VERSION_ID=0\nIMAGE_VERSION=0\nNAME=Dakota\n")
        executable = root / "usr/bin/tool"
        executable.write_text("tool\n")
        executable.chmod(0o755)
        os.symlink("tool", root / "usr/bin/link")
        os.link(executable, root / "usr/bin/tool-alias")
        return root

    def basis(self, root: Path, destination: Path) -> Path:
        structure = metadata._structure(root)
        entries = []
        for path, file_type in structure.items():
            if file_type in ("file", "symlink"):
                entries.append({
                    "path": "/" + path,
                    "component": "bluefin/tool.bst",
                    "producer": "bluefin:bluefin/tool.bst",
                    "interval": "weekly",
                })
        destination.write_text(json.dumps({
            "schema": 3,
            "layer_artifact": "bluefin/oci-layers-bluefin/fixture",
            "structure": structure,
            "entries": entries,
        }))
        return destination

    def test_finalize_and_exact_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            basis = self.basis(root, tmp / "basis.json")
            sidecar = tmp / "sidecar.json"
            metadata.verify_basis(root, basis)
            finalize_fixture(root, basis, "x86_64", "default", sidecar)
            manifest = tmp / "manifest.tsv"
            metadata.validate_exported(root, sidecar, "x86_64", "default", manifest)
            release = root / "usr/lib/os-release"
            release_mtime = os.stat(release).st_mtime_ns
            release.write_text("VERSION_ID=20260101\nIMAGE_VERSION=20260101\nNAME=Dakota\n")
            os.utime(release, ns=(release_mtime, release_mtime))
            with self.assertRaisesRegex(ValueError, "unexplained changes"):
                metadata.validate_exported(root, sidecar, "x86_64", "default", manifest)
            release.write_text("VERSION_ID=0\nIMAGE_VERSION=0\nNAME=Dakota\n")
            os.utime(release, ns=(release_mtime, release_mtime))
            metadata.validate_exported(root, sidecar, "x86_64", "default", manifest)
            self.assertIn("/usr/bin/tool\tbluefin/tool.bst\tweekly", manifest.read_text())

    def test_oci_finalization_and_immutable_image_rebinding(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            basis = self.basis(root, tmp / "basis.json")
            layout = tmp / "layout"
            blobs = layout / "blobs/sha256"
            blobs.mkdir(parents=True)
            layer = tmp / "layer.tar"
            with tarfile.open(layer, "w", format=tarfile.GNU_FORMAT) as archive:
                for child in sorted(root.iterdir()):
                    archive.add(child, arcname=child.name, recursive=True)
            layer_digest = hashlib.sha256(layer.read_bytes()).hexdigest()
            (blobs / layer_digest).write_bytes(layer.read_bytes())
            config = b"{}"
            config_digest = hashlib.sha256(config).hexdigest()
            (blobs / config_digest).write_bytes(config)
            manifest_data = {
                "schemaVersion": 2,
                "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": "sha256:" + config_digest, "size": len(config)},
                "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": "sha256:" + layer_digest, "size": layer.stat().st_size}],
            }
            manifest_bytes = json.dumps(manifest_data, separators=(",", ":")).encode()
            manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
            (blobs / manifest_digest).write_bytes(manifest_bytes)
            (layout / "index.json").write_text(json.dumps({
                "schemaVersion": 2,
                "manifests": [{"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": "sha256:" + manifest_digest, "size": len(manifest_bytes)}],
            }))
            (layout / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')

            source_sidecar = tmp / "source.json"
            metadata.finalize_oci(layout, root, basis, "amd64", "default", source_sidecar)
            source = json.loads(source_sidecar.read_text())
            self.assertEqual(source["binding"], "oci-layout")
            self.assertEqual(source["oci_manifest_digest"], "sha256:" + manifest_digest)

            exported = tmp / "exported"
            exported.mkdir()
            with tarfile.open(layer) as archive:
                archive.extractall(exported, filter="data")
            link_mtime = source["snapshot"]["usr/bin/link"]["mtime_ns"]
            os.utime(exported / "usr/bin/link", ns=(link_mtime, link_mtime), follow_symlinks=False)
            release = exported / "usr/lib/os-release"
            release_mtime = os.stat(release).st_mtime_ns
            release.write_text("VERSION_ID=20260101\nIMAGE_VERSION=20260101\nNAME=Dakota\n")
            os.utime(release, ns=(release_mtime, release_mtime))
            rebound = tmp / "rebound.json"
            manifest_tsv = tmp / "manifest.tsv"
            actual_release = metadata.snapshot(exported)["usr/lib/os-release"]
            self.assertTrue(metadata._os_release_change(
                source["snapshot"]["usr/lib/os-release"], actual_release
            ), (source["snapshot"]["usr/lib/os-release"], actual_release))
            image_id = "a" * 64
            actual_tree = metadata.snapshot(exported)
            differences = {
                path: (source["snapshot"].get(path), actual_tree.get(path))
                for path in sorted(set(source["snapshot"]) | set(actual_tree))
                if source["snapshot"].get(path) != actual_tree.get(path)
            }
            self.assertEqual(set(differences), {"usr/lib/os-release"}, differences)
            metadata.rebind_exported(exported, source_sidecar, image_id, "amd64", "default", rebound, manifest_tsv)
            final = json.loads(rebound.read_text())
            self.assertEqual(final["binding"], "final-image")
            self.assertEqual(final["image_id"], image_id)
            metadata.validate_exported(exported, rebound, "amd64", "default", manifest_tsv)
            (exported / "usr/bin/tool").write_text("tampered")
            with self.assertRaisesRegex(ValueError, "unexplained changes"):
                metadata.validate_exported(exported, rebound, None, None, None)

    def test_chunkify_rejects_tsv_corruption_and_freezes_validated_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            sidecar, manifest, frozen = tmp / "final.json", tmp / "manifest.tsv", tmp / "frozen.tsv"
            finalize_fixture(root, self.basis(root, tmp / "basis.json"), "amd64", "default", sidecar)
            state = json.loads(sidecar.read_text())
            state.update(binding="final-image", image_id="a" * 64)
            sidecar.write_text(json.dumps(state))
            metadata.validate_exported(root, sidecar, None, None, manifest)
            original = manifest.read_bytes()
            for data in (b"", original[:40], original.replace(b"weekly", b"monthly")):
                manifest.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "TSV does not match"):
                    metadata.prepare_chunkify_manifest(sidecar, "a" * 64, manifest, frozen)
                self.assertFalse(frozen.exists())
            manifest.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "not bound"):
                metadata.prepare_chunkify_manifest(sidecar, "b" * 64, manifest, frozen)
            metadata.prepare_chunkify_manifest(sidecar, "a" * 64, manifest, frozen)
            manifest.write_bytes(b"changed after validation")
            self.assertEqual(frozen.read_bytes(), original)

    def test_no_fixture_only_cli_command(self):
        result = subprocess.run([sys.executable, ROOT / "scripts/ownership_metadata.py", "finalize"],
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid choice", result.stderr)

    def test_rejects_mismatch_variant_drift_and_hardlink_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            basis = self.basis(root, tmp / "basis.json")
            sidecar = tmp / "sidecar.json"
            finalize_fixture(root, basis, "x86_64", "nvidia", sidecar)
            with self.assertRaisesRegex(ValueError, "variant"):
                metadata.validate_exported(root, sidecar, None, "default", None)
            final = json.loads(sidecar.read_text())
            for entry in final["entries"]:
                if entry["path"] == "/usr/bin/tool-alias":
                    entry["component"] = "other.bst"
            sidecar.write_text(json.dumps(final))
            with self.assertRaisesRegex(ValueError, "conflicting hardlink"):
                metadata.validate_exported(root, sidecar, None, None, None)
            (root / "usr/bin/unexpected").write_text("drift")
            with self.assertRaisesRegex(ValueError, "unexplained changes"):
                metadata.validate_exported(root, sidecar, None, None, None)

    def test_symlink_is_not_followed_and_basis_checks_structure_not_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            outside = tmp / "outside"
            outside.write_text("outside")
            os.symlink(outside, root / "usr/bin/outside")
            tree = metadata.snapshot(root)
            self.assertEqual(tree["usr/bin/outside"]["type"], "symlink")
            self.assertNotIn("outside", tree)
            basis = self.basis(root, tmp / "basis.json")

            # Ownership remains valid if a cache-equivalent artifact realization
            # differs only in bytes; finalization binds those exact bytes later.
            (root / "usr/bin/tool").write_text("different realization")
            metadata.verify_basis(root, basis)
            (root / "usr/bin/tool").unlink()
            (root / "usr/bin/tool").mkdir()
            with self.assertRaisesRegex(ValueError, "structure"):
                metadata.verify_basis(root, basis)

    def test_snapshot_records_xattrs_and_export_rejects_xattr_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            root = self.make_root(tmp)
            tool = root / "usr/bin/tool"
            try:
                os.setxattr(tool, "user.dakota-test", b"one")
            except OSError as error:
                self.skipTest(f"test filesystem does not support user xattrs: {error}")
            basis = self.basis(root, tmp / "basis.json")
            sidecar = tmp / "sidecar.json"
            finalize_fixture(root, basis, "x86_64", "default", sidecar)
            final = json.loads(sidecar.read_text())
            self.assertIn("user.dakota-test", final["snapshot"]["usr/bin/tool"]["xattrs"])
            os.setxattr(tool, "user.dakota-test", b"two")
            with self.assertRaisesRegex(ValueError, "unexplained changes"):
                metadata.validate_exported(root, sidecar, None, None, None)


class FuzzHardeningTests(unittest.TestCase):
    """Fail-closed behavior for damaged inputs reported in #2236."""

    def make_layer(self, tmp: Path, blob: bytes) -> Path:
        layout = tmp / "layout"
        blobs = layout / "blobs/sha256"
        blobs.mkdir(parents=True, exist_ok=True)
        layer_digest = hashlib.sha256(blob).hexdigest()
        (blobs / layer_digest).write_bytes(blob)
        manifest = json.dumps({
            "schemaVersion": 2,
            "layers": [{
                "digest": "sha256:" + layer_digest,
                "mediaType": "application/vnd.oci.image.layer.v1.tar",
                "size": len(blob),
            }],
        }, sort_keys=True, separators=(",", ":")).encode()
        manifest_digest = hashlib.sha256(manifest).hexdigest()
        (blobs / manifest_digest).write_bytes(manifest)
        (layout / "index.json").write_text(json.dumps({
            "manifests": [{"digest": "sha256:" + manifest_digest}],
        }))
        return layout

    def tar_bytes(self, names: list[str]) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for name in names:
                payload = name.encode()
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
        return buffer.getvalue()

    def test_damaged_second_header_is_not_silently_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            blob = bytearray(self.tar_bytes(["a", "b", "c"]))
            blob[1024:1032] = b"\xff" * 8
            layout = self.make_layer(tmp, bytes(blob))
            with self.assertRaisesRegex(ValueError, "damaged OCI layer tar"):
                metadata.oci_snapshot(layout)
            blob_path = tmp / "blob.tar"
            blob_path.write_bytes(bytes(blob))
            with self.assertRaisesRegex(ValueError, "damaged OCI layer tar"):
                metadata._layer_structure(blob_path)

    def test_oversized_sparse_declaration_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            info = tarfile.TarInfo("huge")
            info.size = 3 * 1024 ** 3
            blob = info.tobuf(format=tarfile.GNU_FORMAT) + b"\0" * 2048
            layout = self.make_layer(tmp, blob)
            with self.assertRaisesRegex(ValueError, "exceeds blob size"):
                metadata.oci_snapshot(layout)

    def test_deeply_nested_and_huge_integer_json_fail_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.json"
            path.write_text("[" * 100000 + "]" * 100000)
            # Depending on the interpreter's C JSON recursion limit this either
            # raises RecursionError (handled via _fail) or parses to a list
            # (rejected as non-object); neither may escape as a traceback.
            with self.assertRaises(ValueError):
                metadata._read_json(path)
            path.write_text('{"n": ' + "9" * 5000 + "}")
            with self.assertRaisesRegex(ValueError, "cannot parse metadata"):
                metadata._read_json(path)

    def test_nonfinite_and_huge_mtimes_fail_cleanly(self) -> None:
        for value in ("nan", "inf", "-inf", "1e999999"):
            with self.subTest(value=value):
                info = tarfile.TarInfo("a")
                info.pax_headers = {"mtime": value}
                with self.assertRaisesRegex(ValueError, "OCI layer mtime"):
                    metadata._tar_mtime_ns(info)

    def test_invalid_snapshot_record_and_sidecar_fail_cleanly(self) -> None:
        with self.assertRaisesRegex(ValueError, "invalid snapshot record"):
            metadata._validate_entries([{"path": "/a", "component": "c", "interval": "i"}],
                                       {"a": "not-an-object"})
        with self.assertRaisesRegex(ValueError, "invalid snapshot record"):
            metadata._validate_entries([{"path": "/a", "component": "c", "interval": "i"}],
                                       {"a": {"mode": 0o644}})
        with tempfile.TemporaryDirectory() as temporary:
            sidecar = Path(temporary) / "final.json"
            payload = {
                "schema": metadata.SCHEMA,
                "arch": "x86_64",
                "variant": "default",
                "basis_sha256": "0" * 64,
                "layer_artifact": "fixture",
                "oci_manifest_digest": "sha256:" + "0" * 64,
                "binding": "final-image",
                "snapshot_sha256": metadata._canonical({"a": None}),
                "snapshot": {"a": None},
                "entries": [],
            }
            sidecar.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "invalid snapshot record"):
                metadata._load_final(sidecar)

    def test_empty_layer_and_bad_sparse_map_fail_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            layout = self.make_layer(tmp, b"")
            with self.assertRaisesRegex(ValueError, "cannot read OCI layer tar"):
                metadata.oci_snapshot(layout)
            info = tarfile.TarInfo("sparse")
            info.pax_headers = {"GNU.sparse.map": "not-a-sparse-map", "GNU.sparse.size": "10"}
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w") as archive:
                archive.addfile(info, io.BytesIO(b""))
            layout = self.make_layer(tmp, buffer.getvalue())
            with self.assertRaises(ValueError):
                metadata.oci_snapshot(layout)

    def test_missing_blob_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            layout = Path(temporary) / "layout"
            blobs = layout / "blobs/sha256"
            blobs.mkdir(parents=True)
            (layout / "index.json").write_text(json.dumps({
                "manifests": [{"digest": "sha256:" + "0" * 64}],
            }))
            with self.assertRaisesRegex(ValueError, "cannot read blob"):
                metadata._manifest_from_layout(layout)

    def test_cli_reports_damaged_layer_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tmp = Path(temporary)
            blob = bytearray(self.tar_bytes(["a", "b", "c"]))
            blob[1024:1032] = b"\xff" * 8
            layout = self.make_layer(tmp, bytes(blob))
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/ownership_metadata.py"),
                 "finalize-oci", "--layout", str(layout), "--root", str(tmp / "root"),
                 "--basis", str(tmp / "basis.json"), "--arch", "amd64",
                 "--variant", "default", "--output", str(tmp / "out.json")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("ownership metadata:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
