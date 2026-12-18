# vim: set ft=make :
# These are convenience shortcuts, they should not be specific to a desktop, aimed to be rather generic things for both Aurora and Bluefin

# Boot into this device's BIOS/UEFI screen
bios:
    #!/usr/bin/bash
    if [ ! -d /sys/firmware/efi ]; then
      echo "Rebooting to legacy BIOS from OS is not supported."
      exit 1
    fi

    if gum confirm "Reboot into BIOS?" ; then
      systemctl reboot --firmware-setup
    fi

# Show BIOS info
bios-info:
    #!/usr/bin/bash
    sudo bash <<'EOF'
    echo "Manufacturer: $(dmidecode -s baseboard-manufacturer)"
    echo "Product Name: $(dmidecode -s baseboard-product-name)"
    echo "Version: $(dmidecode -s bios-version)"
    echo "Release Date: $(dmidecode -s bios-release-date)"
    EOF

clean-system:
    #!/usr/bin/bash
    if gum confirm "Prune all Podman images and volumes?"; then
        podman image prune -af
        podman volume prune -f
    fi

    if command -v docker >/dev/null 2>&1; then
      if gum confirm "Prune all Docker images and volumes?"; then
        docker image prune -af
        docker volume prune -f
      fi
    fi

    flatpak uninstall --unused
    if [ -x /home/linuxbrew/.linuxbrew/bin/brew ]; then
        brew autoremove
        brew cleanup
    fi

# Show all messages from this boot
logs-this-boot:
    sudo journalctl --no-hostname -b 0

# Show all messages from last boot
logs-last-boot:
    sudo journalctl --no-hostname -b -1

# Toggle display of the user-motd in terminal
toggle-user-motd:
    #!/usr/bin/bash
    if [ -e "${HOME}/.config/no-show-user-motd" ] ; then
      if gum confirm "Would you like to enable the MOTD?" ; then
        rm -f "${HOME}/.config/no-show-user-motd"
        gum style --foreground 82 "✓ MOTD will now be shown on login."
        exit 0
      fi
    fi
    if gum confirm "Would you like to disable the MOTD?" ; then
      mkdir -p "${HOME}/.config"
      touch "${HOME}/.config/no-show-user-motd"
      gum style --foreground 245 "MOTD hidden. Run 'ujust toggle-user-motd' to bring it back."
      exit 0
    fi

# Toggle switching between Gaming Mode and the desktop without a password
toggle-session-switch:
    #!/usr/bin/bash
    RULE=/etc/polkit-1/rules.d/50-dakota-session-switch.rules
    if [ ! -x /usr/libexec/dakota-session-switch ]; then
      echo "Session switching is only part of the gaming images." >&2
      exit 1
    fi
    if [ ! -t 0 ]; then
      echo "Interactive terminal required" >&2
      exit 1
    fi
    if sudo test -e "$RULE" ; then
      if gum confirm "Passwordless session switching is on. Turn it off?" ; then
        sudo rm -f "$RULE"
        gum style --foreground 245 "Off. Switching between Gaming Mode and the desktop now stops at the login screen."
      fi
      exit 0
    fi
    gum style --foreground 214 \
      "When this is on, Switch to Desktop in Steam and Return to Gaming Mode on the" \
      "desktop move between the two sessions without asking for your password." \
      "Anyone using this computer while it is in Gaming Mode can then reach your" \
      "desktop. Your keyring stays locked until you enter your password." \
      "The first login after a boot still asks for your password."
    if gum confirm "Turn on passwordless session switching?" ; then
      printf '%s\n' \
        '// Written by `ujust toggle-session-switch`. Remove this file to turn' \
        '// passwordless session switching off.' \
        'polkit.addRule(function(action, subject) {' \
        '    if (action.id == "io.projectbluefin.dakota.session-switch" &&' \
        '        subject.local && subject.active) {' \
        '        return polkit.Result.YES;' \
        '    }' \
        '});' | sudo install -m 0644 /dev/stdin "$RULE"
      gum style --foreground 82 "✓ On. Run 'ujust toggle-session-switch' again to turn it off."
    fi

# Deprecated alias for ujust report.
device-info:
    #!/usr/bin/bash
    echo ""
    echo "⚠️  'ujust device-info' has been renamed to 'ujust report'."
    echo "    Running 'ujust report' now..."
    echo ""
    ujust report

# Open the Dakota issue tracker in your browser.
# Usage: ujust file-issue
file-issue:
    #!/usr/bin/bash
    TEMPLATE=$(gum choose "Bug report" "Feature request" "Help this project") || exit 0
    URL=""
    case "$TEMPLATE" in
        Bug*)     URL="https://github.com/projectbluefin/dakota/issues/new?template=bug-report.yml" ;;
        Feature*) URL="https://github.com/projectbluefin/dakota/issues/new?template=feature-request.yml" ;;
        Help*)    URL="https://github.com/projectbluefin/dakota/issues/new?template=help-this-project.yml" ;;
        *)        exit 0 ;;
    esac
    echo "Opening: $URL"
    xdg-open "$URL" 2>/dev/null || echo "Could not open browser. Visit: $URL"

# Confirm you also experience an issue ("me too" with system context).
# Usage: ujust confirm 531
confirm issue_number:
    #!/usr/bin/bash
    set -euo pipefail

    ISSUE={{ quote(issue_number) }}
    if [[ ! "$ISSUE" =~ ^[1-9][0-9]*$ ]]; then
        echo "Error: issue_number must be a positive integer" >&2
        exit 2
    fi
    REPO="projectbluefin/dakota"

    echo "📋 Confirming you also experience issue #${ISSUE}..."
    echo ""

    # Collect lightweight system fingerprint
    BOOTC_JSON=$(sudo bootc status --json 2>/dev/null || echo '{}')
    BOOTED_IMAGE=$(echo "$BOOTC_JSON" | jq -r '.status.booted.image.image.image // "unknown"')
    BOOTED_DIGEST=$(echo "$BOOTC_JSON" | jq -r '.status.booted.imageDigest // "unknown"')
    KERNEL_VER=$(uname -r)
    ARCH=$(uname -m)
    FAILED_UNITS=$(systemctl list-units --state=failed --no-legend --plain 2>/dev/null \
                   | awk '{print $1}' | head -10 || echo "")

    if [[ -r /etc/machine-id ]]; then
        HOST_ID=$(printf 'ujust-confirm:%s' "$(cat /etc/machine-id)" | sha256sum | cut -c1-8)
    else
        HOST_ID="unknown"
    fi

    # Build the comment
    COMMENT=$(cat <<EOF
    ### ✋ I also experience this issue

    | Field | Value |
    |-------|-------|
    | Image | \`${BOOTED_IMAGE}\` |
    | Digest | \`${BOOTED_DIGEST}\` |
    | Kernel | \`${KERNEL_VER}\` |
    | Arch | \`${ARCH}\` |
    | Device ID | \`${HOST_ID}\` |
    EOF
    )
    if [[ -n "$FAILED_UNITS" ]]; then
        COMMENT+=$(cat <<EOF

    **Failed units:** $(echo "$FAILED_UNITS" | tr '\n' ',' | sed 's/,$//')

    EOF
    )
    fi
    COMMENT+=$(cat <<EOF

    _Submitted via \`ujust confirm ${ISSUE}\`_

    EOF
    )

    # Show user what will be posted
    echo "$COMMENT"
    echo ""

    if ! gum confirm "Post this as a comment on issue #${ISSUE}?"; then
        echo "Cancelled."
        exit 0
    fi

    if gh auth status --active &>/dev/null; then
        gh issue comment "$ISSUE" --repo "$REPO" --body "$COMMENT"
        echo ""
        echo "✅ Confirmation posted on issue #${ISSUE}"
    else
        echo ""
        if command -v wl-copy &>/dev/null; then
            printf '%s' "$COMMENT" | wl-copy
            echo "📋 Copied to clipboard! Paste it as a comment on:"
        else
            echo "📋 Copy the text above and paste it as a comment on:"
        fi
        echo "  https://github.com/${REPO}/issues/${ISSUE}"
        echo ""
        echo "Or authenticate gh first: gh auth login"
    fi

# Verify that a fix works on your hardware after upgrading.
# Usage: ujust verify 531
verify issue_number:
    #!/usr/bin/bash
    set -euo pipefail

    ISSUE={{ quote(issue_number) }}
    if [[ ! "$ISSUE" =~ ^[1-9][0-9]*$ ]]; then
        echo "Error: issue_number must be a positive integer" >&2
        exit 2
    fi
    REPO="projectbluefin/dakota"

    echo "🔍 Verifying fix for issue #${ISSUE}..."
    echo ""

    # Fetch issue context if gh is available
    ISSUE_TITLE=""
    VERIFY_STEPS=""
    if gh auth status --active &>/dev/null; then
        ISSUE_TITLE=$(gh issue view "$ISSUE" --repo "$REPO" --json title --jq '.title' 2>/dev/null || echo "")
        ISSUE_BODY=$(gh issue view "$ISSUE" --repo "$REPO" --json body --jq '.body' 2>/dev/null || echo "")
        # Extract verify-steps block (between ```verify and ```)
        VERIFY_STEPS=$(echo "$ISSUE_BODY" | sed -n '/^```verify/,/^```/p' | sed '1d;$d' || echo "")
    fi

    if [[ -n "$ISSUE_TITLE" ]]; then
        echo "Issue: #${ISSUE} — ${ISSUE_TITLE}"
        echo ""
    fi

    if [[ -n "$VERIFY_STEPS" ]]; then
        echo "── Verification steps from maintainer ──"
        echo "$VERIFY_STEPS"
        echo "─────────────────────────────────────────"
        echo ""
        echo "Please check the steps above on your system."
        echo ""
    else
        echo "No specific verify-steps found in the issue."
        echo "Check whether the bug you experienced is still present after upgrading."
        echo ""
    fi

    # Ask user for their verdict
    VERDICT=$(gum choose "✅ Fixed — bug is gone" "❌ Still broken" "⚠️ Different behavior" "ℹ️ Cannot confirm (did not have the bug)")

    case "$VERDICT" in
        *Fixed*) RESULT="fixed" ; EMOJI="✅" ;;
        *broken*) RESULT="still-broken" ; EMOJI="❌" ;;
        *Different*) RESULT="different" ; EMOJI="⚠️" ;;
        *) RESULT="cannot-confirm" ; EMOJI="ℹ️" ;;
    esac

    # Collect system context
    BOOTC_JSON=$(sudo bootc status --json 2>/dev/null || echo '{}')
    BOOTED_IMAGE=$(echo "$BOOTC_JSON" | jq -r '.status.booted.image.image.image // "unknown"')
    BOOTED_DIGEST=$(echo "$BOOTC_JSON" | jq -r '.status.booted.imageDigest // "unknown"')
    KERNEL_VER=$(uname -r)
    ARCH=$(uname -m)

    if [[ -r /etc/machine-id ]]; then
        HOST_ID=$(printf 'ujust-verify:%s' "$(cat /etc/machine-id)" | sha256sum | cut -c1-8)
    else
        HOST_ID="unknown"
    fi

    # Optional: collect relevant journal if user wants
    JOURNAL_SNIPPET=""
    if [[ "$RESULT" == "still-broken" || "$RESULT" == "different" ]]; then
        if gum confirm "Include recent journal logs for debugging? (last 50 lines of relevant services)" --default=false; then
            JOURNAL_SNIPPET=$(journalctl --no-pager -b -n 50 --priority=err..emerg 2>/dev/null \
                | sed -E 's|/home/[^/[:space:]]+/|/home/<redacted>/|g' \
                | sed -E 's/[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/<ip>/g' || echo "")
        fi
    fi

    # Build the verification comment
    COMMENT=$(cat <<EOF
    ### ${EMOJI} Verification: **${RESULT}**

    | Field | Value |
    |-------|-------|
    | Image | \`${BOOTED_IMAGE}\` |
    | Digest | \`${BOOTED_DIGEST}\` |
    | Kernel | \`${KERNEL_VER}\` |
    | Arch | \`${ARCH}\` |
    | Device ID | \`${HOST_ID}\` |
    EOF
    )
    if [[ -n "$JOURNAL_SNIPPET" ]]; then
        printf -v JOURNAL_BLOCK '\n\n<details><summary>Journal (errors, last 50 lines)</summary>\n\n```\n%s\n```\n</details>\n' "$JOURNAL_SNIPPET"
        COMMENT+="$JOURNAL_BLOCK"
    fi
    COMMENT+=$(cat <<EOF

    _Submitted via \`ujust verify ${ISSUE}\`_

    EOF
    )

    # Show user what will be posted
    echo ""
    echo "$COMMENT"
    echo ""

    if ! gum confirm "Post this verification on issue #${ISSUE}?"; then
        echo "Cancelled. You can paste the text above manually."
        exit 0
    fi

    if gh auth status --active &>/dev/null; then
        gh issue comment "$ISSUE" --repo "$REPO" --body "$COMMENT"
        echo ""
        echo "✅ Verification posted on issue #${ISSUE}"
        echo ""
        echo "Thank you for helping confirm whether this fix works!"
    else
        echo ""
        if command -v wl-copy &>/dev/null; then
            printf '%s' "$COMMENT" | wl-copy
            echo "📋 Copied to clipboard! Paste it as a comment on:"
        else
            echo "📋 Copy the text above and paste it as a comment on:"
        fi
        echo "  https://github.com/${REPO}/issues/${ISSUE}"
        echo ""
        echo "Or authenticate gh first: gh auth login"
    fi

# Run a one minute system benchmark
[group('System')]
benchmark:
    #!/usr/bin/env bash
    if ! command -v "stress-ng" ; then
        if gum confirm "Stress does not seem to be on your path, do you wish to install it?" ; then
            set -eu
            brew install stress-ng
            brew link stress-ng
            set +eu
        else
            exit 0
        fi
    fi

    echo "Running a 1 minute benchmark ..."
    trap popd EXIT
    pushd "$(mktemp -d)"
    stress-ng --matrix 0 -t 1m --times
