# vim: set ft=make :
# This file should only contain bluefin specific stuff

# Configure Bluefin-CLI Terminal Experience with Brew
[group('System')]
[no-exit-message]
bluefin-cli:
    @ublue-bling
    brew bundle --file=/usr/share/ublue-os/homebrew/cli.Brewfile

# Install system flatpaks for rebasers
[group('System')]
install-system-flatpaks $confirm="1":
    #!/usr/bin/env bash
    set -euo pipefail
    case "$confirm" in
        0|1) ;;
        *) echo "confirm must be 0 or 1" >&2; exit 2 ;;
    esac
    if [ "$confirm" != 0 ] ; then
        gum confirm "Install system flatpaks?" || exit 0
    fi
    brewfile="${TARGET_FLATPAK_FILE:-/usr/share/ublue-os/homebrew/system-flatpaks.Brewfile}"
    installed="$(flatpak list --system --app --columns=application 2>/dev/null || true)"
    apps=()
    while IFS= read -r line; do
        if [[ "$line" =~ ^[[:space:]]*flatpak[[:space:]]+\"([^\"]+)\" ]]; then
            app_id="${BASH_REMATCH[1]}"
            if grep -Fxq "$app_id" <<< "$installed"; then
                echo "$app_id is already installed; leaving it unchanged."
            else
                apps+=("$app_id")
            fi
        fi
    done < "$brewfile"
    if [[ ${#apps[@]} -eq 0 ]]; then
        echo "All requested Flatpaks are already installed."
        exit 0
    fi
    # Drop --assumeyes when attached to a terminal so polkit can prompt in
    # seatless sessions (SSH, remote desktop).
    if [[ -t 0 && -t 1 ]]; then
        flags=()
    else
        flags=(--assumeyes)
    fi
    flatpak install --system "${flags[@]}" flathub "${apps[@]}"

# Install default system flatpaks (alias for install-system-flatpaks)
# For additional applications, use ChairLift (Applications page)
[group('System')]
bluefin-apps:
    echo "Installing default system flatpaks..."
    @ujust install-system-flatpaks

alias switch-stream := rebase-helper
alias switch-streams := rebase-helper
alias rollback-helper := rebase-helper

# Switch Dakota stream or variant, or roll back to the previous deployment
[group('System')]
rebase-helper:
    #!/usr/bin/bash
    set -euo pipefail
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo "Run ujust rebase-helper in a terminal." >&2
        exit 1
    fi

    REGISTRY="ghcr.io/projectbluefin"
    # Written once per boot by ublue-booted-image.service; unprivileged
    # bootc status cannot report the booted ref.
    BOOTED_REF=""
    [[ -r /run/ublue-os/booted-image ]] && read -r BOOTED_REF < /run/ublue-os/booted-image

    CUR_VARIANT=""
    CUR_STREAM=""
    # Any tag counts, so experiment streams and PR images can switch variant too.
    # sysext images are the exception: they come in other variants.
    if [[ "${BOOTED_REF}" =~ ^${REGISTRY}/(dakota(-nvidia)?(-gaming)?):([a-z0-9][a-z0-9-]*)$ &&
        "${BASH_REMATCH[4]}" != sysext-* ]]; then
        CUR_VARIANT="${BASH_REMATCH[1]}"
        CUR_STREAM="${BASH_REMATCH[4]}"
        echo "Current image: ${CUR_VARIANT}:${CUR_STREAM}"
    else
        echo "Current image: ${BOOTED_REF:-unknown} (not a Dakota stream)"
    fi

    reboot_prompt() {
        if gum confirm "Reboot now to finish?"; then
            systemctl reboot
        else
            echo "The change takes effect on the next reboot."
        fi
    }

    ACTION="$(gum choose --header="What would you like to do?" \
        "Switch stream" "Switch variant" "Roll back to the previous deployment" "Cancel")" || exit 0
    case "${ACTION}" in
        "Roll back to the previous deployment")
            gum confirm "Boot the previous deployment on next reboot?" || exit 0
            sudo bootc rollback
            reboot_prompt
            exit 0
            ;;
        "Switch stream"|"Switch variant") ;;
        *) exit 0 ;;
    esac

    NEW_VARIANT="${CUR_VARIANT:-dakota}"
    NEW_STREAM="${CUR_STREAM:-stable}"

    if [[ "${ACTION}" == "Switch stream" ]]; then
        STREAMS=(
            "stable: tested releases promoted from testing"
            "testing: daily builds that feed stable"
            "next: GNOME development builds, expect breakage"
        )
        # Experiments are open draft pull requests into testing with the "stream"
        # label, and the stream is named after the branch. One that is no longer
        # a draft is paused. Without a network, or when GitHub
        # does not answer, offer only the fixed streams.
        mapfile -t EXPERIMENTS < <(
            curl -fsS --max-time 10 "https://api.github.com/repos/projectbluefin/dakota/pulls?state=open&per_page=100" 2>/dev/null |
                jq -r '.[]
                    | select(.draft and .base.ref == "testing" and any(.labels[]; .name == "stream"))
                    | select(.head.repo.full_name == "projectbluefin/dakota")
                    | (.head.ref | capture("^(feat|exp)/(?<name>[a-z0-9][a-z0-9-]{0,39})$").name) as $name
                    | "\($name): experiment, \(.title | gsub("[[:cntrl:]]"; ""))"' 2>/dev/null
        ) || true
        CHOICE="$(gum choose --header="Choose a stream" "${STREAMS[@]}" "${EXPERIMENTS[@]}")" || exit 0
        NEW_STREAM="${CHOICE%%:*}"
    else
        CHOICE="$(gum choose --header="Choose a variant" \
            "dakota: standard" \
            "dakota-nvidia: NVIDIA driver" \
            "dakota-gaming: gaming stack" \
            "dakota-nvidia-gaming: gaming stack with NVIDIA driver")" || exit 0
        NEW_VARIANT="${CHOICE%%:*}"

        # PCI vendor 0x10de is NVIDIA; class 0x03xxxx is a display controller.
        HAS_NVIDIA=0
        for dev in /sys/bus/pci/devices/*; do
            if [[ "$(cat "${dev}/vendor" 2>/dev/null)" == "0x10de" && "$(cat "${dev}/class" 2>/dev/null)" == 0x03* ]]; then
                HAS_NVIDIA=1
                break
            fi
        done
        if [[ "${NEW_VARIANT}" == *-nvidia* && "${HAS_NVIDIA}" == 0 ]]; then
            gum confirm "No NVIDIA GPU detected. Switch to an NVIDIA variant anyway?" || exit 0
        elif [[ "${NEW_VARIANT}" != *-nvidia* && "${HAS_NVIDIA}" == 1 ]]; then
            gum confirm "An NVIDIA GPU is present. Without the NVIDIA variant it falls back to the open-source driver. Continue?" || exit 0
        fi
    fi

    if [[ "${NEW_VARIANT}" == "${CUR_VARIANT}" && "${NEW_STREAM}" == "${CUR_STREAM}" ]]; then
        echo "Already on ${CUR_VARIANT}:${CUR_STREAM}; nothing to do."
        exit 0
    fi

    TARGET="${REGISTRY}/${NEW_VARIANT}:${NEW_STREAM}"
    gum confirm "Switch to ${TARGET}?" || exit 0
    sudo bootc switch "${TARGET}"
    reboot_prompt

# Set up Secure Boot: install the signed boot chain and enroll Dakota's key
[group('System')]
enroll-secure-boot-key:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -x /usr/libexec/dakota-secure-boot ]; then
        echo "This Dakota image is not signed for Secure Boot." >&2
        exit 1
    fi
    if [ ! -t 0 ]; then
        echo "Interactive terminal required" >&2
        exit 1
    fi
    sudo /usr/libexec/dakota-secure-boot enroll

# Show the Secure Boot setup: shim, boot entry, Dakota's key and lockdown
[group('System')]
secure-boot-status:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -x /usr/libexec/dakota-secure-boot ]; then
        echo "This Dakota image is not signed for Secure Boot." >&2
        exit 1
    fi
    sudo /usr/libexec/dakota-secure-boot status

# Check whether this system meets Easy Anti-Cheat for Linux v2 requirements
[group('System')]
check-anticheat:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -x /usr/libexec/dakota-secure-boot ]; then
        echo "This Dakota image is not signed for Secure Boot." >&2
        exit 1
    fi
    /usr/libexec/dakota-secure-boot check

# Allow per-process network statistics (Mission Center, nethogs) for all users
[group('System')]
toggle-network-monitoring:
    #!/usr/bin/env bash
    set -euo pipefail
    UNIT=usr-bin-nethogs.mount
    if [ ! -t 0 ]; then
        echo "Interactive terminal required" >&2
        exit 1
    fi
    if systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then
        echo "Per-process network monitoring is enabled."
        gum confirm "Disable it?" || exit 0
        sudo systemctl disable --now "$UNIT"
        gum style --foreground 245 "Disabled. nethogs now needs sudo; restart Mission Center to apply."
    else
        echo "Per-process network monitoring is disabled."
        echo "Enabling lets every local user run nethogs with packet-capture access (cap_net_raw)."
        gum confirm "Enable it?" || exit 0
        sudo systemctl enable --now "$UNIT"
        gum style --foreground 82 "✓ Enabled. Restart Mission Center to see per-process network usage."
    fi

# Compress new writes on the Btrfs root filesystem with zstd
[group('System')]
toggle-btrfs-compression:
    #!/usr/bin/env bash
    set -euo pipefail
    UNIT=dakota-btrfs-compression.service
    if [ ! -t 0 ]; then
        echo "Interactive terminal required" >&2
        exit 1
    fi

    parse_compress_opt() {
        local current="$1"
        local list="$2"
        local opt
        local -a opts=()
        if [ -z "$list" ]; then
            printf '%s\n' "$current"
            return 0
        fi
        IFS=',' read -ra opts <<< "$list"
        for opt in "${opts[@]}"; do
            case "$opt" in
                compress=no|compress=none|compress-force=no|compress-force=none)
                    current=""
                    ;;
                compress|compress=*|compress-force|compress-force=*)
                    current="$opt"
                    ;;
            esac
        done
        printf '%s\n' "$current"
    }

    MOUNT_OPTS=$(findmnt --noheadings --first-only --output OPTIONS --mountpoint /var --types btrfs 2>/dev/null || true)
    ACTIVE_COMPRESS=$(parse_compress_opt "" "$MOUNT_OPTS")

    CMDLINE_COMPRESS=""
    if [ -r /proc/cmdline ]; then
        CMDLINE_ARGS=()
        read -r -a CMDLINE_ARGS < /proc/cmdline || true
        for arg in "${CMDLINE_ARGS[@]}"; do
            arg="${arg#\"}"
            arg="${arg%\"}"
            case "$arg" in
                rootflags=*)
                    val="${arg#rootflags=}"
                    val="${val#\"}"
                    val="${val%\"}"
                    CMDLINE_COMPRESS=$(parse_compress_opt "$CMDLINE_COMPRESS" "$val")
                    ;;
            esac
        done
    fi

    if [ -n "$MOUNT_OPTS" ] && [ -n "$CMDLINE_COMPRESS" ]; then
        echo "Btrfs compression is already enabled via kernel parameters ($CMDLINE_COMPRESS)."
        if systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then
            echo "$UNIT is also enabled, which is redundant."
            gum confirm "Disable the redundant service?" || exit 0
            sudo systemctl disable "$UNIT"
            gum style --foreground 245 "Service disabled. Compression stays enabled via kernel parameters."
        else
            echo "It is managed by your boot kernel parameters, not this toggle."
        fi
        exit 0
    fi

    if systemctl is-enabled --quiet "$UNIT" 2>/dev/null; then
        echo "Btrfs compression is enabled."
        gum confirm "Disable it?" || exit 0
        sudo systemctl disable "$UNIT"
        gum style --foreground 245 "Disabled. New writes stay compressed until the next reboot; compressed files remain readable."
    else
        if [ -z "$MOUNT_OPTS" ]; then
            echo "The root filesystem is not Btrfs, so compression is not available." >&2
            exit 1
        fi
        if [ -n "$ACTIVE_COMPRESS" ]; then
            if systemctl is-active --quiet "$UNIT" 2>/dev/null; then
                echo "Btrfs compression is disabled for future boots (still active as $ACTIVE_COMPRESS until the next reboot)."
            else
                echo "Btrfs compression is already active ($ACTIVE_COMPRESS), configured outside this toggle."
                exit 0
            fi
        else
            echo "Btrfs compression is disabled."
        fi
        echo "Enabling compresses eligible new writes with zstd. Existing files are not rewritten."
        echo "Known issue: compressed system files make false fs-verity \"FILE CORRUPTED\" kernel"
        echo "messages more frequent: https://github.com/projectbluefin/dakota/issues/1832"
        gum confirm "Enable it?" || exit 0
        sudo systemctl enable --now "$UNIT"
        gum style --foreground 82 "✓ Enabled. Eligible new writes are now compressed with zstd."
    fi

# Seal TPM disk unlock to the current boot state, after firmware or Secure Boot changes
[group('System')]
reseal-tpm-unlock:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -x /usr/libexec/dakota-secure-boot ]; then
        echo "This Dakota image is not signed for Secure Boot." >&2
        exit 1
    fi
    sudo /usr/libexec/dakota-secure-boot reseal

# Mount a drive persistently using a systemd.mount unit
[group('System')]
mount-drive:
    #!/usr/bin/env bash
    set -e
    echo "This creates a systemd .mount unit in /etc/systemd/system/"
    echo "which survives upgrades. GNOME Disks cannot write /etc/fstab on Dakota."
    echo ""

    DEVICE=$(gum input --placeholder "/dev/nvme1n1p1 or UUID=xxxx-xxxx")
    [[ -z "$DEVICE" ]] && echo "No device entered." && exit 1

    MOUNTPOINT=$(gum input --placeholder "/mnt/data")
    [[ -z "$MOUNTPOINT" ]] && echo "No mountpoint entered." && exit 1

    FSTYPE=$(gum choose --header="Filesystem type?" "auto" "ext4" "btrfs" "xfs" "vfat" "ntfs")

    # systemd unit name is derived from mount point (/ → -, leading - dropped)
    UNIT_NAME="$(systemd-escape --path --suffix=mount "$MOUNTPOINT")"

    sudo mkdir -p "$MOUNTPOINT"
    sudo tee "/etc/systemd/system/${UNIT_NAME}" > /dev/null <<EOF
    [Unit]
    Description=Mount $DEVICE at $MOUNTPOINT

    [Mount]
    What=$DEVICE
    Where=$MOUNTPOINT
    Type=$FSTYPE
    Options=defaults

    [Install]
    WantedBy=multi-user.target
    EOF

    sudo systemctl daemon-reload
    sudo systemctl enable --now "$UNIT_NAME"
    echo "Mounted $DEVICE at $MOUNTPOINT and enabled on boot."
