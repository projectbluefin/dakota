# Disable the legacy RFC 1179 LPD print socket (TCP *:515). Dakota's
# system-preset directory has no catch-all `disable *`, so cups-lpd.socket
# from freedesktop-sdk's cups-daemon would otherwise be enabled by default
# on first boot. Standard IPP/mDNS printing (cups.socket, cups.path,
# cups.service) remains enabled.
kind: manual

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -Dm644 /dev/null "%{install-root}%{indep-libdir}/systemd/system-preset/80-cups-lpd.preset"
    cat > "%{install-root}%{indep-libdir}/systemd/system-preset/80-cups-lpd.preset" <<'EOF'
    disable cups-lpd.socket
    EOF
