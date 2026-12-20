# Only stage public files from the local test build. DDIs belong on the
# download server, not in either OS or a signing element.
kind: manual
(?):
- sysext_test == 'off':
    (!): The disposable catalog requires -o sysext_test standard or ogc
sources:
- kind: local
  path: files/sysext-catalog/compose.py
- kind: local
  path: files/sysext-catalog/catalog.py
- kind: local
  path: files/sysext-catalog/entries.json
- kind: local
  path: .build-sysext/pins.json
- kind: local
  path: .build-sysext/endpoint
- kind: local
  path: .build-sysext/arch
- kind: local
  path: .build-sysext/catalog.crt
- kind: local
  path: .build-sysext/import-pubring.gpg
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/python3.bst
variables:
  (@): include/sysext-variables.yml
  strip-binaries: ''
config:
  install-commands:
  - |
    test "$(cat arch)" = "%{arch}"
    test -s catalog.crt && test -s import-pubring.gpg || exit 1
    python3 -B compose.py --host-level '%{sysext-level}' pins.json "$(cat endpoint)" metadata
    cp -R metadata/usr "%{install-root}/"
    install -Dm644 catalog.crt "%{install-root}/usr/lib/verity.d/dakota-catalog-test.crt"
    install -Dm644 import-pubring.gpg "%{install-root}/etc/systemd/import-pubring.gpg"
