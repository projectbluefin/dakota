# Only the local migration and catalog targets use counted Type 1 boots.
# systemd-bless-boot-generator pulls in the assessment for counted entries.
kind: manual
build-depends:
- core/sandbox-tools.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    units="%{install-root}/usr/lib/systemd/system"
    mkdir -p "%{install-root}/etc/kernel" "$units/boot.mount.d" "$units/boot-complete.target.d"
    printf '2\n' > "%{install-root}/etc/kernel/tries"
    cat > "$units/boot.mount.d/10-trials.conf" <<'EOF'
    [Mount]
    Options=fmask=0177,dmask=0077,rw,nodev,nosuid,noexec,nosymfollow,dirsync
    EOF
    cat > "$units/boot-complete.target.d/10-display.conf" <<'EOF'
    [Unit]
    Requires=display-manager.service
    After=display-manager.service
    EOF
