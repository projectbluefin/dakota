kind: manual

# Private home directories for new users: shadow leaves HOME_MODE commented
# out, so useradd falls back to UMASK 022 and creates them as 0755.
# Edits shadow's stock login.defs; the last command fails if the edit stops
# matching. Drop once freedesktop-sdk or gnome-build-meta set HOME_MODE.

public:
  bst:
    overlap-whitelist:
    - /etc/login.defs

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

depends:
- freedesktop-sdk.bst:components/shadow.bst

variables:
  strip-binaries: ""

config:
  install-commands:
  - |
    install -Dm644 /etc/login.defs "%{install-root}%{sysconfdir}/login.defs"
    sed -i 's/^#\{0,1\}HOME_MODE[[:space:]].*/HOME_MODE\t0700/' "%{install-root}%{sysconfdir}/login.defs"
    test "$(sed -n '/^HOME_MODE/p' "%{install-root}%{sysconfdir}/login.defs")" = "$(printf 'HOME_MODE\t0700')"
