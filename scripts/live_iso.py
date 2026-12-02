#!/usr/bin/env python3
"""Build the live ISO into .build-iso/ (the `just iso` recipe).

usage: live_iso.py [--var-tree DIR] [IMAGE ORIGIN]

Without arguments the ISO comes from oci/bluefin.bst, entirely inside
BuildStream (iso/live.bst). That is the form for local work.

With IMAGE and ORIGIN it comes from an exported or published image. IMAGE is
anything skopeo reads; ORIGIN is the reference the installed system updates
from. BuildStream then only supplies the tools (iso/tools.bst) as a sandbox,
and files/live-iso/build.py runs inside it.

--var-tree DIR copies DIR into the deployment's /var (build.py's
SEED_VAR_TREE), for example a prepared /var/lib/flatpak so the live session
and the installed system have apps without a network. It needs IMAGE.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".build-iso"
# registry/name:tag, the form bootc records as the image to update from.
ORIGIN = re.compile(r"[a-z0-9.-]+(/[a-z0-9._-]+)+:[A-Za-z0-9._-]+")
# The date written into the filesystems, so the same input gives the same ISO.
SOURCE_DATE_EPOCH = "1321009871"


def origin_problem(origin: str) -> str:
    """Why ORIGIN cannot be used, or an empty string."""
    if ORIGIN.fullmatch(origin):
        return ""
    return f"ORIGIN must be registry/name:tag, not {origin!r}"


# Where --var-tree appears inside the BuildStream container and the sandbox.
VAR_TREE_MOUNT = "/src/.build-iso/var-tree"


def sandbox_command(origin: str, var_tree: bool = False) -> list[str]:
    """The `just bst shell` call that runs build.py on the copied image.

    The sandbox root is read-only, so every path the build writes is a mount
    of a directory under .build-iso (seen as /src/.build-iso in the
    BuildStream container).
    """
    mounts: list[str] = []
    for host, inside in (("image", "/image"), ("work", "/build"), ("out", "/out")):
        mounts += ["--mount", f"/src/.build-iso/{host}", inside]
    extra_env: list[str] = []
    if var_tree:
        mounts += ["--mount", VAR_TREE_MOUNT, "/var-tree"]
        extra_env.append("SEED_VAR_TREE=/var-tree")
    return [
        "just", "bst", "shell", *mounts, "iso/tools.bst", "--",
        "env", "WORK=/build", "ROOT_WORK=/build", "TMPDIR=/build", *extra_env,
        f"SOURCE_DATE_EPOCH={SOURCE_DATE_EPOCH}",
        "python3", "/usr/libexec/dakota-live-iso/build.py", "/image", "/out", origin,
    ]


def run(command: list[str], env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True, env=env)


def var_tree_problem(var_tree: str) -> str:
    """Why --var-tree DIR cannot be used, or an empty string."""
    path = Path(var_tree)
    if not path.is_absolute():
        return f"--var-tree must be an absolute path, not {var_tree!r}"
    # It reaches podman through BST_PODMAN_EXTRA_ARGS, which is word-split.
    if any(c.isspace() for c in var_tree) or ":" in var_tree:
        return f"--var-tree must not contain whitespace or ':': {var_tree!r}"
    if not path.is_dir():
        return f"--var-tree {var_tree!r} is not a directory"
    return ""


def var_tree_env(var_tree: str) -> dict[str, str]:
    """The environment that binds DIR into the BuildStream container, read-only."""
    env = dict(os.environ)
    extra = env.get("BST_PODMAN_EXTRA_ARGS", "")
    env["BST_PODMAN_EXTRA_ARGS"] = f"{extra} -v {var_tree}:{VAR_TREE_MOUNT}:ro".strip()
    return env


def build_from_buildstream() -> None:
    run(["just", "bst", "build", "iso/live.bst"])
    run(["just", "bst", "artifact", "checkout", "iso/live.bst", "--deps", "none",
         "--directory", "/src/.build-iso"])


def build_from_image(image: str, origin: str, var_tree: str = "") -> None:
    for name in ("work", "out"):
        (OUT / name).mkdir(parents=True)
    # --preserve-digests: the installed system records the manifest digest,
    # and it has to be the one the registry serves.
    run(["skopeo", "copy", "--preserve-digests", image, f"oci:{OUT / 'image'}:{origin}"])
    run(["just", "bst", "build", "iso/tools.bst"])
    run(sandbox_command(origin, bool(var_tree)), env=var_tree_env(var_tree) if var_tree else None)
    for produced in (OUT / "out").iterdir():
        shutil.move(produced, OUT / produced.name)
    for name in ("work", "out", "image"):
        shutil.rmtree(OUT / name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", nargs="?", default="")
    parser.add_argument("origin", nargs="?", default="")
    parser.add_argument("--var-tree", default="", help="directory copied into the deployment's /var")
    args = parser.parse_args(argv)
    if args.image:
        problem = origin_problem(args.origin)
        if problem:
            print(f"usage: just iso IMAGE ORIGIN. {problem}", file=sys.stderr)
            return 1
    if args.var_tree:
        problem = var_tree_problem(args.var_tree) if args.image else "--var-tree needs IMAGE and ORIGIN"
        if problem:
            print(problem, file=sys.stderr)
            return 1
    shutil.rmtree(OUT, ignore_errors=True)
    try:
        if args.image:
            build_from_image(args.image, args.origin, args.var_tree)
        else:
            build_from_buildstream()
    except subprocess.CalledProcessError as error:
        print(f"live ISO build failed: {error.cmd[0]} exited with {error.returncode}", file=sys.stderr)
        return 1
    for produced in sorted(OUT.iterdir()):
        print(f"{produced.stat().st_size:>12}  {produced.name}")
    print((OUT / "dakota-live.json").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
