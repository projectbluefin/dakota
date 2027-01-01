# Fixed, OS-owned integration for the optional x86-64 Gaming payload. Never
# install the Steam update/branch helpers or their blanket pkexec policy.
kind: manual
sources:
- kind: local
  path: files/sysext-catalog/dakota-gaming.service
build-depends:
- core/sandbox-tools.bst
- gaming/inputplumber.bst
- gaming/session-integration.bst
- gaming/sysctl.bst
runtime-depends:
- gaming/libiio.bst
- freedesktop-sdk.bst:components/diffutils.bst
- freedesktop-sdk.bst:components/polkit.bst
- freedesktop-sdk.bst:components/systemd.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    usr='%{install-root}/usr'
    units="$usr/lib/systemd/system"
    private="$usr/lib/dakota-gaming"
    install -Dm644 dakota-gaming.service "$units/dakota-gaming.service"
    cd /usr
    cp -a --parents bin/inputplumber share/inputplumber libexec/dakota-session-switch \
      share/polkit-1/actions/io.projectbluefin.dakota.session-switch.policy \
      share/polkit-1/actions/org.shadowblip.InputPlumber.policy \
      share/polkit-1/rules.d/org.shadowblip.InputPlumber.rules \
      share/dbus-1/system.d/org.shadowblip.InputPlumber.conf \
      lib/udev/hwdb.d/59-inputplumber.hwdb lib/udev/hwdb.d/60-inputplumber-autostart.hwdb \
      lib/systemd/system/inputplumber.service lib/systemd/system/inputplumber-suspend.service "$usr/"

    # Only expose the native rules and sysctls in /run on an enabled boot.
    # Same-name Valve rules take precedence over steam-devices, not /etc.
    mkdir -p "$private"
    for file in lib/udev/rules.d/60-steam-input.rules lib/udev/rules.d/60-steam-vr.rules \
                lib/udev/rules.d/55-8bitdo-u2-controller.rules lib/udev/rules.d/60-inputplumber-uaccess.rules \
                lib/udev/rules.d/90-inputplumber-autostart.rules lib/udev/rules.d/99-inputplumber-device-setup.rules \
                lib/sysctl.d/60-gaming.conf; do
      install -m644 "$file" "$private/"
      printf 'L /run/%s - - - - /usr/lib/dakota-gaming/%s\n' "${file#lib/}" "${file##*/}" >> "$private/boot.conf"
    done
    install -m644 lib/modules-load.d/inputplumber-hrtimer.conf "$private/"
    mkdir -p "$units/multi-user.target.wants" "$units/sleep.target.wants"
    ln -s ../dakota-gaming.service ../inputplumber.service "$units/multi-user.target.wants/"
    ln -s ../inputplumber-suspend.service "$units/sleep.target.wants/"
    for service in inputplumber inputplumber-suspend; do
      mkdir -p "$units/$service.service.d"
      printf '%s\n' '[Unit]' 'After=dakota-gaming.service' 'ConditionPathExists=/run/dakota-gaming-ready' \
        > "$units/$service.service.d/50-dakota-gaming.conf"
    done
