# List available commands
[group('info')]
default:
    @just --list

# ── Configuration ─────────────────────────────────────────────────────
export image_name := env("BUILD_IMAGE_NAME", "dakota")
export image_tag := env("BUILD_IMAGE_TAG", "latest")

# Gaming variant: adds the gaming/ stack and selects the OGC kernel.
# Non-gaming variants use the freedesktop-sdk stable kernel. Applies to
# every bst invocation here; exported podman refs get a -gaming suffix
# so builds don't collide.
export gaming := env("BUILD_GAMING", "false")
# Secure Boot signing: CI (publish, PR images), with the key in files/boot-keys/private/.
export secure_boot_signing := env("BUILD_SECURE_BOOT_SIGNING", "false")
export base_dir := env("BUILD_BASE_DIR", ".")
export filesystem := env("BUILD_FILESYSTEM", "btrfs")

# BuildStream container image used by local runs and CI.
# Leave it unset to use the upstream image default instead of a repo-local digest pin.
export bst2_image := env("BST2_IMAGE", "registry.gitlab.com/freedesktop-sdk/infrastructure/freedesktop-sdk-docker-images/bst2")

# VM settings
export vm_ram := env("VM_RAM", "8192")
export vm_cpus := env("VM_CPUS", "4")

# OCI metadata (dynamic labels)
export OCI_IMAGE_CREATED := env("OCI_IMAGE_CREATED", "")
export OCI_IMAGE_REVISION := env("OCI_IMAGE_REVISION", "")
# Empty means the export date, the same value written to os-release.
export OCI_IMAGE_VERSION := env("OCI_IMAGE_VERSION", "")

# Keyless signing identity. Must match COSIGN_IDENTITY_REGEXP in
# rollback-stable.yml and build-iso.yml.
cosign_identity := '^https://github\.com/projectbluefin/dakota/\.github/workflows/publish\.yml@refs/heads/(testing|gh-readonly-queue/testing/.+)$'

# ── BuildStream wrapper ──────────────────────────────────────────────
# Runs any bst command inside the bst2 container via podman.
# CPU baseline comes from project.conf: x86_64-v3 on x86_64, unchanged on ARM.
# For a baseline x86_64 build, set BST_FLAGS="-o x86_64_v3 false".
# Set BST_FLAGS to append flags (e.g. --config ...).
# Set BST_FLAGS_OVERRIDE to replace all default/appended flags.
# BST_RUNNER may name an executable alternate runner (also used by isolated tests).
# It receives the recipe arguments unchanged and handles its own flags/environment.
# Usage: just bst build oci/bluefin.bst
#        just bst show oci/bluefin.bst
#        BST_FLAGS="--config /src/buildstream-ci.conf" just bst build oci/bluefin.bst
[group('dev')]
bst *ARGS:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "${BST_RUNNER:-}" ]; then
        exec "$BST_RUNNER" {{ARGS}}
    fi
    mkdir -p "${HOME}/.cache/buildstream"
    if [ -n "${BST_FLAGS_OVERRIDE:-}" ]; then
        EFFECTIVE_BST_FLAGS="${BST_FLAGS_OVERRIDE}"
    else
        EFFECTIVE_BST_FLAGS="${BST_FLAGS:-}"
        if [[ ! " ${EFFECTIVE_BST_FLAGS} " =~ [[:space:]]--no-interactive([[:space:]]|$) ]]; then
            EFFECTIVE_BST_FLAGS="${EFFECTIVE_BST_FLAGS} --no-interactive"
        fi
        if [[ ! " ${EFFECTIVE_BST_FLAGS} " =~ [[:space:]]-o[[:space:]]+gaming[[:space:]]+(true|false)([[:space:]]|$) ]]; then
            EFFECTIVE_BST_FLAGS="${EFFECTIVE_BST_FLAGS} -o gaming {{gaming}}"
        fi
        if [[ ! " ${EFFECTIVE_BST_FLAGS} " =~ [[:space:]]-o[[:space:]]+secure_boot_signing[[:space:]]+(true|false)([[:space:]]|$) ]]; then
            EFFECTIVE_BST_FLAGS="${EFFECTIVE_BST_FLAGS} -o secure_boot_signing {{secure_boot_signing}}"
        fi
    fi

    # BST_FLAGS allows appending --no-interactive, --config, etc.
    # BST_PODMAN_EXTRA_ARGS allows extra podman flags (e.g. CI mounts a
    # hotfixed BST module over the image copy). Word-splitting is
    # intentional here (flags are space-separated).
    # shellcheck disable=SC2086
    podman run --rm \
        --privileged \
        --device /dev/fuse \
        --network=host \
        ${BST_PODMAN_EXTRA_ARGS:-} \
        -v "{{justfile_directory()}}:/src:rw" \
        -v "${HOME}/.cache/buildstream:/root/.cache/buildstream:rw" \
        -w /src \
        "{{bst2_image}}" \
        bash -c 'bst --colors "$@"' -- ${EFFECTIVE_BST_FLAGS} {{ARGS}}

# Generate the Dakota Secure Boot key pair. The certificate is public and
# committed; the kernel trusts it for modules, and users enroll it as a MOK.
# The private key stays in the gitignored files/boot-keys/private/ and goes
# into the publish CI secret. `just secure-boot-keygen test` makes a
# throwaway pair for local signing builds; never commit a test certificate.
[group('dev')]
secure-boot-keygen kind="release":
    #!/usr/bin/env bash
    set -euo pipefail
    key=files/boot-keys/private/secure-boot.key
    cert=files/boot-keys/modules/linux-module-cert.crt
    if [ -e "$key" ] || [ -e "$cert" ]; then
        echo "Refusing to overwrite $key or $cert; move them aside first." >&2
        exit 1
    fi
    case "{{kind}}" in
        release) cn="Dakota Secure Boot Signing Key" ;;
        test) cn="TEST Dakota Secure Boot Signing Key - do not ship" ;;
        *) echo "kind must be release or test" >&2; exit 1 ;;
    esac
    conf="$(mktemp)"
    trap 'rm -f "$conf"' EXIT
    cat > "$conf" <<EOF
    [req]
    distinguished_name = dn
    prompt = no
    x509_extensions = ext
    [dn]
    O = Project Bluefin
    OU = Dakota
    CN = $cn
    [ext]
    basicConstraints = critical,CA:FALSE
    keyUsage = digitalSignature
    extendedKeyUsage = codeSigning
    subjectKeyIdentifier = hash
    authorityKeyIdentifier = keyid
    EOF
    (umask 077 && openssl req -x509 -new -quiet -config "$conf" -newkey rsa:4096 \
        -sha256 -nodes -days 36500 -keyout "$key" -out "$cert")
    chmod 644 "$cert"
    openssl x509 -in "$cert" -noout -subject -enddate -fingerprint -sha256
    echo "Private key: $key (never commit; store it as the DAKOTA_SECURE_BOOT_KEY secret)"

# Update CI-managed source pins locally; never commit, push, or open a PR.
[group('dev')]
[positional-arguments]
update-sources *FLAGS:
    python3 scripts/update_sources.py "$@"

# Build both downstream patches and the optional catalog manager from Dakota.
[group('build')]
sysext-components:
    just bst -o deployment_images true -o sysext_catalog true build \
        gnomeos-deps/bootc.bst sysext/chairlift.bst sysext/manager.bst

# Export unsigned NVIDIA inputs for both kernels. Never signs or publishes.
[group('build')]
sysext-graphics:
    python3 -B files/sysext-catalog/export_graphics.py

# Export reviewed catalog trees without access to signing credentials.
[group('build')]
sysext-catalog-export:
    python3 -B files/sysext-catalog/build.py --export

# Check out the two already-built, Secure Boot signed NVIDIA inputs, without signing.
[group('build')]
sysext-graphics-export-signed:
    python3 -B files/sysext-catalog/export_graphics.py --signed

# Verify the public experimental trust set without accessing any private key.
[group('test')]
sysext-trust-check:
    python3 -B files/sysext-catalog/sign_experimental.py trust

# Protected signing host only. No BuildStream, publication or vault operations.
[group('build')]
sysext-sign kind endpoint:
    python3 -B files/sysext-catalog/sign_experimental.py {{quote(kind)}} {{quote(endpoint)}}

# Reject uncovered runtime losses without touching a deployment.
[group('test')]
sysext-migration-audit:
    python3 -B files/sysext-catalog/check.py --migrations

# Sign exported graphics with fresh disposable VM-only identities outside BuildStream.
[group('build')]
sysext-graphics-sign:
    python3 -B files/sysext-catalog/sign_graphics.py

# Build an offline, graphics-capable catalog VM without touching .build-iso.
[group('build')]
sysext-graphics-iso kernel="standard":
    python3 -B scripts/sysext_graphics_iso.py {{quote(kernel)}}

# Test automatic selection and all catalog applications with and without graphics.
[group('test')]
sysext-graphics-guest kernel="standard":
    #!/usr/bin/env bash
    set -euo pipefail
    kernel={{quote(kernel)}}
    [[ $kernel == standard || $kernel == ogc ]]
    for profile in plain selected; do
        python3 -B scripts/sysext_catalog_test.py ".build-sysext-boot/$kernel/dakota-live.iso" --graphics "$profile"
    done

# Native bridge for one edition with patched bootc and the migration helper.
# Not an update channel.
[group('build')]
sysext-bootstrap edition="dakota-nvidia-gaming":
    #!/usr/bin/env bash
    set -euo pipefail
    case {{quote(edition)}} in
        dakota) gaming=false element=oci/bluefin.bst ;;
        dakota-gaming) gaming=true element=oci/bluefin.bst ;;
        dakota-nvidia) gaming=false element=oci/bluefin-nvidia.bst ;;
        dakota-nvidia-gaming) gaming=true element=oci/bluefin-nvidia.bst ;;
        *) echo 'Expected dakota, dakota-gaming, dakota-nvidia or dakota-nvidia-gaming' >&2; exit 2 ;;
    esac
    just bst -o gaming "$gaming" -o deployment_images true -o sysext_bootstrap true build "$element"

# Make signed, disposable DDIs and a local-only host catalog. Never publishes.
[group('build')]
sysext-test endpoint:
    python3 -B files/sysext-catalog/build.py {{quote(endpoint)}}
    just sysext-test-check

# Recheck existing test media and both OS graphs without regenerating keys.
[group('test')]
sysext-test-check:
    just bst -o sysext_test standard build sysext/catalog.bst sysext/manager.bst \
        sysext/chairlift.bst gnomeos-deps/bootc.bst bluefin/common.bst oci/os-release.bst
    if [ "$(uname -m)" = x86_64 ]; then just bst -o sysext_test ogc build sysext/catalog.bst oci/os-release.bst; fi
    python3 -B files/sysext-catalog/check.py

# Boot the clean catalog composition in a NIC-less guest. Does not install it.
[group('test')]
sysext-test-guest kernel="standard" mode="check":
    #!/usr/bin/env bash
    set -euo pipefail
    kernel={{quote(kernel)}}
    case {{quote(mode)}} in
        check) args=() ;;
        desktop) args=(--desktop) ;;
        *) echo 'Expected check or desktop' >&2; exit 2 ;;
    esac
    [[ $kernel == standard || $kernel == ogc ]]
    [[ $(uname -m) == x86_64 && $(<.build-sysext/endpoint) == https://127.0.0.1:5188/ ]]
    python3 -B files/sysext-catalog/check.py
    out=$(mktemp -d .build-sysext-XXXXXXXX)
    trap 'rm -rf -- "$out"' EXIT
    flags=(-o sysext_test "$kernel")
    just bst "${flags[@]}" build iso/live.bst
    just bst "${flags[@]}" artifact checkout iso/live.bst --deps none --directory "/src/$out/live"
    python3 -B scripts/sysext_catalog_test.py "$out/live/dakota-live.iso" "${args[@]}"

# Produce the optional test-image metadata from reviewed, already signed DDI pins.
[group('dev')]
sysext-catalog pins endpoint output:
    python3 -B files/sysext-catalog/compose.py {{quote(pins)}} {{quote(endpoint)}} {{quote(output)}}

# Complete offline validation gate for developers and CI.
[group('dev')]
validate: validate-repository validate-tests validate-graphs

[group('dev')]
validate-repository:
    python3 scripts/check_publish_workflow.py

[group('dev')]
validate-tests:
    python3 -m unittest scripts.test_check_publish_workflow scripts.test_sysext_ci
    python3 -m unittest scripts.test_ownership_metadata scripts.test_ownership_oci scripts.test_ownership_overlay scripts.test_oci_append_layer scripts.test_compare_oci_layers scripts.test_ownership_recipes scripts.test_sync_next
    python3 -m unittest scripts.test_image_variants scripts.test_track_bundle scripts.test_update_sources
    python3 -m unittest scripts.test_desktop_defaults scripts.test_bst_wrapper scripts.test_bootc_lifecycle scripts.test_sysext_catalog scripts.test_sysext_graphics scripts.test_sysext_signing
    python3 -m unittest scripts.test_live_iso scripts.test_live_installer scripts.test_pr_test
    python3 -m unittest scripts.test_os_release
    python3 -m unittest scripts.test_release
    python3 -m unittest scripts.test_gaming_session
    python3 -m unittest scripts.test_migrate_var_home_passwd
    python3 -m unittest scripts.test_just_overrides
    python3 -m unittest scripts.test_incus_packaging
    python3 -m unittest scripts.test_var_tmpfiles
    python3 -m unittest scripts.test_validate_coverage

[group('dev')]
validate-graphs:
    just bst show --deps all oci/bluefin.bst
    just bst show --deps all oci/bluefin-nvidia.bst
    if [ "$(uname -m)" = x86_64 ]; then just bst -o sysext_test standard show --deps all sysext/graphics.bst; fi
    if [ "$(uname -m)" = x86_64 ]; then just bst -o sysext_test standard -o sysext_experimental true show --deps all sysext/trust.bst; fi
    just bst -o deployment_images true -o sysext_catalog true show --deps all \
        oci/bluefin.bst iso/tools.bst sysext/syncthing.bst sysext/netbird.bst sysext/nebula.bst
    if [ "$(uname -m)" = x86_64 ]; then just bst -o deployment_images true -o sysext_bootstrap true show --deps all oci/bluefin.bst oci/bluefin-nvidia.bst; fi
    if [ "$(uname -m)" = x86_64 ]; then just bst show --deps all sysext/gaming.bst sysext/gaming-host.bst sysext/virtualization.bst sysext/amd-rocm.bst sysext/amd-rocm-host.bst sysext/intel-oneapi.bst sysext/intel-oneapi-host.bst sysext/nvidia-container.bst sysext/nvidia-container-host.bst sysext/cuda-development.bst sysext/cuda-development-host.bst sysext/nvidia-dgx.bst sysext/nvidia-dgx-host.bst sysext/machine-learning.bst sysext/tailscale.bst sysext/network-management.bst sysext/qemu-guest.bst sysext/virtualization-host.bst sysext/docker.bst sysext/docker-host.bst sysext/developer-tools.bst sysext/developer-tools-host.bst sysext/libnuma-host.bst; fi

# Stage patched sources with the experimental options enabled. May download both kernels.
[group('test')]
sysext-check-patches:
    python3 -B -m scripts.sysext_ci check-patches

# Usage: just release [--apply] [sha=<full-40-character-SHA>]
# sha= is a recovery override and bypasses the successful-publish-run lookup.
# Arguments are passed to Python as data, never interpolated into shell code.

# Dispatch a stable preflight (default); --apply enables promotion.
[group('release')]
[positional-arguments]
release *FLAGS:
    python3 scripts/release.py dispatch "$@"

# ── Build ─────────────────────────────────────────────────────────────
# Build the OCI image and load it into podman.
#
# Variant selects which top-level OCI element to build:
#   all     → both default and nvidia, sequentially  (refs below)
#   default → oci/bluefin.bst                        ({{image_name}}:{{image_tag}})
#   nvidia  → oci/bluefin-nvidia.bst                 ({{image_name}}-nvidia:{{image_tag}})
#
# Usage:
#   just build              # builds BOTH variants (default + nvidia)
#   just build default      # only default bluefin variant
#   just build nvidia       # only nvidia variant
#
# When variant=all we run the per-variant build recursively so each one
# also runs its own export, leaving two podman refs:
# dakota:latest and dakota-nvidia:latest.
[group('build')]
build variant="all":
    #!/usr/bin/env bash
    set -euo pipefail

    if [ "{{variant}}" = "all" ]; then
        just build default
        if [ "${BUILD_SKIP_NVIDIA:-}" != "1" ]; then
            just build nvidia
        else
            echo "==> Skipping nvidia variant (BUILD_SKIP_NVIDIA=1)"
        fi
        exit 0
    fi

    case "{{variant}}" in
        default) ELEMENT="oci/bluefin.bst" ;;
        nvidia)  ELEMENT="oci/bluefin-nvidia.bst" ;;
        *) echo "ERROR: unknown variant '{{variant}}' (expected: all | default | nvidia)" >&2; exit 1 ;;
    esac

    echo "==> Building $ELEMENT with BuildStream (inside bst2 container)..."
    just bst build "$ELEMENT"

    just export {{variant}}

# ── Export ─────────────────────────────────────────────────────────────
# Checkout the built OCI image from BuildStream and load it into podman.
# Assumes the matching `just bst build` has already completed.
# Used by: `just build` (after building) and CI (as a separate step).
#
# Uses SUDO_CMD to handle root vs non-root: podman's rootful
# containers-storage needs sudo for any user other than root.
[group('build')]
export variant="default":
    #!/usr/bin/env bash
    set -euo pipefail

    case "{{variant}}" in
        default) ELEMENT="oci/bluefin.bst";        FINAL_NAME="{{image_name}}" ;;
        ogc)     ELEMENT="oci/bluefin.bst";        FINAL_NAME="{{image_name}}-ogc" ;;
        nvidia)  ELEMENT="oci/bluefin-nvidia.bst"; FINAL_NAME="{{image_name}}-nvidia" ;;
        *) echo "ERROR: unknown variant '{{variant}}' (expected: default | ogc | nvidia)" >&2; exit 1 ;;
    esac
    if [ "{{gaming}}" = "true" ]; then
        FINAL_NAME="${FINAL_NAME}-gaming"
    fi
    FINAL_TAG="{{image_tag}}"

    # Use sudo unless already root.
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    echo "==> Exporting OCI image ($ELEMENT → ${FINAL_NAME}:${FINAL_TAG})..."
    rm -rf .build-out .build-ownership-source
    just bst artifact checkout "$ELEMENT" --directory /src/.build-out
    SIDECAR=.build-out/.dakota/ownership-final.json
    if [ ! -f "$SIDECAR" ] || [ -L "$SIDECAR" ]; then
        echo "ERROR: $ELEMENT did not produce a regular ownership sidecar" >&2
        exit 1
    fi
    mkdir -p .build-ownership-source
    cp --no-dereference "$SIDECAR" .build-ownership-source/ownership-final.json

    # Load the multi-layer OCI image and squash into a single layer.
    # BuildStream produces separate layers (platform + gnomeos + bluefin);
    # bootc and registry distribution work better with one squashed layer.
    # Using podman (not skopeo) ensures the squashed view is preserved on push.
    echo "==> Loading and squashing OCI image..."
    IMAGE_ID=$($SUDO_CMD podman pull -q oci:.build-out)
    IMAGE_ID=${IMAGE_ID#sha256:}
    if [[ ! "$IMAGE_ID" =~ ^[0-9a-f]{64}$ ]]; then
        echo "ERROR: Podman returned an invalid loaded image ID: $IMAGE_ID" >&2
        exit 1
    fi
    mv .build-ownership-source/ownership-final.json ".build-ownership-source/${IMAGE_ID}.json"
    rm -rf .build-out .build-ownership-source/ownership-final.json

    # One build date for both the version label and os-release, so
    # `bootc status` and /usr/lib/os-release always agree.
    DATE_TAG="$(date -u +%Y%m%d)"

    # Build label arguments for dynamic OCI metadata
    LABEL_ARGS=""
    if [ -n "${OCI_IMAGE_CREATED}" ]; then
        LABEL_ARGS="${LABEL_ARGS} --label org.opencontainers.image.created=${OCI_IMAGE_CREATED}"
    fi
    if [ -n "${OCI_IMAGE_REVISION}" ]; then
        LABEL_ARGS="${LABEL_ARGS} --label org.opencontainers.image.revision=${OCI_IMAGE_REVISION}"
    fi
    LABEL_ARGS="${LABEL_ARGS} --label org.opencontainers.image.version=${OCI_IMAGE_VERSION:-$DATE_TAG}"

    # Squash, inject build-date VERSION_ID, and apply dynamic labels.
    # BST has no string option type, so VERSION_ID is set to "0" in os-release.bst
    # and replaced here at export time — after the BST cache key is already fixed.
    # Reverts the buildah mount+commit approach from f8b80d4: buildah is not
    # available in quay.io/podman/stable (breaks local builds and Argo pipeline)
    # and the multi-layer output breaks composefs xattr injection in chunka.
    # Fixes: projectbluefin/dakota#841 (boot failure on :testing 2026-06-13)
    # Preserve the deterministic source mtimes. sed -i changes the parent
    # directory mtime, which otherwise invalidates every Chunkah layer that
    # carries /usr/lib metadata even when its component files are unchanged.
    # shellcheck disable=SC2016,SC2086
    printf 'FROM %s\nRUN OS_RELEASE_MTIME="$(stat -c %%y /usr/lib/os-release)" \\\n    && USR_LIB_MTIME="$(stat -c %%y /usr/lib)" \\\n    && sed -i "s/^VERSION_ID=.*/VERSION_ID=\\"%s\\"/" /usr/lib/os-release \\\n    && sed -i "s/^IMAGE_VERSION=.*/IMAGE_VERSION=\\"%s\\"/" /usr/lib/os-release \\\n    && touch -d "$OS_RELEASE_MTIME" /usr/lib/os-release \\\n    && touch -d "$USR_LIB_MTIME" /usr/lib\n' "$IMAGE_ID" "$DATE_TAG" "$DATE_TAG" \
        | $SUDO_CMD podman build --pull=never --security-opt label=type:unconfined_t --squash-all ${LABEL_ARGS} --iidfile .build-ownership-source/final-image-id -t "${FINAL_NAME}:${FINAL_TAG}" -f - .
    $SUDO_CMD podman rmi "$IMAGE_ID" || true

    # Validate the actual squashed root once and bind its generated TSV to the
    # immutable final image ID. Chunkify refuses any tag-only/stale manifest.
    FINAL_IMAGE_ID=$(cat .build-ownership-source/final-image-id)
    FINAL_IMAGE_ID=${FINAL_IMAGE_ID#sha256:}
    if [[ ! "$FINAL_IMAGE_ID" =~ ^[0-9a-f]{64}$ ]]; then
        echo "ERROR: Podman returned an invalid final image ID: $FINAL_IMAGE_ID" >&2
        exit 1
    fi
    OWNERSHIP_DIR=".build-ownership/${FINAL_IMAGE_ID}"
    rm -rf "$OWNERSHIP_DIR"
    mkdir -p "$OWNERSHIP_DIR"
    cp ".build-ownership-source/${IMAGE_ID}.json" "$OWNERSHIP_DIR/ownership-source.json"
    MOUNT=$($SUDO_CMD podman image mount "$FINAL_IMAGE_ID")
    cleanup_ownership() { $SUDO_CMD podman image umount "$FINAL_IMAGE_ID" >/dev/null 2>&1 || true; }
    trap cleanup_ownership EXIT
    OWNERSHIP_VARIANT="{{variant}}"
    if [ "{{gaming}}" = "true" ]; then
        case "{{variant}}" in
            default) OWNERSHIP_VARIANT="gaming" ;;
            nvidia) OWNERSHIP_VARIANT="nvidia-gaming" ;;
        esac
    fi
    OWNERSHIP_ARCH=$($SUDO_CMD podman image inspect --format '{{"{{"}}.Architecture{{"}}"}}' "$FINAL_IMAGE_ID")
    # The mounted root belongs to the same privileged store as Podman. Hashing
    # root-only files must use that privilege too, not the invoking user's UID.
    $SUDO_CMD python3 scripts/ownership_metadata.py rebind-exported \
        --root "$MOUNT" --sidecar "$OWNERSHIP_DIR/ownership-source.json" \
        --image-id "$FINAL_IMAGE_ID" --arch "$OWNERSHIP_ARCH" \
        --variant "$OWNERSHIP_VARIANT" \
        --output "$OWNERSHIP_DIR/ownership-final.json" \
        --manifest "$OWNERSHIP_DIR/fakecap-manifest.tsv"
    if [ -n "$SUDO_CMD" ]; then
        $SUDO_CMD chown --reference="$OWNERSHIP_DIR" \
            "$OWNERSHIP_DIR/ownership-final.json" "$OWNERSHIP_DIR/fakecap-manifest.tsv"
    fi
    printf '%s\n' "$FINAL_IMAGE_ID" > "$OWNERSHIP_DIR/image-id"
    cleanup_ownership
    trap - EXIT
    rm -rf .build-ownership-source

    echo "==> Export complete. Image loaded as ${FINAL_NAME}:${FINAL_TAG}"
    $SUDO_CMD podman images | grep -E "{{image_name}}|REPOSITORY" || true

# Push exported image to a local zot registry for lab testing.
[group('dev')]
push-local registry="localhost:5000":
    #!/usr/bin/env bash
    set -euo pipefail

    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    SOURCE_REF="{{image_name}}:{{image_tag}}"
    TARGET_REF="{{registry}}/{{image_name}}:{{image_tag}}"

    if ! $SUDO_CMD podman image exists "$SOURCE_REF"; then
        echo "ERROR: Image '$SOURCE_REF' not found in podman." >&2
        echo "Run 'just export' first." >&2
        exit 1
    fi

    trap '$SUDO_CMD podman rmi "$TARGET_REF" >/dev/null 2>&1 || true' EXIT

    echo "==> Tagging $SOURCE_REF as $TARGET_REF"
    $SUDO_CMD podman tag "$SOURCE_REF" "$TARGET_REF"
    echo "==> Pushing $TARGET_REF"
    $SUDO_CMD podman push "$TARGET_REF"

# Two sources for the image inside the ISO:
#
#   just iso
#       oci/bluefin.bst, through iso/live.bst. For pull requests and local
#       work. That artifact is not a published image (export stamps the
#       version and re-chunks it), so a system installed from this ISO
#       updates onto the published image the first time.
#
#   just iso IMAGE ORIGIN
#       An exported or published image, the one release ISOs carry. IMAGE is
#       anything skopeo can read (docker://ghcr.io/...@sha256:...,
#       containers-storage:..., oci:DIR). ORIGIN is the reference the
#       installed system updates from, for example
#       ghcr.io/projectbluefin/dakota:stable. The installed system is then
#       the published image, bit for bit. BuildStream provides the tools as a
#       sandbox (iso/tools.bst) and nothing else.
#
# The seed is packed at the default zstd level; files/live-iso/build.py
# explains SEED_ZSTD_LEVEL.

# Build the live ISO into .build-iso/ (dakota-live.iso and its metadata).
[group('build')]
iso image="" origin="" graphics="":
    python3 scripts/live_iso.py {{quote(image)}} {{quote(origin)}} {{quote(graphics)}}

# ── bootc helper ─────────────────────────────────────────────────────
# Internal install adapter for generate-bootable-image.
_bootc *ARGS:
    sudo podman run \
        --rm --privileged --pid=host \
        -it \
        -v /var/lib/containers:/var/lib/containers \
        -v /dev:/dev \
        -v "{{base_dir}}:/data" \
        --security-opt label=type:unconfined_t \
        "{{image_name}}:{{image_tag}}" bootc {{ARGS}}


# ── Generate bootable disk image ─────────────────────────────────────
# Variant selects which loaded image to install (default | nvidia).
# Mirrors `just build` / `just export`'s tag scheme.
[group('test')]
generate-bootable-image variant="default" $base_dir=base_dir $filesystem=filesystem:
    #!/usr/bin/env bash
    set -euo pipefail

    case "{{variant}}" in
        default) FINAL_NAME="{{image_name}}" ;;
        nvidia)  FINAL_NAME="{{image_name}}-nvidia" ;;
        *) echo "ERROR: unknown variant '{{variant}}' (expected: default | nvidia)" >&2; exit 1 ;;
    esac
    if [ "{{gaming}}" = "true" ]; then
        FINAL_NAME="${FINAL_NAME}-gaming"
    fi

    REF="${FINAL_NAME}:{{image_tag}}"
    if ! sudo podman image exists "$REF"; then
        echo "ERROR: Image '$REF' not found in podman." >&2
        echo "Run 'just build {{variant}}' first to build and export the OCI image." >&2
        exit 1
    fi

    if [ ! -e "${base_dir}/bootable.raw" ] ; then
        echo "==> Creating 30G sparse disk image..."
        fallocate -l 30G "${base_dir}/bootable.raw"
    fi

    echo "==> Installing $REF to disk image via bootc..."
    BUILD_IMAGE_NAME="$FINAL_NAME" just _bootc install to-disk \
        --via-loopback /data/bootable.raw \
        --filesystem "${filesystem}" \
        --wipe \
        --composefs-backend \
        --bootloader systemd \
        --karg systemd.firstboot=no \
        --karg splash \
        --karg quiet

    echo "==> Bootable disk image ready: ${base_dir}/bootable.raw"
    sync

    # Remove stale qcow2 so boot-vm uses the fresh raw image
    rm -f "${base_dir}/bootable.qcow2"

# ── Boot VM ──────────────────────────────────────────────────────────
# Boot the raw disk image.
# If qemu-system-x86_64 is installed, runs natively (UEFI/OVMF).
# Otherwise, falls back to running via docker.io/qemux/qemu-docker.
[group('test')]
boot-vm $base_dir=base_dir:
    #!/usr/bin/env bash
    set -euo pipefail

    # Resolve absolute path for Docker volume mount
    DISK=$(realpath "{{base_dir}}/bootable.raw")
    if [ ! -e "$DISK" ]; then
        echo "ERROR: ${DISK} not found. Run 'just generate-bootable-image' first." >&2
        exit 1
    fi

    # Check for native QEMU
    if command -v qemu-system-x86_64 &>/dev/null; then
        echo "==> Using native qemu-system-x86_64..."

        # Auto-detect OVMF firmware paths
        OVMF_CODE=""
        for candidate in \
            /usr/share/edk2/ovmf/OVMF_CODE.fd \
            /usr/share/OVMF/OVMF_CODE.fd \
            /usr/share/OVMF/OVMF_CODE_4M.fd \
            /usr/share/edk2/x64/OVMF_CODE.4m.fd \
            /usr/share/qemu/OVMF_CODE.fd; do
            if [ -f "$candidate" ]; then
                OVMF_CODE="$candidate"
                break
            fi
        done
        if [ -z "$OVMF_CODE" ]; then
            echo "ERROR: OVMF firmware not found. Install edk2-ovmf (Fedora) or ovmf (Debian/Ubuntu)." >&2
            exit 1
        fi

        # OVMF_VARS must be writable -- use a local copy
        OVMF_VARS="{{base_dir}}/.ovmf-vars.fd"
        if [ ! -e "$OVMF_VARS" ]; then
            OVMF_VARS_SRC=""
            for candidate in \
                /usr/share/edk2/ovmf/OVMF_VARS.fd \
                /usr/share/OVMF/OVMF_VARS.fd \
                /usr/share/OVMF/OVMF_VARS_4M.fd \
                /usr/share/edk2/x64/OVMF_VARS.4m.fd \
                /usr/share/qemu/OVMF_VARS.fd; do
                if [ -f "$candidate" ]; then
                    OVMF_VARS_SRC="$candidate"
                    break
                fi
            done
            if [ -z "$OVMF_VARS_SRC" ]; then
                echo "ERROR: OVMF_VARS not found alongside OVMF_CODE." >&2
                exit 1
            fi
            cp "$OVMF_VARS_SRC" "$OVMF_VARS"
        fi

        echo "==> Booting ${DISK} in QEMU (UEFI, KVM)..."
        echo "    Firmware: ${OVMF_CODE}"
        echo "    RAM: {{vm_ram}}M, CPUs: {{vm_cpus}}"
        echo "    Serial debug shell on ttyS1 available via QEMU monitor"
        echo ""

        qemu-system-x86_64 \
            -enable-kvm \
            -m "{{vm_ram}}" \
            -cpu host \
            -smp "{{vm_cpus}}" \
            -drive file="${DISK}",format=raw,if=virtio \
            -drive if=pflash,format=raw,readonly=on,file="${OVMF_CODE}" \
            -drive if=pflash,format=raw,file="${OVMF_VARS}" \
            -device virtio-vga \
            -display gtk \
            -device virtio-keyboard \
            -device virtio-mouse \
            -device virtio-net-pci,netdev=net0 \
            -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22 \
            -chardev stdio,id=char0,mux=on,signal=off \
            -serial chardev:char0 \
            -serial chardev:char0 \
            -mon chardev=char0

    else
        echo "==> qemu-system-x86_64 not found, falling back to docker.io/qemux/qemu-docker..."

        # Check for qcow2 image, prefer it if exists
        BOOT_MOUNT="/boot.img"
        if [ -e "{{base_dir}}/bootable.qcow2" ]; then
            DISK=$(realpath "{{base_dir}}/bootable.qcow2")
            BOOT_MOUNT="/boot.qcow2"
        fi

        # Determine which port to use (adapted from user snippet)
        port=8006
        while grep -q :${port} <<< $(ss -tunalp); do
            port=$(( port + 1 ))
        done
        echo "==> Web/VNC accessible at http://localhost:${port}"

        # Try to open browser
        xdg-open "http://localhost:${port}" &>/dev/null || true

        # Run via podman
        # Per docs: mounting to /boot.img or /boot.qcow2 bypasses BOOT and uses the local file directly
        podman run \
            --rm --privileged \
            --device /dev/kvm \
            --pull=always \
            --publish "127.0.0.1:${port}:8006" \
            --publish "127.0.0.1:2222:22" \
            --env "USER_PORTS=22" \
            --env "NETWORK=user" \
            --env "CPU_CORES={{vm_cpus}}" \
            --env "RAM_SIZE={{vm_ram}}" \
            --env "TPM=y" \
            --env "BOOT_MODE=${BOOT_MODE:-uefi}" \
            --env "ARGUMENTS=-snapshot" \
            --volume "${DISK}:${BOOT_MOUNT}" \
            ghcr.io/qemus/qemu:latest
    fi

# ── Chunkah component ownership metadata ─────────────────────────────
# Offline tests never pull images. The real BuildStream fixture is opt-in and
# intentionally has its own recipe so CI's unit gate has no Podman/network need.
[group('test')]
test-ownership-buildstream:
    DAKOTA_OWNERSHIP_REAL_BST=1 python3 -m unittest scripts.test_ownership_buildstream -v

# Real non-root/sudo export in a disposable container; never changes host sudo.
[group('test')]
test-ownership-export:
    DAKOTA_OWNERSHIP_EXPORT_TEST=1 python3 -m unittest scripts.test_ownership_export -v

# Isolated local CAS transfer and publisher test; shared BST cache is read-only.
[group('test')]
test-ownership-cold-cache default_ref nvidia_ref output:
    python3 scripts/test_ownership_cold_cache.py "{{default_ref}}" "{{nvidia_ref}}" "{{output}}"

# ── Chunkah ──────────────────────────────────────────────────────────
# Use the pre-built chunkah image from quay.io (v0.6.0).
# coreos/chunkah#113 is closed — the resolution is this physical overlay+xattr
# approach, not a libc fallback in chunkah. The overlay+fakecap-restore path
# remains required because chunkah's rustix xattr backend uses raw syscalls that
# bypass LD_PRELOAD, so xattrs must be physically applied to a writable overlay.
# See also: projectbluefin/dakota#231.
chunkify image_ref:
    #!/usr/bin/env bash
    set -euo pipefail

    if [ "${BUILD_SKIP_CHUNKIFY:-}" = "1" ]; then
        echo "==> Skipping chunkify (BUILD_SKIP_CHUNKIFY=1)"
        exit 0
    fi

    # Use sudo unless already root.
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    echo "==> Chunkifying {{image_ref}}..."

    # Resolve the mutable tag only once; config, metadata and mount use that ID.
    IMAGE_ID=$($SUDO_CMD podman image inspect --format '{{"{{"}}.Id{{"}}"}}' "{{image_ref}}")
    IMAGE_ID=${IMAGE_ID#sha256:}
    if [[ ! "$IMAGE_ID" =~ ^[0-9a-f]{64}$ ]]; then
        echo "ERROR: invalid image ID: $IMAGE_ID" >&2
        exit 1
    fi
    CONFIG=$($SUDO_CMD podman inspect "$IMAGE_ID")
    EXPORT_MANIFEST=".build-ownership/${IMAGE_ID}/fakecap-manifest.tsv"
    if [ ! -f "$EXPORT_MANIFEST" ] || [ -L "$EXPORT_MANIFEST" ] || [ "$(cat ".build-ownership/${IMAGE_ID}/image-id" 2>/dev/null || true)" != "$IMAGE_ID" ]; then
        echo "ERROR: no validated ownership manifest bound to immutable image ID $IMAGE_ID" >&2
        exit 1
    fi

    # Compile fakecap-restore from source if not already built. CI chunkifies
    # two images in parallel, so build privately and rename into place: a
    # concurrent run must never execute a partially written binary.
    FAKECAP_RESTORE="{{justfile_directory()}}/files/fakecap/fakecap-restore"
    if [ ! -x "$FAKECAP_RESTORE" ]; then
        echo "==> Compiling fakecap-restore..."
        FAKECAP_BUILD=$(mktemp "${FAKECAP_RESTORE}.XXXXXX")
        gcc -O2 -o "$FAKECAP_BUILD" "{{justfile_directory()}}/files/fakecap/fakecap-restore.c"
        mv -f "$FAKECAP_BUILD" "$FAKECAP_RESTORE"
    fi

    # Install cleanup before allocating anything, including partial mktemp failures.
    LOWER=""; UPPER=""; WORK=""; MERGED=""; MANIFEST_DIR=""; OUTPUT_DIR=""
    cleanup() {
        status=$?
        trap - EXIT
        set +e
        mounted=false
        if [ -n "$MERGED" ] && $SUDO_CMD mountpoint -q "$MERGED"; then
            if ! $SUDO_CMD umount "$MERGED"; then
                echo "ERROR: overlay still mounted at $MERGED; preserving overlay and lower mount" >&2
                mounted=true
                [ "$status" -ne 0 ] || status=1
            fi
        fi
        if [ "$mounted" = false ]; then
            for directory in "$UPPER" "$WORK" "$MERGED"; do
                if [ -n "$directory" ]; then
                    $SUDO_CMD rm -rf -- "$directory" || { [ "$status" -ne 0 ] || status=1; }
                fi
            done
            if [ -n "$LOWER" ]; then
                $SUDO_CMD podman image umount "$IMAGE_ID" >/dev/null || { [ "$status" -ne 0 ] || status=1; }
            fi
        fi
        for directory in "$MANIFEST_DIR" "$OUTPUT_DIR"; do
            if [ -n "$directory" ]; then
                $SUDO_CMD rm -rf -- "$directory" || { [ "$status" -ne 0 ] || status=1; }
            fi
        done
        exit "$status"
    }
    trap cleanup EXIT

    # Check exact TSV bytes against the final-image sidecar, then consume a
    # private copy so a concurrent export cannot change them after validation.
    MANIFEST_DIR=$(mktemp -d)
    MANIFEST="$MANIFEST_DIR/manifest.tsv"
    $SUDO_CMD python3 scripts/ownership_metadata.py prepare-chunkify \
        --sidecar ".build-ownership/${IMAGE_ID}/ownership-final.json" \
        --image-id "$IMAGE_ID" --manifest "$EXPORT_MANIFEST" --output "$MANIFEST"

    # Chunkah's raw xattr syscalls require a physical writable overlay.
    LOWER=$($SUDO_CMD podman image mount "$IMAGE_ID")

    # Pick disk-backed scratch with room for both overlay copy-ups and the
    # uncompressed OCI directory (roughly another image-sized allocation).
    # Do not put the layer output in /tmp: runner tmpfs can be smaller than
    # one image. Keep the existing largest-free-filesystem selection.
    _OVERLAY_TMPDIR="/var/tmp"
    for _candidate in /var/lib/containers /var/tmp; do
        if [ -d "$_candidate" ]; then
            _free=$(df --output=avail "$_candidate" 2>/dev/null | tail -1 || echo 0)
            _best=$(df --output=avail "$_OVERLAY_TMPDIR" 2>/dev/null | tail -1 || echo 0)
            if (( _free > _best )); then _OVERLAY_TMPDIR="$_candidate"; fi
        fi
    done
    echo "==> overlay tmpdir: ${_OVERLAY_TMPDIR} ($(df -h --output=avail "${_OVERLAY_TMPDIR}" | tail -1 | tr -d ' ') free)"
    # Allocate as root: the candidates can be root-owned (/var/lib/containers),
    # and only root uses these directories (overlay mount, chunkah, podman pull).
    UPPER=$($SUDO_CMD mktemp -d -p "$_OVERLAY_TMPDIR"); WORK=$($SUDO_CMD mktemp -d -p "$_OVERLAY_TMPDIR"); MERGED=$($SUDO_CMD mktemp -d -p "$_OVERLAY_TMPDIR")
    OUTPUT_DIR=$($SUDO_CMD mktemp -d -p "$_OVERLAY_TMPDIR")
    $SUDO_CMD chmod 755 "$UPPER" "$WORK" "$MERGED"
    $SUDO_CMD mount -t overlay overlay \
        -o "lowerdir=${LOWER},upperdir=${UPPER},workdir=${WORK}" \
        "$MERGED"

    echo "==> Applying user.component xattrs via fakecap-restore..."
    $SUDO_CMD "$FAKECAP_RESTORE" "$MANIFEST" "$MERGED"

    # Podman's squash RUN creates /sys with the build time as its mtime, which
    # would change the unclaimed layer on every export. Pin it to /usr's
    # deterministic BuildStream mtime; the write lands in the overlay upper.
    if [ -d "$MERGED/sys" ]; then
        $SUDO_CMD touch -r "$MERGED/usr" "$MERGED/sys"
    fi

    # Run chunkah against the overlay (bind-mounted read-only).
    # --max-layers 120 balances layer granularity with registry storage space.
    # CHUNKAH_CONFIG_STR preserves OCI labels (containers.bootc=1).
    # chunkah image pinned by tag+digest for reproducibility.
    # Pre-pull with retries so transient registry 5xx errors don't abort the run.
    # Note: coreos/chunkah#113 was closed — the resolution is this overlay+xattr approach,
    # not a libc fallback in chunkah. The overlay+fakecap path stays required.
    CHUNKAH_REF="quay.io/coreos/chunkah:v0.6.0@sha256:ff8b8b466a942ec6000445d4001fc661e2fc5a952ad9ee29b4de9ab09d1d1708"
    for attempt in 1 2 3; do
        $SUDO_CMD podman pull "$CHUNKAH_REF" && break
        echo "==> chunkah pull attempt $attempt failed, retrying in 10s..."
        [ "$attempt" -lt 3 ] && sleep 10
    done
    # Write the existing layer blobs directly, rather than wrapping them in
    # an archive and streaming it through podman load (coreos/chunkah#137).
    $SUDO_CMD podman run --rm \
        --pull never \
        --security-opt label=type:unconfined_t \
        -v "${MERGED}:/chunkah:ro" \
        -v "${OUTPUT_DIR}:/chunkah-output:rw" \
        -e "CHUNKAH_ROOTFS=/chunkah" \
        -e "CHUNKAH_CONFIG_STR=$CONFIG" \
        "$CHUNKAH_REF" build --max-layers 120 --prune /sysroot/ \
        --label ostree.commit- --label ostree.final-diffid- \
        --output oci:/chunkah-output/image

    NEW_ID=$($SUDO_CMD podman pull --quiet "oci:${OUTPUT_DIR}/image")
    NEW_ID=${NEW_ID#sha256:}
    if [[ ! "$NEW_ID" =~ ^[0-9a-f]{64}$ ]]; then
        echo "ERROR: invalid imported Chunkah image ID: $NEW_ID" >&2
        exit 1
    fi
    echo "==> Retagging chunked image to {{image_ref}}..."
    $SUDO_CMD podman tag "$NEW_ID" "{{image_ref}}"

    # Lint, audits and publication already use the rootful store. Local users
    # can explicitly request a second copy for rootless tools that need it.
    if [ "${BUILD_CHUNKIFY_COPY_TO_USER:-0}" = "1" ] && [ -n "$SUDO_CMD" ]; then
        $SUDO_CMD podman save "$NEW_ID" | podman load
        podman tag "$NEW_ID" "{{image_ref}}"
    fi

# ── bcvk (fast VM testing) ───────────────────────────────────────────

# Fail instead of changing the host when a VM prerequisite is missing.
_ensure-bcvk:
    #!/usr/bin/env bash
    set -euo pipefail
    if ! command -v bcvk &>/dev/null; then
        echo "ERROR: bcvk is required for VM recipes." >&2
        echo "Install bcvk and ensure qemu-kvm and virtiofsd are installed on the host." >&2
        exit 1
    fi


# Boot the built image instantly in an ephemeral VM via bcvk.
# No disk image needed -- boots directly from the container via virtiofs.
# Requires: bcvk, qemu-kvm, virtiofsd (sudo dnf install bcvk qemu-kvm virtiofsd)
[group('test')]
boot-fast: _ensure-bcvk
    #!/usr/bin/env bash
    set -euo pipefail

    # Use sudo unless already root
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    if ! $SUDO_CMD podman image exists "{{image_name}}:{{image_tag}}"; then
        echo "ERROR: Image '{{image_name}}:{{image_tag}}' not found in podman." >&2
        echo "Run 'just build' first to build and export the OCI image." >&2
        exit 1
    fi

    echo "==> Booting {{image_name}}:{{image_tag}} in ephemeral VM (bcvk)..."
    echo "    RAM: {{vm_ram}}M, CPUs: {{vm_cpus}}"
    echo "    No disk image -- boots directly via virtiofs"
    echo ""
    $SUDO_CMD bcvk ephemeral run-ssh \
        --memory "{{vm_ram}}M" \
        --vcpus "{{vm_cpus}}" \
        "localhost/{{image_name}}:{{image_tag}}"

# Automated boot smoke test — boots the image, verifies GDM starts, exits 0/1.
# Non-interactive. Intended for CI and agent verification loops.
# Requires: bcvk, qemu-kvm, virtiofsd
[group('test')]
boot-test: _ensure-bcvk
    #!/usr/bin/env bash
    set -euo pipefail

    VM_NAME="dakota-boot-test-$$"
    TIMEOUT="${BOOT_TEST_TIMEOUT:-120}"
    STATUS=1

    # Use sudo unless already root
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    if ! $SUDO_CMD podman image exists "{{image_name}}:{{image_tag}}"; then
        echo "ERROR: Image '{{image_name}}:{{image_tag}}' not found in podman." >&2
        echo "Run 'just build' first to build and export the OCI image." >&2
        exit 1
    fi

    cleanup() {
        echo "==> Tearing down VM ${VM_NAME}..."
        $SUDO_CMD bcvk ephemeral rm -f "$VM_NAME" 2>/dev/null || true
    }
    trap cleanup EXIT

    echo "==> boot-test: launching ephemeral VM (timeout: ${TIMEOUT}s)..."
    $SUDO_CMD bcvk ephemeral run -d --rm -K \
        --memory "{{vm_ram}}M" \
        --vcpus "{{vm_cpus}}" \
        --name "$VM_NAME" \
        "localhost/{{image_name}}:{{image_tag}}"

    # Wait for SSH to become available
    echo "==> Waiting for SSH..."
    ELAPSED=0
    while [ $ELAPSED -lt "$TIMEOUT" ]; do
        if $SUDO_CMD bcvk ephemeral ssh "$VM_NAME" -- true 2>/dev/null; then
            break
        fi
        sleep 5
        ELAPSED=$((ELAPSED + 5))
    done

    if [ $ELAPSED -ge "$TIMEOUT" ]; then
        echo "FAIL: SSH did not become available within ${TIMEOUT}s" >&2
        exit 1
    fi
    echo "==> SSH up after ~${ELAPSED}s"

    # Check services
    echo "==> Checking critical services..."
    CHECKS=(
        "graphical.target:systemctl is-active graphical.target"
        "gdm:systemctl is-active gdm"
        "bootc:bootc status"
        "no-zram:test ! -e /sys/block/zram0"
    )

    PASS=0
    FAIL=0
    for check in "${CHECKS[@]}"; do
        NAME="${check%%:*}"
        CMD="${check#*:}"
        if $SUDO_CMD bcvk ephemeral ssh "$VM_NAME" -- $CMD &>/dev/null; then
            echo "  ✓ ${NAME}"
            PASS=$((PASS + 1))
        else
            echo "  ✗ ${NAME}" >&2
            FAIL=$((FAIL + 1))
        fi
    done

    echo ""
    if [ $FAIL -eq 0 ]; then
        echo "PASS: all ${PASS} checks passed"
        STATUS=0
    else
        echo "FAIL: ${FAIL} check(s) failed" >&2
    fi
    exit $STATUS

# ── SBOM ─────────────────────────────────────────────────────────────
# Generate a BST-native SBOM (SPDX 2.3) using buildstream-sbom.
# Reads directly from BST element metadata — captures all ~1100+ elements
# including GNOME/GTK/systemd from junctions (unlike syft which can only
# fingerprint binaries in the rootfs and misses source-built packages).
# Does NOT require a pre-built image — just the BST project files.
# Output: dakota.spdx.json in repo root.
#
# Local testing:
#   just sbom                                # generate SBOM
#   just sbom gaming                         # generate gaming SBOM (OGC kernel)
#   jq '.spdxVersion' dakota.spdx.json      # verify SPDX-2.3
#   jq '.packages | length' dakota.spdx.json  # expect ~1100+
#   jq -r '.packages[].name' dakota.spdx.json | grep -i "gnome\|gtk\|systemd"
# Each variant selects its own BuildStream gaming option so the SBOM graph
# matches the published image (gaming variants include core/linux-ogc.bst).
[group('test')]
sbom variant="default":
    #!/usr/bin/env bash
    set -euo pipefail

    case "{{variant}}" in
        default)       ELEMENT="oci/bluefin.bst";        SPDX_NAME="dakota";               OUTFILE="dakota.spdx.json";               GAMING="false" ;;
        nvidia)        ELEMENT="oci/bluefin-nvidia.bst"; SPDX_NAME="dakota-nvidia";        OUTFILE="dakota-nvidia.spdx.json";        GAMING="false" ;;
        gaming)        ELEMENT="oci/bluefin.bst";        SPDX_NAME="dakota-gaming";        OUTFILE="dakota-gaming.spdx.json";        GAMING="true" ;;
        nvidia-gaming) ELEMENT="oci/bluefin-nvidia.bst"; SPDX_NAME="dakota-nvidia-gaming"; OUTFILE="dakota-nvidia-gaming.spdx.json"; GAMING="true" ;;
        *) echo "ERROR: unknown variant '{{variant}}' (expected: default | nvidia | gaming | nvidia-gaming)" >&2; exit 1 ;;
    esac

    # Persist host-side caches before bind-mounting them into podman.
    # actions/cache restores archives but does not create missing directories on a cold miss.
    mkdir -p "${HOME}/.cache/buildstream"
    mkdir -p "${HOME}/.config/buildstream-generate"
    GIT_SHA="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
    # Prime the generated source plugin cache (snakeoil secureboot keys).
    # The gnome-build-meta generated.py plugin runs `make` on first use and
    # caches the result. If the cache is cold, the make output pollutes stdout
    # and breaks buildstream-sbom's bst show pipe. Priming here ensures the
    # cache is warm before buildstream-sbom runs.
    # Prefer runc (GitHub runners); fall back to crun (Dakota hosts) when absent.
    RUNTIME_ARGS=()
    if command -v runc >/dev/null 2>&1; then
        RUNTIME_ARGS=(--runtime runc)
    elif command -v crun >/dev/null 2>&1; then
        RUNTIME_ARGS=(--runtime crun)
    fi

    echo "==> Priming BST generated source cache (${ELEMENT})..."
    podman run --rm \
        --privileged \
        --device /dev/fuse \
        --network=host \
        "${RUNTIME_ARGS[@]}" \
        -v "{{justfile_directory()}}:/src:rw" \
        -v "${HOME}/.cache/buildstream:/root/.cache/buildstream:rw" \
        -v "${HOME}/.config/buildstream-generate:/root/.config/buildstream-generate:rw" \
        -w /src \
        "{{bst2_image}}" \
        bash -c "bst --no-colors -o secure_boot_signing true -o gaming ${GAMING} show --deps none --format '%{name}' ${ELEMENT}" \
        2>/dev/null || true

    # Published images are always signed, so the SBOM resolves the signed
    # graph. The private key is a local source; `show` only needs its absence
    # to change cache keys, so this works without the key present.
    echo "==> Generating BST-native SBOM with buildstream-sbom (${ELEMENT} → ${OUTFILE})..."
    # Ensure pip cache directory exists before podman bind-mount.
    # actions/cache does not create the path on a cold cache miss; podman
    # refuses to start (exit 125) if the host-side directory is absent.
    mkdir -p "${HOME}/.cache/pip"
    # Pinned to commit 0706fec3 (2026-04-01) — latest main, includes element
    # names in SPDX output (issue #9 fix). Switch to a versioned PyPI release
    # once the project publishes one.
    podman run --rm \
        --privileged \
        --device /dev/fuse \
        --network=host \
        "${RUNTIME_ARGS[@]}" \
        -v "{{justfile_directory()}}:/src:rw" \
        -v "${HOME}/.cache/buildstream:/root/.cache/buildstream:rw" \
        -v "${HOME}/.config/buildstream-generate:/root/.config/buildstream-generate:rw" \
        -v "${HOME}/.cache/pip:/root/.cache/pip:rw" \
        -w /src \
        -e ELEMENT="${ELEMENT}" \
        -e SPDX_NAME="${SPDX_NAME}" \
        -e OUTFILE="${OUTFILE}" \
        -e GAMING="${GAMING}" \
        -e GIT_SHA="${GIT_SHA}" \
        "{{bst2_image}}" \
        bash -c '
            for attempt in 1 2 3; do
                pip install --quiet \
                    git+https://gitlab.com/BuildStream/buildstream-sbom.git@0706fec3bedf6f73bd9d2fed32c2aed585feef8d \
                    && break
                echo "buildstream-sbom install failed (attempt ${attempt}/3); retrying in 5s..."
                [ "${attempt}" -lt 3 ] && sleep 5
            done
            buildstream-sbom "${ELEMENT}" \
                --spdx-name "${SPDX_NAME}" \
                --spdx-namespace "https://github.com/projectbluefin/dakota/sbom/${GIT_SHA}" \
                --spdx-creator "Tool: buildstream-sbom" \
                --spdx-creator "Organization: projectbluefin" \
                --deps all \
                --option secure_boot_signing true \
                --option gaming "${GAMING}" \
                --output "/src/${OUTFILE}"
        '
    echo ""
    echo "==> SBOM written to: $(pwd)/${OUTFILE}"
    du -sh "${OUTFILE}"
    echo ""
    echo "==> Package count:"
    jq '.packages | length' "${OUTFILE}"

    # Gaming SBOMs must carry the pinned OGC kernel source version so
    # downstream consumers can identify it without source-tree guesses (#1409).
    if [ "${GAMING}" = "true" ]; then
        jq -e '.packages[] | select(.externalRefs[]?.referenceLocator == "core/linux-ogc.bst")
               | select(.versionInfo != null and .versionInfo != "")' "${OUTFILE}" >/dev/null \
            || { echo "ERROR: gaming SBOM is missing core/linux-ogc.bst source version" >&2; exit 1; }
    fi

# ── Verify supply-chain signatures ───────────────────────────────────
# Verify cosign signature + SBOM referrer + SLSA attestation for a
# pushed image. Requires: cosign, oras, gh CLI.
# Usage: just verify                           (uses ghcr.io/projectbluefin/dakota:stable)
#        just verify ghcr.io/projectbluefin/dakota:testing
[group('test')]
verify image_ref="":
    #!/usr/bin/env bash
    set -euo pipefail

    IMAGE="{{image_ref}}"
    [ -z "$IMAGE" ] && IMAGE="ghcr.io/projectbluefin/dakota:stable"

    echo "==> Verifying supply-chain security for: ${IMAGE}"
    echo ""
    STATUS=0

    # 1. Cosign keyless signature
    echo "── Cosign signature (keyless / Sigstore OIDC) ──"
    if ! command -v cosign &>/dev/null; then
        echo "FAIL: cosign is not installed" >&2
        STATUS=1
    else
        cosign verify \
            --certificate-identity-regexp '{{cosign_identity}}' \
            --certificate-oidc-issuer https://token.actions.githubusercontent.com \
            "${IMAGE}" && echo "PASS: signature valid" || { echo "FAIL: signature check failed"; STATUS=1; }
    fi
    echo ""

    # 2. SBOM referrer
    echo "── SBOM OCI referrer ──"
    if ! command -v oras &>/dev/null; then
        echo "FAIL: oras is not installed" >&2
        STATUS=1
    else
        oras discover "${IMAGE}" && echo "PASS: referrers listed above" || { echo "FAIL: oras discover failed"; STATUS=1; }
    fi
    echo ""

    # 3. SLSA attestation
    echo "── SLSA build provenance (actions/attest) ──"
    if ! command -v gh &>/dev/null; then
        echo "FAIL: gh is not installed" >&2
        STATUS=1
    else
        gh attestation verify "oci://${IMAGE}" \
            --repo projectbluefin/dakota && echo "PASS: attestation valid" || { echo "FAIL: attestation check failed"; STATUS=1; }
    fi

    exit "${STATUS}"

# ── E2E dispatch ─────────────────────────────────────────────────────
# e2e.yml is workflow_dispatch-only — PRs do not publish a :testing build
# first, so running smoke on a PR would test a stale image. Dispatching it was
# a loose `gh workflow run` incantation with no recipe until now.
#
# Dispatch the e2e workflow against a published image.
[group('test')]
e2e suites="smoke" image="ghcr.io/projectbluefin/dakota:testing":
    #!/usr/bin/env bash
    set -euo pipefail
    if ! command -v gh >/dev/null 2>&1; then
        echo "gh CLI is required to dispatch the e2e workflow" >&2
        exit 2
    fi
    echo "==> Dispatching e2e: suites={{suites}} image={{image}}"
    gh workflow run e2e.yml \
        --repo projectbluefin/dakota \
        --field image="{{image}}" \
        --field suites="{{suites}}"
    echo "==> Watch it with: gh run list --repo projectbluefin/dakota --workflow e2e.yml --limit 5"

# ── Lint ─────────────────────────────────────────────────────────────
[group('test')]
lint:
    #!/usr/bin/env bash
    set -euo pipefail

    # Use sudo unless already root
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    echo "==> Linting {{image_name}}:{{image_tag}} with bootc container lint..."
    $SUDO_CMD podman run --rm --privileged --pull=never \
        "{{image_name}}:{{image_tag}}" \
        bootc container lint

# ── Swap audit ───────────────────────────────────────────────────────
# Assert the image's swap architecture: zram disabled, zswap kargs present,
# swapfile units wired. Guards against the #1131 overlap regression where the
# upstream zram-generator config silently won over the intended override.
[group('test')]
swap-audit:
    #!/usr/bin/env bash
    set -euo pipefail

    # Use sudo unless already root
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    echo "==> Auditing swap/zram configuration in {{image_name}}:{{image_tag}}..."
    $SUDO_CMD podman run --rm --pull=never \
        "{{image_name}}:{{image_tag}}" \
        bash -c '
        set -uo pipefail
        STATUS=0
        fail() { echo "FAIL: $1" >&2; STATUS=1; }

        if grep -q "^\[zram" /usr/lib/systemd/zram-generator.conf 2>/dev/null; then
            fail "/usr/lib/systemd/zram-generator.conf still defines a zram device"
        fi
        if compgen -G "/etc/systemd/zram-generator.conf*" > /dev/null; then
            fail "unexpected zram-generator config under /etc"
        fi

        # GNOME OS zswap-generator would add a loop-backed swap on the read-only root.
        if [ -e /usr/lib/systemd/system-generators/zswap-generator ] || [ -e /usr/lib/zswap-generator ]; then
            fail "GNOME OS zswap-generator still shipped"
        fi
        [ -e /usr/lib/sysctl.d/50-zswap.conf ] && fail "GNOME OS 50-zswap.conf sysctl still shipped"
        SYSCTL=/usr/lib/sysctl.d/60-zswap.conf
        for setting in "vm.swappiness = 100" "vm.watermark_scale_factor = 200" "vm.watermark_boost_factor = 0"; do
            grep -qxF "$setting" "$SYSCTL" 2>/dev/null || fail "$SYSCTL missing: $setting"
        done

        KARGS=/usr/lib/bootc/kargs.d/20-zswap.toml
        if [ ! -f "$KARGS" ]; then
            fail "$KARGS missing"
        else
            grep -q "zswap.enabled=1" "$KARGS" || fail "zswap.enabled=1 karg missing"
            # kernel 7.x removed the zswap.zpool parameter
            grep -q "zpool" "$KARGS" && fail "dead zswap.zpool karg present"
        fi

        [ -f /usr/lib/systemd/system/var-swap-swapfile.swap ] \
            || fail "var-swap-swapfile.swap unit missing"
        [ -L /usr/lib/systemd/system/swap.target.wants/var-swap-swapfile.swap ] \
            || fail "swap.target.wants/var-swap-swapfile.swap symlink missing"
        [ -x /usr/libexec/bluefin-swapfile-init ] \
            || fail "/usr/libexec/bluefin-swapfile-init missing or not executable"

        # Actually run it. The container overlayfs cannot back a swapfile so it
        # exits early, but only after sizing and the free-space arithmetic --
        # which is where a broken coreutils invocation would surface. Presence
        # checks alone shipped exactly such a bug once.
        /usr/libexec/bluefin-swapfile-init \
            || fail "bluefin-swapfile-init exited non-zero"

        [ "$STATUS" -eq 0 ] && echo "PASS: swap/zram configuration OK"
        exit "$STATUS"
        '

# ── Avatar audit ─────────────────────────────────────────────────────
# Assert the Bluefin dinosaur avatars are actually reachable by GNOME's
# account-picture pickers. Guards against the #353 regression class, where
# the art shipped fine but nothing pointed GNOME at it.
#
# Two independent ways this breaks silently, both checked here:
#   1. common.bst stops ingesting /usr/share/pixmaps/faces/bluefin/*.jpg.
#   2. The dconf override ships but never reaches the compiled distro db
#      (element dropped from the layer, or `dconf update` did not run).
#
# org.gnome.desktop.interface avatar-directories REPLACES the default face
# dirs rather than adding to them (gnome-control-center
# panels/system/users/cc-avatar-chooser.c, gnome-initial-setup
# pages/account/um-photo-dialog.c), so a stale or typo'd path yields an
# empty picker with no fallback. Every listed dir is therefore checked for
# existence and for actual .jpg content.
[group('test')]
avatar-audit:
    #!/usr/bin/env bash
    set -euo pipefail

    # Use sudo unless already root
    SUDO_CMD=""
    if [ "$(id -u)" -ne 0 ]; then
        SUDO_CMD="sudo"
    fi

    echo "==> Auditing user-avatar configuration in {{image_name}}:{{image_tag}}..."
    $SUDO_CMD podman run --rm --pull=never \
        "{{image_name}}:{{image_tag}}" \
        bash -c '
        set -uo pipefail
        STATUS=0
        fail() { echo "FAIL: $1" >&2; STATUS=1; }

        Q=$(printf "\047")
        KEYFILE=/etc/dconf/db/distro.d/07-dakota-avatar-directories
        DB=/etc/dconf/db/distro

        # The art itself, straight from bluefin/common.bst.
        compgen -G "/usr/share/pixmaps/faces/bluefin/*.jpg" > /dev/null \
            || fail "no Bluefin avatar art under /usr/share/pixmaps/faces/bluefin"

        # The distro dconf profile must read the distro db at all.
        grep -qx "system-db:distro" /etc/dconf/profile/user 2>/dev/null \
            || fail "/etc/dconf/profile/user does not read system-db:distro"

        if [ ! -f "$KEYFILE" ]; then
            fail "$KEYFILE missing"
        elif [ ! -f "$DB" ]; then
            fail "compiled dconf db $DB missing -- did dconf update run?"
        else
            VALUE=$(sed -n "s/^avatar-directories=//p" "$KEYFILE")
            if [ -z "$VALUE" ]; then
                fail "avatar-directories key missing from $KEYFILE"
            else
                DIRS=$(printf "%s" "$VALUE" | tr -d "[]${Q} " | tr "," "\n" | grep -v "^$")
                if [ -z "$DIRS" ]; then
                    fail "avatar-directories is empty -- the picker would show nothing"
                else
                    while read -r dir; do
                        [ -d "$dir" ] \
                            || { fail "avatar-directories lists $dir, which is not in the image"; continue; }
                        compgen -G "${dir}/*.jpg" > /dev/null \
                            || fail "$dir contains no .jpg faces"
                        # gvdb keeps strings verbatim, so the compiled db can
                        # be grepped without a dconf/D-Bus round trip.
                        grep -qaF "$dir" "$DB" \
                            || fail "$dir absent from compiled $DB -- override did not reach the db"
                    done <<< "$DIRS"
                fi
            fi
        fi

        [ "$STATUS" -eq 0 ] && echo "PASS: user-avatar configuration OK"
        exit "$STATUS"
        '
