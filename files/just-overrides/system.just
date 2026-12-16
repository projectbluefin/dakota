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
    if [[ "${BOOTED_REF}" =~ ^${REGISTRY}/(dakota(-nvidia)?(-gaming)?):(stable|testing|next)$ ]]; then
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
        CHOICE="$(gum choose --header="Choose a stream" \
            "stable: tested releases promoted from testing" \
            "testing: daily builds that feed stable" \
            "next: GNOME development builds, expect breakage")" || exit 0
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

# Show current kernel parameters and explain how to add persistent ones
[group('System')]
kargs:
    #!/usr/bin/env bash
    echo "=== Current kernel parameters ==="
    tr ' ' '\n' < /proc/cmdline
    echo ""
    echo "=== Adding persistent kernel parameters ==="
    echo "Dakota uses bootc with composefs — /usr is read-only so you cannot"
    echo "write to /usr/lib/bootc/kargs.d/ at runtime."
    echo ""
    echo "Options:"
    echo "  1. For a one-time test (lost on next upgrade):"
    echo "     Edit the current BLS entry in /boot/loader/entries/ and add"
    echo "     your parameter to the 'options' line, then reboot."
    echo ""
    echo "  2. For persistent kargs across upgrades, create a local image layer"
    echo "     with a file at /usr/lib/bootc/kargs.d/99-custom.toml containing:"
    echo "     [kargs]"
    echo "     append = [\"your.karg=value\"]"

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
