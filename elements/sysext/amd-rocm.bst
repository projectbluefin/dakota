# AMD ROCm Workstation sysext (lean host compute + container-first ML).
# Ships host tools (amd-ctk, amd-smi, amdgpu_top, headless lact,
# amd-rocm-status) and the minimal ROCm 7.2.4 HIP/HSA/OpenCL/HIPRTC runtime
# (rocm-device-libs, libamd_comgr, libhsa-runtime64, libamdhip64, libhiprtc,
# libhiprtc-builtins, libamdocl64, rocminfo, clinfo).
# sysext/rocm-llvm.bst is build-only and intentionally excluded from the DDI.
# Every host unit, polkit policy, udev rule, and /etc file belongs to
# sysext/amd-rocm-host.bst. libnuma comes from sysext/libnuma-host.bst.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): AMD ROCm Workstation requires x86_64
sources:
- kind: local
  path: files/amd-rocm
  directory: host-files
build-depends:
  (>):
  - freedesktop-sdk.bst:components/findutils.bst
  - sysext/amd-ctk.bst
  - sysext/amd-smi.bst
  - sysext/amdgpu-top.bst
  - sysext/lact.bst
  - sysext/rocm-device-libs.bst
  - sysext/rocm-comgr.bst
  - sysext/hsa-rocr.bst
  - sysext/rocm-clr.bst
  - sysext/rocminfo.bst
  - sysext/clinfo.bst
variables:
  extension: amd-rocm
  extension-version: '1.0'
config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      usr='%{install-root}/usr'
      licenses="$usr/share/licenses/amd-rocm"
      mkdir -p "$usr/bin" "$usr/lib" "$usr/share/amd-rocm/quadlets" \
        "$licenses" '%{install-root}%{libdir}'
      install -Dm755 host-files/amd-rocm-status "$usr/bin/amd-rocm-status"
      install -Dm644 host-files/amd-device-metrics-exporter.container \
        "$usr/share/amd-rocm/quadlets/amd-device-metrics-exporter.container"
      # The host's OpenCL loader reads this directory, not /etc/OpenCL/vendors.
      install -Dm644 host-files/amdocl64.icd \
        '%{install-root}%{libdir}/GL/default/lib/OpenCL/vendors/amdocl64.icd'
      cd /usr
      cp -a bin/amd-ctk bin/amd-container-runtime bin/amd-smi bin/amdgpu_top \
        bin/lact bin/rocminfo bin/rocm_agent_enumerator bin/clinfo \
        "$usr/bin/"
      for pat in libamd_smi.so libamd_comgr.so libhsa-runtime64.so \
          libamdhip64.so libhiprtc.so libhiprtc-builtins.so libamdocl64.so; do
        matched=0
        for f in "lib/x86_64-linux-gnu/${pat}"*; do
          if [ -e "$f" ] || [ -L "$f" ]; then
            cp -a "$f" '%{install-root}%{libdir}/'
            matched=1
          fi
        done
        if [ "$matched" -ne 1 ]; then
          echo "ERROR: ${pat}* not found in /usr/lib/x86_64-linux-gnu" >&2
          exit 1
        fi
      done
      if [ -d amdgcn/bitcode ]; then
        mkdir -p "$usr/lib/amdgcn"
        cp -a --reflink=auto amdgcn/bitcode "$usr/lib/amdgcn/"
      elif [ -d lib/amdgcn/bitcode ]; then
        mkdir -p "$usr/lib/amdgcn"
        cp -a --reflink=auto lib/amdgcn/bitcode "$usr/lib/amdgcn/"
      elif [ -d lib/x86_64-linux-gnu/amdgcn/bitcode ]; then
        mkdir -p "$usr/lib/amdgcn"
        cp -a --reflink=auto lib/x86_64-linux-gnu/amdgcn/bitcode "$usr/lib/amdgcn/"
      fi
      if [ -d share/amd_smi ]; then
        cp -a share/amd_smi "$usr/share/"
      fi
      if [ -d libexec/amdsmi_cli ]; then
        mkdir -p "$usr/libexec"
        cp -a libexec/amdsmi_cli "$usr/libexec/"
      fi
      for py in lib/python3.*/site-packages/amdsmi*; do
        if [ -e "$py" ]; then
          mkdir -p "$usr/$(dirname "$py")"
          cp -a "$py" "$usr/$py"
        fi
      done
      for lic in amd-ctk amd-smi amdgpu_top lact \
          rocm-device-libs rocm-comgr hsa-rocr rocm-clr rocminfo clinfo; do
        if [ -d "share/licenses/$lic" ]; then
          cp -a "share/licenses/$lic" "$licenses/"
        fi
      done
      find '%{install-root}' -type d -exec chmod 0755 {} +
      echo "=== Staged ROCm libraries ==="
      ls -la '%{install-root}%{libdir}/'
      test ! -e "$usr/lib/rocm-llvm"
