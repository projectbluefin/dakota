# Only OS integration files and public verification material. Neither the
# signing workspace nor any raw image is a source of this element.
kind: manual
(?):
- not sysext_graphics and (not sysext_experimental or sysext_bootstrap):
    (!): Select a graphics VM or an experimental modular host
- sysext_experimental:
    sources:
      (>):
      - kind: local
        path: files/sysext-catalog/manifest.py
      - kind: local
        path: files/sysext-catalog/compose.py
      - kind: local
        path: files/sysext-catalog/catalog.py
      - kind: local
        path: .build-sysext-experimental/graphics/graphics.json
      - kind: local
        path: .build-sysext-experimental/graphics/endpoint
      - kind: local
        path: .build-sysext-experimental/graphics/web/SHA256SUMS
      - kind: local
        path: .build-sysext-experimental/graphics/web/SHA256SUMS.gpg
    build-depends:
      (>):
      - freedesktop-sdk.bst:components/gnupg.bst
      - sysext/trust.bst
    variables:
      cert: usr/lib/verity.d/dakota-deployment-images.crt
      endpoint-arg: endpoint
    config:
      install-commands:
        (<):
        - python3 -B manifest.py graphics graphics.json /etc/systemd/import-pubring.gpg
        - cp /%{cert} graphics.crt
- sysext_graphics:
    sources:
      (>):
      - kind: local
        path: .build-sysext-boot/graphics.json
      - kind: local
        path: .build-sysext-boot/graphics.crt
      - kind: local
        path: .build-sysext-boot/graphics.gpg
    config:
      install-commands:
        (>):
        - install -Dm644 graphics.gpg '%{install-root}/graphics.gpg'
        - install -Dm644 graphics.crt '%{install-root}/host/%{cert}'
- sysext_test == 'standard':
    variables:
      kernel-choice: standard
    sources:
      (>):
      - kind: local
        path: .build-sysext-graphics/standard/host
        directory: host
      - kind: local
        path: .build-sysext-graphics/standard/boot
        directory: boot
- sysext_test == 'ogc':
    variables:
      kernel-choice: ogc
    sources:
      (>):
      - kind: local
        path: .build-sysext-graphics/ogc/host
        directory: host
      - kind: local
        path: .build-sysext-graphics/ogc/boot
        directory: boot
sources:
- kind: local
  path: files/sysext-catalog/graphics_profile.py
- kind: local
  path: files/sysext-catalog/export_graphics.py
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/cpio.bst
variables:
  strip-binaries: ''
  cert: usr/lib/verity.d/dakota-graphics-vm.crt
  endpoint-arg: ''
config:
  install-commands:
  - |
    python3 -B graphics_profile.py '%{kernel-choice}' %{endpoint-arg} > graphics.toml
    cp -a host boot '%{install-root}/'
    install -Dm644 graphics.toml '%{install-root}/host/usr/lib/bootc/boot-images.d/graphics.toml'
    cert='%{cert}'
    # After bootc authenticates the images but before switching root, make
    # the selected module and service configuration available under /run.
    dropin=usr/lib/systemd/system/bootc-root-setup.service.d/20-graphics.conf
    install -Dm644 graphics.conf initrd/usr/lib/dakota-graphics.conf
    install -Dm644 graphics.crt "initrd/$cert"
    mkdir -p "initrd/$(dirname "$dropin")"
    printf '%s\n' '[Service]' 'ExecStartPost=/usr/bin/systemd-tmpfiles --create /usr/lib/dakota-graphics.conf' > "initrd/$dropin"
    (
      cd initrd
      set -- usr/lib/verity.d "$cert" usr/lib/dakota-graphics.conf "$(dirname "$dropin")" "$dropin"
      touch -d @0 "$@"
      printf '%s\n' "$@" | cpio -o -H newc --reproducible --owner=0:0 > '%{install-root}/graphics.cpio'
    )
