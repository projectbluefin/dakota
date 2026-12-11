"""Tests for scripts/sbom_junctions.py (freedesktop-sdk release in the SPDX SBOM)."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from scripts import sbom_junctions

REPO = Path(__file__).resolve().parents[1]


def sbom(root="SPDXRef-oci-bluefin.bst"):
    """A minimal document in buildstream-sbom's layout."""
    return {
        "spdxVersion": "SPDX-2.3",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "dakota",
        "packages": [
            {"name": "bluefin", "SPDXID": root, "filesAnalyzed": False, "downloadLocation": "NOASSERTION"},
            {"name": "glib", "SPDXID": "SPDXRef-freedesktop-sdk.bst-components-glib.bst",
             "filesAnalyzed": False, "downloadLocation": "NOASSERTION"},
        ],
        "relationships": [
            {"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES", "relatedSpdxElement": root},
            {"spdxElementId": root, "relationshipType": "DEPENDS_ON",
             "relatedSpdxElement": "SPDXRef-freedesktop-sdk.bst-components-glib.bst"},
        ],
    }


class JunctionSourceTests(unittest.TestCase):
    def test_pinned_junction_resolves_to_a_release_and_gitlab_url(self):
        url, ref = sbom_junctions.junction_source()
        self.assertEqual(url, "https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git")
        pinned = re.search(r"(?m)^  ref: (\S+)$", (REPO / "elements/freedesktop-sdk.bst").read_text())[1]
        self.assertEqual(ref, pinned)
        self.assertRegex(sbom_junctions.release(ref), r"^\d+\.\d+(\.\d+)*$")

    def test_release_parsing(self):
        sha = "c5c56bafc5ffd18a979e91622533d0b6bc1b9406"
        self.assertEqual(sbom_junctions.release(f"freedesktop-sdk-26.08.6-0-g{sha}"), "26.08.6")
        self.assertEqual(sbom_junctions.release(f"freedesktop-sdk-26.08-12-g{sha}"), "26.08")
        self.assertIsNone(sbom_junctions.release(sha))
        self.assertIsNone(sbom_junctions.release(f"freedesktop-sdk-26.08.6-0-g{sha}-dirty"))


class AddJunctionTests(unittest.TestCase):
    URL = "https://gitlab.com/freedesktop-sdk/freedesktop-sdk.git"

    def test_entry_matches_buildstream_sbom_layout(self):
        doc = sbom()
        self.assertTrue(sbom_junctions.add_junction(doc, self.URL, "26.08.6"))
        packages = {p["SPDXID"]: p for p in doc["packages"]}
        element = packages["SPDXRef-freedesktop-sdk.bst"]
        source = packages["SPDXRef-freedesktop-sdk.bst-0"]
        self.assertEqual(element["downloadLocation"], "NOASSERTION")
        self.assertNotIn("versionInfo", element)
        self.assertEqual(
            {k: source[k] for k in ("name", "versionInfo", "downloadLocation", "sourceInfo")},
            {"name": "freedesktop-sdk", "versionInfo": "26.08.6",
             "downloadLocation": self.URL, "sourceInfo": "git_repo"},
        )
        for pkg in (element, source):
            self.assertEqual(pkg["externalRefs"], [{"referenceCategory": "OTHER", "referenceType": "bst-element",
                                                    "referenceLocator": "freedesktop-sdk.bst"}])
        self.assertIn({"spdxElementId": "SPDXRef-oci-bluefin.bst", "relationshipType": "DEPENDS_ON",
                       "relatedSpdxElement": "SPDXRef-freedesktop-sdk.bst"}, doc["relationships"])
        self.assertIn({"spdxElementId": "SPDXRef-freedesktop-sdk.bst", "relationshipType": "GENERATED_FROM",
                       "relatedSpdxElement": "SPDXRef-freedesktop-sdk.bst-0"}, doc["relationships"])

    def test_nvidia_root_is_found_from_describes(self):
        doc = sbom(root="SPDXRef-oci-bluefin-nvidia.bst")
        sbom_junctions.add_junction(doc, self.URL, "26.08.6")
        self.assertEqual(doc["relationships"][-2]["spdxElementId"], "SPDXRef-oci-bluefin-nvidia.bst")

    def test_second_run_changes_nothing(self):
        doc = sbom()
        sbom_junctions.add_junction(doc, self.URL, "26.08.6")
        before = json.dumps(doc)
        self.assertFalse(sbom_junctions.add_junction(doc, self.URL, "26.08.6"))
        self.assertEqual(json.dumps(doc), before)

    def test_document_without_a_single_root_is_rejected(self):
        doc = sbom()
        doc["relationships"] = doc["relationships"][1:]
        with self.assertRaises(sbom_junctions.SbomError):
            sbom_junctions.add_junction(doc, self.URL, "26.08.6")


class CliTests(unittest.TestCase):
    def run_cli(self, doc, ref=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dakota.spdx.json"
            path.write_text(json.dumps(doc, indent=2))
            out, err = io.StringIO(), io.StringIO()
            with ExitStack() as stack:
                stack.enter_context(redirect_stdout(out))
                stack.enter_context(redirect_stderr(err))
                if ref is not None:
                    stack.enter_context(mock.patch.object(
                        sbom_junctions, "junction_source", return_value=(AddJunctionTests.URL, ref)))
                code = sbom_junctions.main([str(path)])
            return code, json.loads(path.read_text()), err.getvalue()

    def test_cli_rewrites_the_file_with_the_pinned_release(self):
        code, doc, _ = self.run_cli(sbom())
        self.assertEqual(code, 0)
        expected = sbom_junctions.release(sbom_junctions.junction_source()[1])
        versions = [p.get("versionInfo") for p in doc["packages"] if p["SPDXID"] == "SPDXRef-freedesktop-sdk.bst-0"]
        self.assertEqual(versions, [expected])

    def test_non_release_ref_is_recorded_with_a_warning(self):
        code, doc, err = self.run_cli(sbom(), ref="0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(code, 0)
        self.assertIn("not a release tag", err)
        source = next(p for p in doc["packages"] if p["SPDXID"] == "SPDXRef-freedesktop-sdk.bst-0")
        self.assertEqual(source["versionInfo"], "0123456789abcdef0123456789abcdef01234567")

    def test_broken_document_fails(self):
        doc = sbom()
        doc["relationships"] = []
        code, after, err = self.run_cli(doc)
        self.assertEqual(code, 1)
        self.assertEqual(after, doc)
        self.assertIn("DESCRIBED", err)


class WiringTests(unittest.TestCase):
    def test_sbom_recipe_runs_the_script_after_buildstream_sbom(self):
        justfile = (REPO / "Justfile").read_text()
        recipe = justfile[justfile.index('sbom variant="default":'):]
        recipe = recipe[:recipe.index("\n[group(") if "\n[group(" in recipe else len(recipe)]
        generate = recipe.index("buildstream-sbom \"${ELEMENT}\"")
        junctions = recipe.index('python3 scripts/sbom_junctions.py "/src/${OUTFILE}"')
        self.assertLess(generate, junctions)
        self.assertLess(junctions, recipe.index('==> SBOM written to'))


if __name__ == "__main__":
    unittest.main()
