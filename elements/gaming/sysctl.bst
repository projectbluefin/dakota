# Kernel settings Proton games expect, applied at boot instead of by a
# per-game daemon. SteamOS and Bazzite ship the same two values.
#
# kernel.split_lock_mitigate: the default (1) throttles any process that
# takes a split lock to a crawl. Some Windows games do so constantly and
# stutter badly under Proton; 0 keeps the warning and drops the penalty.
#
# vm.max_map_count: the kernel default (65530) is too low for games that
# create very many memory mappings; they crash or fail to start. This is
# the SteamOS value (INT_MAX - 5).
kind: manual

build-depends:
- core/sandbox-tools.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -d "%{install-root}/usr/lib/sysctl.d"
    cat > "%{install-root}/usr/lib/sysctl.d/60-gaming.conf" <<'EOF'
    kernel.split_lock_mitigate = 0
    vm.max_map_count = 2147483642
    EOF
