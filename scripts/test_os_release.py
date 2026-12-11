#!/usr/bin/env python3
"""FDSDK_VERSION in include/os-release.yml.

The build reads the Freedesktop SDK release from the metainfo that
freedesktop-sdk.bst:components/os-release.bst generates from the junction's
NEWS.yml. These tests run that build-command snippet, taken from the include
itself, against metainfo in the form `appstreamcli news-to-metainfo` writes.
"""

import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]
INCLUDE = REPOSITORY / "include/os-release.yml"
METAINFO = "metainfo/org.freedesktop.Platform.metainfo.xml"


def metainfo(*versions: str) -> str:
    releases = "".join(
        f'    <release type="stable" version="{v}" date="2026-12-02T00:00:00Z">\n'
        "      <description>\n        <p>Changes</p>\n      </description>\n"
        "    </release>\n" for v in versions)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<component type="runtime">\n'
            "  <id>org.freedesktop.Platform</id>\n"
            f"  <releases>\n{releases}  </releases>\n</component>\n")


class FdsdkVersionTests(unittest.TestCase):
    def setUp(self):
        text = INCLUDE.read_text()
        block = re.search(r"^( +)# FDSDK_VERSION: .*?^\1# FDSDK_VERSION end$", text,
                          re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(block, "FDSDK_VERSION snippet not found in include/os-release.yml")
        self.snippet = textwrap.dedent(block[0]) + '\nprintf "%s" "${FDSDK_VERSION}"\n'
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.datadir = Path(self.tmp.name)
        (self.datadir / "metainfo").mkdir()

    def run_snippet(self, content: str | None):
        if content is not None:
            (self.datadir / METAINFO).write_text(content)
        script = self.snippet.replace("%{datadir}", str(self.datadir))
        return subprocess.run(["bash", "-e", "-c", script], capture_output=True, text=True)

    def test_reads_the_release_of_the_junction(self):
        result = self.run_snippet(metainfo("freedesktop-sdk-26.08.6"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "26.08.6")

    def test_takes_the_newest_release(self):
        result = self.run_snippet(metainfo("freedesktop-sdk-27.08", "freedesktop-sdk-26.08.6"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "27.08")

    def test_fails_without_a_release(self):
        for content in (None, metainfo(), metainfo("26.08.6"), metainfo("freedesktop-sdk-26.08.x"),
                        metainfo("freedesktop-sdk-"), metainfo("freedesktop-sdk-26..08")):
            with self.subTest(content=content):
                result = self.run_snippet(content)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout, "")
                (self.datadir / METAINFO).unlink(missing_ok=True)

    def test_wiring(self):
        text = INCLUDE.read_text()
        build_depends = re.search(r"^build-depends:\n((?:  .*\n)+)", text, re.MULTILINE)[1]
        self.assertIn("  - freedesktop-sdk.bst:components/os-release.bst\n", build_depends)
        self.assertIn("  - core/sandbox-tools.bst\n", build_depends)
        # Read from the staged SDK element, never pinned in the environment.
        self.assertNotRegex(text, r"(?m)^  FDSDK_VERSION:")
        self.assertIn('      IMAGE_VERSION="${IMAGE_VERSION}"\n'
                      '      FDSDK_VERSION="${FDSDK_VERSION}"\n      EOF\n', text)
        # The snippet and the os-release heredoc run in one build command.
        command = text[text.index("# FDSDK_VERSION: "):]
        command = command[:command.index("\n    - ")]
        self.assertIn('cat >"%{install-root}%{indep-libdir}/os-release" <<EOF', command)


if __name__ == "__main__":
    unittest.main()
