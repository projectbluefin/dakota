kind: manual
description: |
  Keep two of bootc's upstream units disabled. `make install-all` in
  gnomeos-deps/bootc.bst ships both with an [Install] section, and Dakota's
  presets have no catch-all `disable *`, so preset-all would enable them:

  - bootc-fetch-apply-updates.timer: needs /run/ostree-booted, which a
    composefs boot never creates, so it can never fire. uupd.timer applies
    image updates on Dakota; an enabled second updater only misleads.
  - bootc-publish-rhsm-facts.service: publishes facts to Red Hat
    Subscription Manager, which Dakota doesn't ship (it is skipped on
    ConditionPathExists=/etc/rhsm/facts).

  Both units stay installed, so `systemctl enable` still works for anyone
  who wants them.

build-depends:
- core/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -Dm644 /dev/null "%{install-root}%{indep-libdir}/systemd/system-preset/80-bootc.preset"
    cat > "%{install-root}%{indep-libdir}/systemd/system-preset/80-bootc.preset" <<'PRESET'
    disable bootc-fetch-apply-updates.timer
    disable bootc-publish-rhsm-facts.service
    PRESET
