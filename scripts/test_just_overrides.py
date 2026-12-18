#!/usr/bin/env python3
"""Generic static checks for files/just-overrides/*.just recipes."""

import json
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
JUSTFILES = sorted((ROOT / "files/just-overrides").glob("*.just"))


def _dump_just(path: Path) -> dict:
    proc = subprocess.run(
        ["just", "--justfile", str(path), "--dump", "--dump-format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _iter_variable_refs(node: object):
    if isinstance(node, list):
        if len(node) == 2 and node[0] == "variable" and isinstance(node[1], str):
            yield node[1]
        for item in node:
            yield from _iter_variable_refs(item)
    elif isinstance(node, dict):
        for val in node.values():
            yield from _iter_variable_refs(val)


class JustOverridesTests(unittest.TestCase):
    def test_all_justfiles_parse(self) -> None:
        self.assertTrue(JUSTFILES, "No .just files found in files/just-overrides")
        for path in JUSTFILES:
            with self.subTest(justfile=path.name):
                res = subprocess.run(
                    ["just", "--justfile", str(path), "--list"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                _dump_just(path)

    def test_no_global_positional_arguments(self) -> None:
        for path in JUSTFILES:
            with self.subTest(justfile=path.name):
                data = _dump_just(path)
                self.assertFalse(data["settings"]["positional_arguments"])

    def test_no_unused_top_level_assignments(self) -> None:
        for path in JUSTFILES:
            with self.subTest(justfile=path.name):
                data = _dump_just(path)
                used = set(_iter_variable_refs(data["recipes"]))
                for name, expr in data["assignments"].items():
                    other = {k: v for k, v in data["assignments"].items() if k != name}
                    if name in used or name in set(_iter_variable_refs(other)):
                        continue
                    self.fail(f"Unused top-level assignment '{name}' in {path.name}")

    def test_recipe_interpolations_are_quoted(self) -> None:
        for path in JUSTFILES:
            data = _dump_just(path)
            for name, recipe in data["recipes"].items():
                for line in recipe["body"]:
                    for frag in line:
                        if isinstance(frag, list):
                            with self.subTest(justfile=path.name, recipe=name):
                                self.assertTrue(
                                    len(frag) == 1
                                    and isinstance(frag[0], list)
                                    and frag[0][:2] == ["call", "quote"],
                                    f"Unquoted interpolation in {path.name}:{name}: {frag}",
                                )

    def test_bash_shebang_recipes_pass_syntax_check(self) -> None:
        for path in JUSTFILES:
            data = _dump_just(path)
            for name, recipe in data["recipes"].items():
                if not recipe["shebang"] or not recipe["body"]:
                    continue
                first_line = "".join(
                    frag if isinstance(frag, str) else "placeholder"
                    for frag in recipe["body"][0]
                )
                if "bash" not in first_line:
                    continue
                script = "\n".join(
                    "".join(
                        frag if isinstance(frag, str) else "'placeholder'"
                        for frag in line
                    )
                    for line in recipe["body"]
                )
                with self.subTest(justfile=path.name, recipe=name):
                    res = subprocess.run(
                        ["bash", "-n"],
                        input=script,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
