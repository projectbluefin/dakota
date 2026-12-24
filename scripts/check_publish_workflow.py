#!/usr/bin/env python3
import fnmatch
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import textwrap


ROOT = Path(".")
PUBLISH = ROOT / ".github/workflows/publish.yml"
BUILD = ROOT / ".github/workflows/build.yml"
CI_CONFIG_ACTION = ROOT / ".github/actions/generate-bst-ci-config/action.yml"
VARIANTS = ROOT / ".github/image-variants.json"
ELEMENTS = ROOT / "elements"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github/scripts"))
# Prefer the workspace under test so the checker validates the tree it is
# pointed at, not the tree it happens to live in.
sys.path.insert(0, str((ROOT / ".github/scripts").resolve()))
import image_variants  # noqa: E402



def extract_composite_shell(action: str) -> str | None:
    run_indent = None
    shell_lines = []
    for line in action.splitlines(keepends=True):
        if run_indent is None:
            match = re.match(r"^(?P<indent> *)run: \|\s*$", line)
            if match:
                run_indent = len(match.group("indent"))
            continue

        if line.strip() and len(line) - len(line.lstrip()) <= run_indent:
            break
        shell_lines.append(line)

    if run_indent is None:
        return None
    return textwrap.dedent("".join(shell_lines))


def run_generator(shell: str, *, remote: bool, push: bool, credentials: bool,
                  casd_socket: bool = False):
    with tempfile.TemporaryDirectory() as tempdir:
        workspace = Path(tempdir)
        github_env = workspace / "github-env"
        github_env.touch()
        env = os.environ.copy()
        env.update(
            {
                "GITHUB_WORKSPACE": str(workspace),
                "GITHUB_ENV": str(github_env),
                "ENABLE_REMOTE_EXECUTION": str(remote).lower(),
                "ENABLE_PUSH": str(push).lower(),
                "CASD_CLIENT_CERT": "test certificate" if credentials else "",
                "CASD_CLIENT_KEY": "test private key" if credentials else "",
                "CASD_SOCKET": str(workspace / "run/casd/casd.sock"),
            }
        )
        listener = None
        if casd_socket:
            (workspace / "run/casd").mkdir(parents=True)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(env["CASD_SOCKET"])
        try:
            result = subprocess.run(
                ["bash", "-c", shell],
                cwd=workspace,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
        finally:
            if listener is not None:
                listener.close()
        config_path = workspace / "buildstream-ci.conf"
        config = config_path.read_text() if config_path.exists() else ""
        result.github_env = github_env.read_text()
        result.socket = env["CASD_SOCKET"]
        return result, config


def check_generated_configs(shell: str, errors: list[str]) -> None:
    syntax = subprocess.run(
        ["bash", "-n"], input=shell, text=True, capture_output=True, check=False
    )
    if syntax.returncode:
        errors.append(f"generate-bst-ci-config shell is invalid: {syntax.stderr.strip()}")
        return

    remote_result, remote_config = run_generator(
        shell, remote=True, push=True, credentials=True
    )
    if remote_result.returncode:
        errors.append(
            "remote BuildStream config generation failed: "
            + (remote_result.stderr.strip() or remote_result.stdout.strip())
        )
    else:
        required = {
            "remote-execution:": "remote-execution block",
            "  execution-service:": "execution service",
            "  action-cache-service:": "action-cache service",
            "  max-jobs: 16": "build.max-jobs: 16",
            "  builders: 2": "two builders for the one running build job",
            "cache:\n  cache-buildtrees: never\n  storage-service:": "top-level cache storage service",
        }
        for token, description in required.items():
            if token not in remote_config:
                errors.append(f"remote config is missing {description}")
        if len(re.findall(r"^  storage-service:", remote_config, re.M)) != 1:
            errors.append("remote config must contain only the top-level cache storage service")
        _, _, execution_config = remote_config.partition("\nremote-execution:\n")
        if re.search(r"^  storage-service:", execution_config, re.M):
            errors.append("remote execution must inherit cache.storage-service, as in GBM")
        if remote_config.count("push: true") < 3:
            errors.append("remote config must publish artifacts, sources, and action-cache results")

    fetch_result, fetch_config = run_generator(
        shell, remote=False, push=False, credentials=True
    )
    if fetch_result.returncode:
        errors.append(
            "fetch-only BuildStream config generation failed: "
            + (fetch_result.stderr.strip() or fetch_result.stdout.strip())
        )
    else:
        if "remote-execution:" in fetch_config:
            errors.append("fetch-only config must not contain remote-execution")
        if re.search(r"^  storage-service:", fetch_config, re.M):
            errors.append("fetch-only config must not use top-level remote storage")
        if "  max-jobs: 1" not in fetch_config:
            errors.append("fetch-only/local config must retain build.max-jobs: 1")
        if "push: true" in fetch_config:
            errors.append("fetch-only config must keep every cache read-only")

    missing_result, _ = run_generator(
        shell, remote=True, push=True, credentials=False
    )
    if missing_result.returncode == 0:
        errors.append("remote config generation must fail when mTLS credentials are missing")

    check_socket_configs(shell, errors)


def check_socket_configs(shell: str, errors: list[str]) -> None:
    """casd's socket grants unauthenticated write access to the production CAS.

    Build-pool jobs (remote execution and pushes on) use it when it exists;
    any job with pushes off, which includes every signing job, must ignore it.
    """
    result, config = run_generator(
        shell, remote=True, push=True, credentials=False, casd_socket=True
    )
    if result.returncode:
        errors.append(
            "socket BuildStream config generation failed: "
            + (result.stderr.strip() or result.stdout.strip())
        )
    else:
        url = f"url: unix:{result.socket}"
        if config.count(url) != 5:
            errors.append("socket config must route artifacts, sources, storage and RE through the socket")
        if "cache.projectbluefin.io" in config or "client-key:" in config:
            errors.append("socket config must not mix in the mTLS endpoint or client identity")
        pings = [int(value) for value in re.findall(r"keepalive-time: (\d+)", config)]
        if not pings or min(pings) < 300:
            errors.append("socket config must ping casd at most every 300 seconds (gRPC's server minimum)")
        socket_dir = str(Path(result.socket).parent)
        if f"-v {socket_dir}:{socket_dir}:rw" not in result.github_env:
            errors.append("socket config must mount the socket into the bst container")
    for remote, push in ((False, False), (True, False), (False, True)):
        result, config = run_generator(
            shell, remote=remote, push=push, credentials=True, casd_socket=True
        )
        if result.returncode or "unix:" in config or "BST_PODMAN_EXTRA_ARGS" in result.github_env:
            errors.append(
                f"config with remote-execution={remote} push={push} must ignore the casd socket"
            )


def check_build_workflow(build: str, errors: list[str]) -> None:
    required = {
        "max-parallel: 1": "serialized standard and gaming build jobs",
        "required: oci/bluefin.bst bluefin/fedora-shim.bst":
            "a required default image and Fedora shim in the standard build job",
        'enable-remote-execution: "true"': "fail-closed remote execution",
        'enable-push: "true"': "automatic artifact publication",
        'grep -Fq "Remote Execution Configuration"': "runtime RE evidence check",
    }
    for token, description in required.items():
        if token not in build:
            errors.append(f"build workflow is missing {description}")

    forbidden = {
        "Pull prebuilt artifacts from remote CAS": "explicit CAS pre-pull",
        "Push OCI artifact to remote CAS": "standalone artifact push",
        "buildstream-push.conf": "legacy push-only config",
    }
    for token, description in forbidden.items():
        if token in build:
            errors.append(f"build workflow still contains {description}")

    check_signing_scope(build, errors)
    check_secure_boot_gate(job_body(build, "pr-image") or "", "pr-image", errors)
    check_push_paths(build, errors)


def push_paths(build: str) -> list[str] | None:
    """Return the on.push.paths globs, or None when the section is absent."""
    push = re.search(
        r"^  push:\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:|\Z)", build, re.M | re.S
    )
    if not push:
        return None
    paths = re.search(
        r"^    paths:\n(?P<body>(?:^      - .*\n)+)", push.group("body"), re.M
    )
    if not paths:
        return None
    return re.findall(r'^      - "([^"]+)"', paths.group("body"), re.M)


def staged_local_paths(elements: Path) -> set[str]:
    """Collect every tracked path staged by a `kind: local` source in BST elements.

    `.build-*` holds ignored outputs generated by a recipe, which no push contains.
    """
    if not elements.is_dir():
        return set()
    paths = set()
    for element in elements.rglob("*.bst"):
        for match in re.finditer(
            r"^[ \t]*(?:-[ \t]*)?kind: local[ \t]*\n[ \t]*path: (\S+)",
            element.read_text(),
            re.M,
        ):
            if not match.group(1).startswith(".build-"):
                paths.add(match.group(1))
    return paths


def check_push_paths(build: str, errors: list[str]) -> None:
    """Every BST-staged local source must trigger a build when pushed to testing."""
    patterns = push_paths(build)
    if patterns is None:
        errors.append("build workflow is missing on.push.paths")
        return
    uncovered = sorted(
        path for path in staged_local_paths(ELEMENTS)
        if not any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)
    )
    if uncovered:
        errors.append(
            "build push paths omit BST-staged local sources: " + ", ".join(uncovered)
        )


def job_body(workflow: str, job: str) -> str | None:
    match = re.search(
        rf"^  {re.escape(job)}:\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)",
        workflow,
        re.M | re.S,
    )
    return match.group("body") if match else None


def check_signing_scope(build: str, errors: list[str]) -> None:
    """Secure Boot signing may only run in pr-image's local, push-free pass.

    The key is a BuildStream local source: a job with remote execution or
    pushes enabled would upload it to the shared CAS.
    """
    tokens = ("DAKOTA_SECURE_BOOT_KEY", "BUILD_SECURE_BOOT_SIGNING")
    pr_image = job_body(build, "pr-image")
    if pr_image is None:
        errors.append("build workflow is missing the pr-image job")
        return
    outside = build.replace(pr_image, "")
    for token in tokens:
        if token in outside:
            errors.append(f"build workflow uses {token} outside the pr-image job")
    if any(token in pr_image for token in tokens):
        if "enable-remote-execution: 'false'" not in pr_image:
            errors.append("pr-image signs images, so it must disable remote execution")
        if "enable-push: 'false'" not in pr_image:
            errors.append("pr-image signs images, so it must disable CAS pushes")
        if "rm -f files/boot-keys/private/secure-boot.key" not in pr_image:
            errors.append("pr-image must remove the signing key when it finishes")
    check_runner_pools(build, ("pr-image",), "build", errors)


SIGN_RUNNER = "runs-on: ${{ vars.DAKOTA_SIGN_RUNNER || 'ubuntu-26.04' }}"
BUILD_POOL_TOKENS = ("DAKOTA_BUILD_RUNNER", "dakota-cas", "casd.sock")


def check_runner_pools(workflow: str, signing_jobs: tuple[str, ...], name: str,
                       errors: list[str]) -> None:
    """The signing key may only reach the signing pool or a GitHub-hosted runner.

    Build-pool runners share casd's socket, so a signing job there would store
    the key in the production CAS. Only signing jobs may use the signing pool.
    """
    remaining = workflow
    for job in signing_jobs:
        body = job_body(workflow, job)
        if body is None:
            errors.append(f"{name} workflow is missing the {job} job")
            continue
        remaining = remaining.replace(body, "")
        if SIGN_RUNNER not in body:
            errors.append(f"{job} must run on the signing pool or a GitHub-hosted runner")
        for token in BUILD_POOL_TOKENS:
            if token in body:
                errors.append(f"{job} signs images, so it must not reference {token}")
        if "if: always()\n        run: rm -f files/boot-keys/private/secure-boot.key" not in body:
            errors.append(f"{job} must remove the signing key in an if: always() step")
    if "DAKOTA_SIGN_RUNNER" in remaining:
        errors.append(f"{name} workflow uses DAKOTA_SIGN_RUNNER outside a signing job")


def check_image_variants(publish: str, errors: list[str]) -> None:
    """The published variant set must agree with its declaration (#1434)."""
    try:
        declaration = image_variants.load(VARIANTS)
    except image_variants.DeclarationError as exc:
        errors.append(str(exc))
        return

    declaration_errors = image_variants.validate(declaration)
    if declaration_errors:
        errors.extend(declaration_errors)
        return

    errors.extend(
        image_variants.check_workflow_drift(
            declaration, publish, image_variants.CONSUMERS
        )
    )

    # Preserve the intent of the removed literal assertion: the default SBOM
    # variant stays continue-on-error. Checked against the declaration, which
    # the drift gate above has already tied to the workflow.
    sbom = {
        entry["variant"]: entry
        for entry in image_variants.matrix_for(declaration, "sbom")
    }
    default = sbom.get("default")
    if default is None:
        errors.append("publish-sbom must retain the default variant")
        return
    if default.get("continue") is not True:
        errors.append("publish-sbom default variant must stay continue-on-error")
    if default.get("element") != "oci/bluefin.bst":
        errors.append("publish-sbom default variant must build oci/bluefin.bst")
    if default.get("sbom_filename") != "dakota.spdx.json":
        errors.append("publish-sbom default variant must emit dakota.spdx.json")


def check_publish_workflow(publish: str, errors: list[str]) -> None:
    sbom_match = re.search(r"publish-sbom:\n(?P<body>.*?)(?:\n\S|\Z)", publish, re.S)
    if not sbom_match:
        errors.append("could not find publish-sbom job in .github/workflows/publish.yml")
    else:
        sbom_body = sbom_match.group("body")
        if "continue-on-error: ${{ matrix.continue }}" not in sbom_body:
            errors.append("publish-sbom job must wire continue-on-error to the matrix")

    if publish.count("enable-remote-execution: 'false'") < 2:
        errors.append("publish export and SBOM jobs must remain local/fetch-only")
    if publish.count("enable-push: 'false'") < 2:
        errors.append("publish export and SBOM jobs must keep remote caches read-only")
    check_runner_pools(publish, ("publish-image",), "publish", errors)

    # The grouped matrix only protects the default image if each image's
    # signing step actually reads its continue flags.
    image = job_body(publish, "publish-image") or ""
    for token in ("continue-on-error: ${{ matrix.base_continue }}",
                  "continue-on-error: ${{ matrix.nvidia_continue }}",
                  "BASE_CONTINUE: ${{ matrix.base_continue }}",
                  "NVIDIA_CONTINUE: ${{ matrix.nvidia_continue }}"):
        if token not in image:
            errors.append(f"publish-image must wire {token}")
    check_secure_boot_gate(image, "publish-image", errors)


def check_secure_boot_gate(image: str, job: str, errors: list[str]) -> None:
    """Secure Boot signing is never optional, for any image."""
    if re.search(r"^    continue-on-error:", image, re.M):
        errors.append(f"{job} must not be continue-on-error: it signs the Secure Boot chain")
    gate = re.search(
        r"^      - name: Sign the Secure Boot chain\n(?P<body>(?:^(?!      - ).*\n)*)",
        image, re.M)
    if not gate:
        errors.append(f"{job} must sign the Secure Boot chain in its own step")
        return
    body = gate.group("body")
    for element in ("bluefin/secure-boot.bst", "bluefin/signed-modules.bst",
                    "bluefin-nvidia/nvidia-signed-modules.bst"):
        if element not in body:
            errors.append(f"{job} Secure Boot signing step must build {element}")
    for token in ("continue-on-error", "if:", "||"):
        if token in body:
            errors.append(f"{job} Secure Boot signing step must not be optional ({token})")


def main() -> int:
    errors: list[str] = []
    publish = PUBLISH.read_text()
    build = BUILD.read_text()
    action = CI_CONFIG_ACTION.read_text()

    shell = extract_composite_shell(action)
    if shell is None:
        errors.append("could not find composite action shell in generate-bst-ci-config")
    else:
        check_generated_configs(shell, errors)

    check_build_workflow(build, errors)
    check_publish_workflow(publish, errors)
    check_image_variants(publish, errors)

    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    print("build, publish, and BuildStream CI configuration checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
