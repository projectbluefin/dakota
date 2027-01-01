# Full NVIDIA Container Toolkit runtime (nvidia-ctk, nvidia-cdi-hook,
# nvidia-container-runtime, nvidia-container-runtime-hook,
# nvidia-container-cli, libnvidia-container) for Podman/Docker GPU passthrough.
# Host units, presets, udev rules, and /etc config live in
# sysext/nvidia-container-host.bst.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): NVIDIA Container Toolkit requires x86_64
build-depends:
  (>):
  - freedesktop-sdk.bst:components/findutils.bst
  - bluefin-nvidia/nvidia-container-toolkit.bst
variables:
  extension: nvidia-container
  extension-version: '1.20.3.1'
config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      usr='%{install-root}/usr'
      licenses="$usr/share/licenses/%{extension}"
      mkdir -p "$usr/bin" "$licenses" '%{install-root}%{libdir}'
      cd /usr
      install -Dm755 -t "$usr/bin" bin/nvidia-ctk bin/nvidia-cdi-hook \
        bin/nvidia-container-runtime bin/nvidia-container-runtime-hook \
        bin/nvidia-container-cli
      cp -a lib/x86_64-linux-gnu/libnvidia-container.so.1* \
        lib/x86_64-linux-gnu/libnvidia-container-go.so.1* \
        '%{install-root}%{libdir}/'
      for name in nvidia-container-toolkit libnvidia-container; do
        cp -a "share/licenses/$name" "$licenses/"
      done
      find '%{install-root}' -type d -exec chmod 0755 {} +
      chmod -R u=rwX,go=rX "$usr"
