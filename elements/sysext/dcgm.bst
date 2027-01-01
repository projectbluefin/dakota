# DCGM 4.8.0 core from the NVIDIA CUDA repository (ubuntu2604/x86_64). Its
# lshw runtime dependency is built separately in sysext/lshw.bst so DCGM bumps
# do not stage GCC/Make. The service unit stays in the artifact as reference
# for files/nvidia-dgx/nvidia-dcgm.service.
kind: manual
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/libarchive.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:bootstrap/binutils.bst
sources:
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/dcgmi_4.8.0-2_amd64.deb
  ref: 2169dbac4c5049c6d7973ca097a9e24964937fbf87b68bdccf0a922e54c98139
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/libdcgm_4.8.0-2_amd64.deb
  ref: 644266081560cdc6a010a12f3fd82bfa1553849c0bf7e6b337bc4c7e1e7ef1e4
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/nv-hostengine_4.8.0-2_amd64.deb
  ref: 4c1f4514d31c7a410214885b7218fec1ac59bc412450d5c97fc051d86ac6bd31
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-config_4.8.0-2_amd64.deb
  ref: d5ee6065b831e03f2f0b39344cf8ab3968bddbc5713e9778215f0d0c9783b7fa
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-diag_4.8.0-2_amd64.deb
  ref: eac553f645118d8f6ea5a805d994356fe189788df90725b012a833f50de7e9b6
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-health_4.8.0-2_amd64.deb
  ref: 6c7f0050b4301f89d148cea7c8fa9c304f22bde22cad74164ae84e1ee261ee40
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-introspect_4.8.0-2_amd64.deb
  ref: e9235a1d6cab177eb6efe965f5dc80609a8137508705b7120787fb135b505efa
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-nvswitch_4.8.0-2_amd64.deb
  ref: 7510ccf2290e0abe4307616fff63627475a74fa402b60e912da4da6ffe05fc92
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-policy_4.8.0-2_amd64.deb
  ref: 924d2fd6b46ecf8409fce3dad30c1ca1517ca93ff1f0ec4b06acce4adb1efba9
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-module-sysmon_4.8.0-2_amd64.deb
  ref: 8c1e4859b7ae4a93e9c06e6af89e33f15e86c3a32f1084951467e098c4e8430a
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-python3_4.8.0-2_amd64.deb
  ref: 8f49c8dd7ee719896b87b65b81f078ec13795339413c2a9c2c3bf1b7326dae78
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-dcgmproftesterkernels_4.8.0-2_amd64.deb
  ref: c7f2a4c2f48a13d6f85ce096e326c3b0b3f098d0db1dd5aa01556398f4e3404b
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/datacenter-gpu-manager-4-cuda13_4.8.0-2_amd64.deb
  ref: 0f91fa8710f09f90612e02b7955486e1485d58dfef031edede45a79a275d5d95
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    lic="$root/usr/share/licenses/dcgm"
    for deb in *.deb; do
      pkg=${deb%%_*}
      dir="unpack/$pkg"
      mkdir -p "$dir/root"
      bsdtar -xf "$deb" -C "$dir"
      bsdtar -xf "$dir/data.tar.zst" -C "$dir/root"
      for path in usr/bin usr/lib/x86_64-linux-gnu usr/libexec/datacenter-gpu-manager-4 \
          usr/share/datacenter-gpu-manager-4 usr/lib/systemd/system; do
        if [ -e "$dir/root/$path" ]; then
          mkdir -p "$root/$path"
          cp -a "$dir/root/$path/." "$root/$path/"
        fi
      done
    done
    install -Dm644 unpack/libdcgm/root/usr/share/doc/datacenter-gpu-manager-4/LICENSE \
      "$lic/datacenter-gpu-manager-4/LICENSE"
    install -Dm644 unpack/libdcgm/root/usr/share/doc/datacenter-gpu-manager-4/third-party-notices.txt \
      "$lic/datacenter-gpu-manager-4/third-party-notices.txt"
    for f in unpack/*/root/usr/share/doc/*/copyright; do
      [ -f "$f" ] || continue
      pkg=$(basename "$(dirname "$f")")
      install -Dm644 "$f" "$lic/$pkg/copyright"
    done
    find "$root/usr/bin" "$root/usr/lib/x86_64-linux-gnu" "$root/usr/libexec/datacenter-gpu-manager-4" \
      -type f -print0 \
      | xargs -0 -r -P "%{max-jobs}" -n 8 sh -c '
          for f; do
            if [ "$(od -An -N4 -tx1 "$f" | tr -d " \n")" = 7f454c46 ]; then
              strip --strip-unneeded "$f" || true
            fi
          done
        ' _
    chmod -R u=rwX,go=rX "$root/usr"
