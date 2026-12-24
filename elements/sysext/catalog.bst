# Only stage pins, endpoint and public verification material. Never DDIs.
kind: manual
(?):
- sysext_test == 'off':
    (!): The catalog requires -o sysext_test standard or ogc
- sysext_experimental:
    sources:
      (>):
      - kind: local
        path: files/sysext-catalog/manifest.py
      - kind: local
        path: .build-sysext-experimental/catalog/pins.json
      - kind: local
        path: .build-sysext-experimental/catalog/endpoint
      - kind: local
        path: .build-sysext-experimental/catalog/arch
      - kind: local
        path: .build-sysext-experimental/catalog/web/SHA256SUMS
      - kind: local
        path: .build-sysext-experimental/catalog/web/SHA256SUMS.gpg
    build-depends:
      (>):
      - freedesktop-sdk.bst:components/gnupg.bst
      - sysext/trust.bst
    config:
      install-commands:
        (<):
        - python3 -B manifest.py catalog pins.json /etc/systemd/import-pubring.gpg
- not sysext_experimental:
    sources:
      (>):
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
    config:
      install-commands:
        (>):
        - |
          test -s catalog.crt && test -s import-pubring.gpg || exit 1
          install -Dm644 catalog.crt "%{install-root}/usr/lib/verity.d/dakota-catalog-test.crt"
          install -Dm644 import-pubring.gpg "%{install-root}/etc/systemd/import-pubring.gpg"
sources:
- kind: local
  path: files/sysext-catalog/compose.py
- kind: local
  path: files/sysext-catalog/catalog.py
- kind: local
  path: files/sysext-catalog/entries.json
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
    python3 -B compose.py --host-level '%{sysext-level}' pins.json "$(cat endpoint)" metadata
    cp -R metadata/usr "%{install-root}/"
