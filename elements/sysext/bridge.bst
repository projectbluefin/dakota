# The native editions that migrate to a modular image. After the first boot
# a one-shot unit switches to that image and the desktop offers a restart.
# All of it lives in /usr, so none of it reaches the modular image. Patched bootc hands the incoming
# catalog to the helper, which fetches the replacements for software this
# edition ships itself and selects NVIDIA graphics by hardware. No catalog
# or update hooks: without /usr/lib/dakota-catalog/catalog.json the helper
# only migrates.
kind: manual
(?):
- not sysext_bootstrap:
    (!): The migration helper is only for the native bootstrap editions
sources:
- kind: local
  path: files/sysext-catalog/catalog.py
- kind: local
  path: files/sysext-catalog/dakota-bridge-switch.service
- kind: local
  path: files/sysext-catalog/dakota-bridge-notify
- kind: local
  path: files/sysext-catalog/dakota-bridge-notify.path
- kind: local
  path: files/sysext-catalog/dakota-bridge-notify.service
- kind: local
  path: files/sysext-catalog/org.projectbluefin.dakota.Migration.desktop
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/grep.bst
variables:
  strip-binaries: ''
  # Each edition keeps its kernel: Gaming editions already run OGC.
  destination: dakota
  (?):
  - gaming == true:
      destination: dakota-ogc
config:
  install-commands:
  - |
    install -Dm755 catalog.py "%{install-root}/usr/libexec/dakota-catalog"
    units="%{install-root}/usr/lib/systemd/system"
    mkdir -p "$units/multi-user.target.wants"
    sed 's/@IMAGE@/%{destination}/' dakota-bridge-switch.service > "$units/dakota-bridge-switch.service"
    grep -q '/%{destination}:sysext-test$' "$units/dakota-bridge-switch.service"
    chmod 644 "$units/dakota-bridge-switch.service"
    ln -s ../dakota-bridge-switch.service "$units/multi-user.target.wants/"
    user="%{install-root}/usr/lib/systemd/user"
    install -Dm755 dakota-bridge-notify "%{install-root}/usr/libexec/dakota-bridge-notify"
    install -Dm644 -t "$user" dakota-bridge-notify.path dakota-bridge-notify.service
    mkdir -p "$user/graphical-session.target.wants"
    ln -s ../dakota-bridge-notify.path "$user/graphical-session.target.wants/"
    install -Dm644 -t "%{install-root}%{datadir}/applications" org.projectbluefin.dakota.Migration.desktop
