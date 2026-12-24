"""Guard that every offline scripts/test_*.py module is wired into just validate."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

OPT_IN_TESTS = {
    "test_ownership_buildstream": "opt-in live BuildStream/CAS fixture (DAKOTA_OWNERSHIP_REAL_BST=1)",
    "test_ownership_cold_cache": "standalone CLI script invoked via dedicated Justfile recipe",
    "test_ownership_export": "opt-in sudo/Podman export fixture (DAKOTA_OWNERSHIP_EXPORT_TEST=1)",
}


def _extract_validate_recipe(justfile_text: str, name: str = "validate") -> list[str]:
    """Return the body of a recipe, preceded by those of its dependencies."""
    lines = justfile_text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(f"{name}:")), None)
    if start is None:
        raise AssertionError(f"Could not find '{name}:' recipe in Justfile")

    body: list[str] = []
    for dependency in lines[start].partition(":")[2].split():
        body.extend(_extract_validate_recipe(justfile_text, dependency))
    for line in lines[start + 1:]:
        if line and not line[0].isspace():
            break
        body.append(line)
    return body


def _wired_validate_tests(justfile_text: str) -> set[str]:
    modules: set[str] = set()
    for line in _extract_validate_recipe(justfile_text):
        stripped = line.strip()
        if stripped.startswith("python3 -m unittest"):
            modules.update(re.findall(r"\bscripts\.(test_[a-zA-Z0-9_]+)\b", stripped))
    return modules


def _disk_script_tests() -> set[str]:
    return {path.stem for path in (REPO / "scripts").glob("test_*.py")}


class ValidateCoverageTests(unittest.TestCase):
    def setUp(self):
        self.justfile = (REPO / "Justfile").read_text()
        self.wired = _wired_validate_tests(self.justfile)
        self.on_disk = _disk_script_tests()

    def test_all_offline_script_tests_are_in_validate(self):
        missing = sorted(self.on_disk - set(OPT_IN_TESTS) - self.wired)
        self.assertEqual(
            missing,
            [],
            "Unreferenced test module(s) in scripts/: "
            f"{', '.join(missing)}. Add them to the 'validate:' recipe in Justfile "
            "or document them in OPT_IN_TESTS in scripts/test_validate_coverage.py.",
        )

    def test_opt_in_allowlist_is_accurate(self):
        stale = sorted(set(OPT_IN_TESTS) - self.on_disk)
        self.assertEqual(stale, [], f"OPT_IN_TESTS entry missing on disk: {', '.join(stale)}")
        overlap = sorted(set(OPT_IN_TESTS) & self.wired)
        self.assertEqual(
            overlap,
            [],
            f"OPT_IN_TESTS entry is also wired into validate: {', '.join(overlap)}",
        )

    def test_wired_validate_tests_exist_on_disk(self):
        missing = sorted(self.wired - self.on_disk)
        self.assertEqual(
            missing,
            [],
            f"Justfile validate recipe references missing test module(s): {', '.join(missing)}",
        )


if __name__ == "__main__":
    unittest.main()
