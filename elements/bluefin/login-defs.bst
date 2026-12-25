kind: manual

# Dakota override of shadow-utils' /etc/login.defs so new home directories
# are private (0700).
#
# WHY:
# freedesktop-sdk's components/shadow.bst installs the stock login.defs, which
# leaves HOME_MODE commented out. useradd, which GNOME Settings and Initial
# Setup reach through accountsservice, then derives the mode from UMASK 022 and
# creates every home as 0755, readable by all other local users. Fedora, and so
# Bluefin Classic, ships HOME_MODE 0700.
#
# UMASK stays at 022: pam_umask reads it for every session, so changing it
# would affect all newly created files, not just home directories.
#
# OVERRIDE MECHANICS:
# Edits the staged stock file instead of carrying a copy, so the rest of
# login.defs keeps following shadow-utils. Depends on components/shadow.bst so
# this element stages after the stock file and wins the compose overlap, the
# same pattern as bluefin/oo7-passwd-pam.bst. The final check fails the build
# if a shadow bump changes the line and the edit stops matching.
#
# Only affects homes created after this ships; existing ones keep their mode.
#
# Exit condition: drop this element once freedesktop-sdk or gnome-build-meta
# ship a login.defs with HOME_MODE 0700.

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
