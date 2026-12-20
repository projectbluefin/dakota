# Public verification material only. Do not stage a directory of signing inputs.
kind: manual
(?):
- not sysext_experimental:
    (!): Experimental trust is not available to production or disposable images
- not sysext_bootstrap:
    config:
      install-commands:
        (>):
        - install -Dm644 dakota-sysext.crt '%{install-root}/usr/lib/verity.d/dakota-sysext.crt'
sources:
- kind: local
  path: files/sysext-trust/SHA256SUMS
- kind: local
  path: files/sysext-trust/dakota-sysext.crt
- kind: local
  path: files/sysext-trust/dakota-deployment-images.crt
- kind: local
  path: files/sysext-trust/dakota-update-metadata.asc
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/gnupg.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -eu
    sha256sum --check --strict SHA256SUMS
    gpg --no-options --batch --dearmor < dakota-update-metadata.asc > import-pubring.gpg
    install -Dm644 import-pubring.gpg '%{install-root}/etc/systemd/import-pubring.gpg'
    install -Dm644 dakota-deployment-images.crt '%{install-root}/usr/lib/verity.d/dakota-deployment-images.crt'
