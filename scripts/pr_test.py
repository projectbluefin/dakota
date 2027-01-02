#!/usr/bin/env python3
"""Steps of the pr-test job in build.yml, and the ISO cleanup in pr-cleanup.yml.

usage: pr_test.py COMMAND [options]

  prepare       install the tools the tests need and log in to GHCR
  resolve       find the digest :pr-N points at and check its revision
  boot-disk     install the image to a disk with bootc and boot that disk
  iso-changed   report whether the pull request changes the live ISO
  update-changed  report whether it changes what an update depends on
  test-update   update from :stable to the image, then roll back
  build-iso     build the live ISO from the pushed image and boot it
  upload-iso    upload a booted ISO and its checksum to R2
  delete-isos   remove a pull request's ISOs from R2

Each command is one workflow step. Values a later step needs go to
$GITHUB_OUTPUT, results a person reads go to $GITHUB_STEP_SUMMARY.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installed_lifecycle import EXIT_SKIPPED  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Ubuntu package for each tool, and a file that shows it is installed. A
# runner image that already carries them skips the package manager.
TOOLS = {
    "skopeo": "/usr/bin/skopeo",
    "qemu-system-x86": "/usr/bin/qemu-system-x86_64",
    "ovmf": "/usr/share/OVMF/OVMF_CODE_4M.fd",
    "rclone": "/usr/bin/rclone",
    "mktorrent": "/usr/bin/mktorrent",
}
# A change under one of these means the ISO itself may have changed.
ISO_PATHS = re.compile(r"(elements/iso/|files/live-iso/|patches/btrfs-progs/|scripts/(iso_install_guest|iso_install_test|iso_smoke_boot|live_iso|pr_test)\.py$)")
# A change under one of these can break updating to the image or rolling back:
# bootc, the kernel and boot chain, the base junctions (which carry systemd),
# the image assembly, and the update test. Only the standard image is updated,
# so the NVIDIA and gaming kernels' own files do not count. This file is left
# out: it is mostly the ISO test, and ISO changes do not affect updates.
UPDATE_PATHS = re.compile(
    r"(elements/(freedesktop-sdk|gnome-build-meta|gnomeos-deps/bootc|core/linux-(fdsdk|module-cert))\.bst$"
    r"|elements/oci/(?!.*nvidia)"
    r"|elements/bluefin/(bootc-install-config|[a-z-]*kargs|zswap-config|(un)?signed-(efi|modules)|fedora-shim)\.bst$"
    r"|files/(boot-keys|bootc-install|linux)/"
    r"|patches/(freedesktop-sdk-dakota|gnome-build-meta|linux)/"
    r"|scripts/(bootc_lifecycle|installed_lifecycle|oci_append_layer|ownership_metadata)\.py$)")
# Splits the finished image into layers. The rest of the Justfile does not
# reach the image, so only a change to this recipe counts.
CHUNKIFY_RECIPE = re.compile(r"^chunkify .*:\n(?:(?:[ \t].*)?\n)*", re.MULTILINE)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# Above this the ESP may not boot from optical media; build.py enforces it too.
ESP_LIMIT_MB = 256
# The bucket projectbluefin/dakota-iso publishes to, and where it is served.
R2_BUCKET = "R2:testing"
PUBLIC_URL = "https://projectbluefin.dev"
TORRENT_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.moeking.me:6969/announce",
    "https://tracker.gbitt.info:443/announce",
    "https://tracker.tamersunion.org:443/announce",
    "wss://tracker.btorrent.xyz",
    "wss://tracker.openwebtorrent.com",
)
REVISION_LABEL = "org.opencontainers.image.revision"
LSBLK_PROFILE = Path("/etc/apparmor.d/lsblk")


# ── Decisions, kept free of side effects so they can be tested ─────────────

def iso_changed(paths: list[str]) -> bool:
    return any(ISO_PATHS.match(path) for path in paths)


def update_changed(paths: list[str], justfiles: tuple[str, str] = ("", "")) -> bool:
    """Whether updates need testing. `justfiles` is the Justfile before and after."""
    before, after = (CHUNKIFY_RECIPE.findall(text) for text in justfiles)
    return before != after or any(UPDATE_PATHS.match(path) for path in paths)


def iso_name(image: str, tag: str) -> str:
    """dakota-pr-12.iso for ghcr.io/projectbluefin/dakota and pr-12."""
    return f"{image.rsplit('/', 1)[-1]}-{tag}.iso"


def iso_note(name: str, size: int, sha256: str) -> dict:
    """What the pull request comment says about one uploaded ISO."""
    return {"name": name, "url": f"{PUBLIC_URL}/{name}", "size": human_size(size), "sha256": sha256}


def iso_section(notes: list[dict]) -> str:
    """The part of the pull request comment that offers the ISOs.

    Empty without notes: a pull request that does not change the ISO builds
    none, and its comment says nothing about one.
    """
    if not notes:
        return ""
    lines = ["### Live ISO ready", "",
             "Built from this pull request's image and installer. CI booted it and ran an install from it. "
             "The files are deleted automatically when this PR closes.", "",
             "| ISO | Size | SHA-256 |", "|---|---|---|"]
    for note in sorted(notes, key=lambda note: note["name"]):
        lines.append(f"| [{note['name']}]({note['url']}) | {note['size']} | `{note['sha256']}` |")
    first = sorted(note["name"] for note in notes)[0]
    lines += ["", "To check a download, fetch its `-CHECKSUM` file into the same folder:", "",
              "```bash", f"curl -LO {PUBLIC_URL}/{first}-CHECKSUM", f"sha256sum -c {first}-CHECKSUM", "```"]
    return "\n".join(lines) + "\n"


def iso_objects(images: list[str], tag: str) -> list[str]:
    """Every object a pull request's ISOs occupy in the bucket."""
    names = [iso_name(image, tag) for image in images]
    return [name + suffix for name in names for suffix in ("", "-CHECKSUM")]


def image_problem(inspect: dict, head_sha: str = "") -> str:
    """Why the inspected image cannot be tested, or ''."""
    digest = inspect.get("Digest", "")
    if not DIGEST.fullmatch(digest):
        return "the registry returned no usable digest"
    if not head_sha:
        return ""
    # pr-image labels every image it pushes. A tag without the label, or
    # with another commit, is one an earlier run left behind.
    revision = (inspect.get("Labels") or {}).get(REVISION_LABEL, "")
    if revision != head_sha:
        return f"it was built from {revision or 'an unknown commit'}, not {head_sha}"
    return ""


def rotation_moves(present: set[str], latest_name: str, keep: int = 3) -> tuple[list[tuple[str, str]], list[str]]:
    """Compute (moves, deletes) to rotate latest -> backup-1 -> ... -> backup-N."""
    prefix = f"{latest_name.removesuffix('.iso')}-backup"
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)\.iso(?:-CHECKSUM)?$")
    moves = [
        (f"{prefix}-{slot}.iso{s}", f"{prefix}-{slot + 1}.iso{s}")
        for slot in range(keep - 1, 0, -1)
        for s in ("", "-CHECKSUM")
        if f"{prefix}-{slot}.iso{s}" in present
    ] + [
        (f"{latest_name}{s}", f"{prefix}-1.iso{s}")
        for s in ("", "-CHECKSUM")
        if f"{latest_name}{s}" in present
    ]
    deletes = [n for n in sorted(present) if (m := pattern.match(n)) and int(m.group(1)) > keep]
    return moves, deletes


def metadata_problem(metadata: dict, digest: str, origin: str) -> str:
    """Why an ISO's metadata does not describe the pushed image, or ''."""
    if metadata.get("manifest_digest") != digest:
        return f"it carries {metadata.get('manifest_digest')}, not {digest}"
    if metadata.get("image_reference") != origin:
        return f"it updates from {metadata.get('image_reference')}, not {origin}"
    if not isinstance(metadata.get("esp_mb"), int) or metadata["esp_mb"] > ESP_LIMIT_MB:
        return f"its ESP is {metadata.get('esp_mb')} MiB, over the {ESP_LIMIT_MB} MiB limit"
    return ""


def checksum_line(path: Path) -> str:
    """The line `sha256sum NAME` prints, so `sha256sum -c` accepts the file."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return f"{digest.hexdigest()}  {path.name}\n"


def human_size(size: int) -> str:
    return f"{size / (1 << 30):.2f} GiB"


def torrent_command(name: str, build_date: str) -> list[str]:
    """Build the mktorrent command for an ISO in its own directory."""
    command = ["mktorrent"]
    for tracker in TORRENT_TRACKERS:
        command.extend(["-a", tracker])
    command.extend([
        "-l", "22",  # 4 MiB pieces; mktorrent 1.1 defaults to 256 KiB (~450 KB torrent for a ~5.5 GiB ISO).
        "-w", f"{PUBLIC_URL}/{name}",
        "-c", f"Bluefin ({name}) - {build_date}",
        "-o", f"{name}.torrent",
        name,
    ])
    return command


def rclone_environment(environment: dict[str, str]) -> dict[str, str] | None:
    """rclone's settings for the R2 remote, or None without credentials."""
    key, secret, endpoint = (environment.get(name, "") for name in ("R2_ACCESS_KEY", "R2_SECRET_KEY", "R2_ENDPOINT"))
    if not (key and secret and endpoint):
        return None
    return {
        **environment,
        "RCLONE_CONFIG_R2_TYPE": "s3",
        "RCLONE_CONFIG_R2_PROVIDER": "Cloudflare",
        "RCLONE_CONFIG_R2_REGION": "auto",
        "RCLONE_CONFIG_R2_ACCESS_KEY_ID": key,
        "RCLONE_CONFIG_R2_SECRET_ACCESS_KEY": secret,
        "RCLONE_CONFIG_R2_ENDPOINT": endpoint,
        "RCLONE_CONFIG_R2_NO_HEAD": "true",
    }


# ── Talking to the runner ─────────────────────────────────────────────────

class StepFailed(Exception):
    """A step's check failed; the message is the annotation."""


def run(command: list[str], **options) -> subprocess.CompletedProcess:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, check=True, **options)


def run_status(command: list[str], **options) -> int:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, check=False, **options).returncode


def append(variable: str, line: str) -> None:
    target = os.environ.get(variable)
    if target:
        with open(target, "a", encoding="utf-8") as stream:
            stream.write(line + "\n")
    else:
        print(f"{variable}: {line}")


def output(name: str, value: str) -> None:
    append("GITHUB_OUTPUT", f"{name}={value}")


def summary(line: str) -> None:
    append("GITHUB_STEP_SUMMARY", line)


def runner_temp() -> Path:
    return Path(os.environ.get("RUNNER_TEMP", "/tmp"))


def missing(tools: dict[str, str]) -> list[str]:
    """The packages whose marker file is not on this runner."""
    return [package for package, marker in tools.items() if not Path(marker).exists()]


def install(packages: list[str]) -> None:
    if not packages:
        return
    run(["sudo", "apt-get", "update", "-qq"])
    run(["sudo", "apt-get", "install", "-y", "-qq", *packages])


def smoke_boot(image: Path, media: str, log: Path) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    run([sys.executable, str(ROOT / "scripts/iso_smoke_boot.py"), str(image), "--media", media, "--log", str(log)])


def install_test(iso: Path, log: Path, second_disk: bool = False) -> None:
    """Install from the ISO, hand over to account setup, boot the result."""
    log.parent.mkdir(parents=True, exist_ok=True)
    shots = log.with_name(f"{log.stem}-screenshots")
    cmd = [sys.executable, str(ROOT / "scripts/iso_install_test.py"), str(iso), "--log", str(log),
           "--screenshots", str(shots), "--work", str(runner_temp())]
    if second_disk:
        cmd.append("--second-disk")
    run(cmd)


# ── Commands ──────────────────────────────────────────────────────────────

def unconfine_lsblk() -> None:
    """Let the image's lsblk read loop devices on an Ubuntu runner.

    Ubuntu attaches an AppArmor profile to /usr/bin/lsblk by path, so it also
    confines the lsblk of a container, and it denies reading /dev/loop*.
    `bootc install to-disk --via-loopback` asks lsblk for the type of the
    partitions it made on a loop device; denied, lsblk reports none and the
    install stops with "root partition 3 has type <none>".
    """
    if not LSBLK_PROFILE.exists():
        return
    result = subprocess.run(["sudo", "apparmor_parser", "--remove", str(LSBLK_PROFILE)],
                            capture_output=True, text=True)
    # Not loaded is as good as removed.
    if result.returncode != 0:
        print(f"apparmor_parser: {result.stderr.strip()}")


def prepare(args: argparse.Namespace) -> None:
    install(missing(TOOLS))
    unconfine_lsblk()
    if not Path("/dev/kvm").exists():
        raise StepFailed("no /dev/kvm on this runner; the boot tests need it")
    run(["sudo", "chmod", "666", "/dev/kvm"])
    token, actor = os.environ.get("GH_TOKEN", ""), os.environ.get("GH_ACTOR", "")
    if not (token and actor):
        raise StepFailed("GH_TOKEN and GH_ACTOR are needed to read the pushed images")
    # skopeo reads the image for the ISO as this user, podman pulls it for
    # the disk install as root; each keeps its own login. The runner has no
    # user runtime directory for skopeo's default credentials file, so the
    # login goes to a file of this job and later steps are pointed at it.
    credentials = runner_temp() / "registry-auth.json"
    login = ["login", "ghcr.io", "--username", actor, "--password-stdin"]
    run(["skopeo", *login, "--authfile", str(credentials)], input=token, text=True)
    append("GITHUB_ENV", f"REGISTRY_AUTH_FILE={credentials}")
    run(["sudo", "podman", *login], input=token, text=True)


def resolve(args: argparse.Namespace) -> None:
    reference = f"{args.image}:{args.tag}"
    inspect = json.loads(run(["skopeo", "inspect", "--no-tags", f"docker://{reference}"],
                             capture_output=True, text=True).stdout)
    problem = image_problem(inspect, args.head_sha)
    if problem:
        raise StepFailed(f"{reference} cannot be tested: {problem}")
    output("digest", inspect["Digest"])
    print(f"Testing {args.image}@{inspect['Digest']}")


def boot_disk(args: argparse.Namespace) -> None:
    """Install the image the way a machine gets it, then boot that disk."""
    pinned = f"{args.image}@{args.digest}"
    name = args.image.rsplit("/", 1)[-1]
    # `just generate-bootable-image` installs <name>:latest from root's
    # podman storage; the variant picks the name.
    variant = "nvidia" if name.endswith("-nvidia") else "default"
    local = f"localhost/{name}:latest"
    work = runner_temp()
    disk = work / "bootable.raw"
    try:
        run(["sudo", "podman", "pull", "--quiet", pinned])
        run(["sudo", "podman", "tag", pinned, local])
        run(["just", "generate-bootable-image", variant], cwd=ROOT, env={**os.environ, "BUILD_BASE_DIR": str(work)})
        run(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", str(disk)])
        smoke_boot(disk, "disk", args.logs / f"{name}-disk.log")
    finally:
        # The disk and the image are tens of GB the ISO build needs back.
        disk.unlink(missing_ok=True)
        subprocess.run(["sudo", "podman", "rmi", "-f", local, pinned], check=False, capture_output=True)
    summary(f"- `{args.image}:{args.tag}` boots from an installed disk")


def changed_paths() -> list[str]:
    """The files the pull request changes."""
    # The checkout is the pull request's merge commit; its first parent is
    # the base branch, so this diff is exactly what the pull request changes.
    run(["git", "fetch", "--quiet", "--no-tags", "--depth=2", "origin", os.environ.get("GITHUB_SHA", "HEAD")], cwd=ROOT)
    return run(["git", "diff", "--name-only", "HEAD^1", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")


def iso_changed_command(args: argparse.Namespace) -> None:
    if iso_changed(changed_paths()):
        output("changed", "true")
        print("This pull request changes the live ISO.")
    else:
        print("No live ISO changes in this pull request; not building an ISO.")


def update_changed_command(args: argparse.Namespace) -> None:
    paths = changed_paths()
    before, after = (run(["git", "show", f"{revision}:Justfile"], cwd=ROOT, capture_output=True, text=True).stdout
                     for revision in ("HEAD^1", "HEAD"))
    if update_changed(paths, (before, after)):
        output("changed", "true")
        print("This pull request changes what an update depends on.")
    else:
        print("Nothing an update depends on changes in this pull request; not testing an update.")


def update_from_stable(args: argparse.Namespace) -> None:
    """Install :stable, switch to the image, boot it, roll back, boot :stable."""
    # The disk is tens of GB, so it goes where boot-disk puts its own and not
    # in /tmp.
    result = run_status([sys.executable, str(ROOT / "scripts/installed_lifecycle.py"),
                         "--baseline", f"{args.image}:stable", "--candidate", f"{args.image}@{args.digest}",
                         "--evidence", str(args.logs / "update")],
                        env={**os.environ, "TMPDIR": str(runner_temp())})
    if result == EXIT_SKIPPED:
        summary(f"- `{args.image}:{args.tag}` is the same image as `:stable`; no update to test")
        return
    if result != 0:
        raise StepFailed(f"updating from {args.image}:stable to {args.tag} or rolling back failed; "
                         "see update/ in the test logs")
    summary(f"- `{args.image}:stable` updates to `{args.tag}` and rolls back")


def build_iso(args: argparse.Namespace) -> None:
    origin = f"{args.image}:{args.tag}"
    name = args.name or iso_name(args.image, args.tag)
    built = ROOT / ".build-iso"
    # The installed system records this digest and follows :pr-N (or :testing).
    run([sys.executable, str(ROOT / "scripts/live_iso.py"), f"docker://{args.image}@{args.digest}", origin])
    args.logs.mkdir(parents=True, exist_ok=True)
    shutil.copy(built / "dakota-live.json", args.logs / f"{name}.json")
    problem = metadata_problem(json.loads((built / "dakota-live.json").read_text()), args.digest, origin)
    if problem:
        raise StepFailed(f"{name} does not describe the pushed image: {problem}")
    args.out.mkdir(parents=True, exist_ok=True)
    iso = args.out / name
    shutil.move(built / "dakota-live.iso", iso)
    shutil.rmtree(built)
    smoke_boot(iso, "usb", args.logs / f"{name}-usb.log")
    install_test(iso, args.logs / f"{name}-install.log")
    install_test(iso, args.logs / f"{name}-install-two-disk.log", second_disk=True)
    output("iso", str(iso))


def upload_iso(args: argparse.Namespace) -> None:
    environment = rclone_environment(dict(os.environ))
    if environment is None:
        raise StepFailed("R2 credentials are not configured; the ISO was built but not uploaded")
    iso: Path = args.iso
    checksum = iso.with_name(iso.name + "-CHECKSUM")
    line = checksum_line(iso)
    checksum.write_text(line)
    uploads: list[Path] = [checksum]
    if args.rotate:
        bundle = checksum.with_name(checksum.name + ".sigstore.json")
        sig, pem = checksum.with_name(checksum.name + ".sig"), checksum.with_name(checksum.name + ".pem")
        run(["cosign", "sign-blob", "--yes", "--bundle", str(bundle), str(checksum)])
        run(["cosign", "sign-blob", "--yes", "--new-bundle-format=false", "--use-signing-config=false",
             "--output-signature", str(sig), "--output-certificate", str(pem), str(checksum)])
        uploads.extend((bundle, sig, pem))
        present = {n for n in run(["rclone", "lsf", R2_BUCKET, "--files-only"], env=environment,
                                  capture_output=True, text=True).stdout.splitlines() if n}
        moves, deletes = rotation_moves(present, iso.name)
        for src, dst in moves:
            run(["rclone", "moveto", "--log-level", "INFO", "--s3-no-check-bucket",
                 f"{R2_BUCKET}/{src}", f"{R2_BUCKET}/{dst}"], env=environment)
        for stale in deletes:
            run(["rclone", "deletefile", "--log-level", "INFO", "--s3-no-check-bucket",
                 f"{R2_BUCKET}/{stale}"], env=environment)
    uploads.append(iso)
    if args.torrent:
        torrent = iso.with_name(iso.name + ".torrent")
        torrent_checksum = iso.with_name(iso.name + ".torrent-CHECKSUM")
        torrent.unlink(missing_ok=True)
        build_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        run(torrent_command(iso.name, build_date), cwd=iso.parent)
        torrent_checksum.write_text(checksum_line(torrent))
        # Upload the torrent after the ISO so its web seed is already live.
        uploads.extend((torrent_checksum, torrent))
    # The checksum (and signature, when rotating) go first, so a visible ISO always has them.
    for path in uploads:
        run(["rclone", "copyto", "--log-level", "INFO", "--s3-no-check-bucket", str(path), f"{R2_BUCKET}/{path.name}"],
            env=environment)
    torrent_note = f", [torrent]({PUBLIC_URL}/{iso.name}.torrent)" if args.torrent else ""
    summary(f"- [{iso.name}]({PUBLIC_URL}/{iso.name}) ({human_size(iso.stat().st_size)}), sha256 `{line.split()[0]}`{torrent_note}")
    if args.note:
        # For the pull request comment, which another job writes.
        args.note.parent.mkdir(parents=True, exist_ok=True)
        args.note.write_text(json.dumps(iso_note(iso.name, iso.stat().st_size, line.split()[0])) + "\n")


def iso_section_command(args: argparse.Namespace) -> None:
    notes = [json.loads(path.read_text()) for path in sorted(args.notes.glob("*.json"))] if args.notes.is_dir() else []
    print(iso_section(notes), end="")


def delete_isos(args: argparse.Namespace) -> None:
    environment = rclone_environment(dict(os.environ))
    if environment is None:
        print("R2 credentials are not configured; nothing to delete")
        return
    install(missing({"rclone": TOOLS["rclone"]}))
    present = set(run(["rclone", "lsf", R2_BUCKET, "--files-only"], env=environment,
                      capture_output=True, text=True).stdout.split("\n"))
    # Exact names only: this bucket also holds the release ISOs.
    for name in iso_objects(args.images, args.tag):
        if name in present:
            run(["rclone", "deletefile", "--log-level", "INFO", "--s3-no-check-bucket", f"{R2_BUCKET}/{name}"],
                env=environment)


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True)

    def command(name: str, function, *options: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        sub.set_defaults(function=function)
        for option in options:
            if option in ("--logs", "--out", "--iso"):
                sub.add_argument(option, type=Path, required=True)
            elif option == "--images":
                sub.add_argument(option, nargs="+", required=True)
            else:
                sub.add_argument(option, required=True)
        return sub

    command("prepare", prepare)
    command("resolve", resolve, "--image", "--tag").add_argument("--head-sha", default="")
    command("boot-disk", boot_disk, "--image", "--tag", "--digest", "--logs")
    command("iso-changed", iso_changed_command)
    command("update-changed", update_changed_command)
    command("test-update", update_from_stable, "--image", "--tag", "--digest", "--logs")
    command("build-iso", build_iso, "--image", "--tag", "--digest", "--logs", "--out").add_argument("--name", default="")
    upload = command("upload-iso", upload_iso, "--iso")
    upload.add_argument("--rotate", action="store_true")
    upload.add_argument("--torrent", action="store_true")
    upload.add_argument("--note", type=Path, help="write what the pull request comment says about this ISO")
    commands.add_parser("iso-section").set_defaults(function=iso_section_command)
    commands.choices["iso-section"].add_argument("--notes", type=Path, required=True)
    command("delete-isos", delete_isos, "--tag", "--images")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        args.function(args)
    except StepFailed as failure:
        print(f"::error::{failure}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"::error::{error.cmd[0]} exited with {error.returncode} during {args.command}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
