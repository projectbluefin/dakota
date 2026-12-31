# NVIDIA DGX OS workstation layer: cuDNN 9.29.0, NCCL 2.32.7, DCGM 4.8.0,
# lshw, nvidia-mig-parted 0.15.2, nvtop 4.0.0, and TuneD 2.29.0.
# Requires sysext/nvidia-container.bst and sysext/nvidia-cuda.bst (declared in
# REQUIRES in files/sysext-catalog/catalog.py and enforced at runtime).
# Docker stays in sysext/docker.bst; host integration lives in
# sysext/nvidia-dgx-host.bst; the NVIDIA driver stays in sysext/graphics.bst.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): NVIDIA DGX requires x86_64
sources:
- kind: local
  path: files/nvidia-dgx
  directory: host-files
build-depends:
  (>):
  - freedesktop-sdk.bst:components/findutils.bst
  - sysext/cudnn.bst
  - sysext/nccl.bst
  - sysext/dcgm.bst
  - sysext/lshw.bst
  - sysext/mig-parted.bst
  - sysext/nvtop.bst
  - sysext/tuned.bst
variables:
  extension: nvidia-dgx
  extension-version: '1.0'
config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      usr='%{install-root}/usr'
      licenses="$usr/share/licenses/nvidia-dgx"
      mkdir -p "$usr/bin" "$usr/lib" "$usr/libexec" "$usr/share/nvidia-dgx/quadlets" \
        "$licenses" '%{install-root}%{libdir}'
      install -Dm755 host-files/nvidia-dgx-status "$usr/bin/nvidia-dgx-status"
      install -Dm644 host-files/dcgm-exporter.container \
        "$usr/share/nvidia-dgx/quadlets/dcgm-exporter.container"
      cd /usr
      # cuDNN and NCCL files under /usr/lib/cuda/targets/x86_64-linux/ (no
      # overlap with nvidia-cuda's cuda-core/cuda-math-libs files or symlinks).
      cp -a --reflink=auto lib/cuda "$usr/lib/"
      cp -a share/licenses/nvidia-dgx/. "$licenses/"
      for so in \
        libcudnn.so libcudnn.so.9 \
        libcudnn_adv.so libcudnn_adv.so.9 \
        libcudnn_cnn.so libcudnn_cnn.so.9 \
        libcudnn_engines_precompiled.so libcudnn_engines_precompiled.so.9 \
        libcudnn_engines_runtime_compiled.so libcudnn_engines_runtime_compiled.so.9 \
        libcudnn_engines_tensor_ir.so libcudnn_engines_tensor_ir.so.9 \
        libcudnn_ext.so libcudnn_ext.so.9 \
        libcudnn_graph.so libcudnn_graph.so.9 \
        libcudnn_heuristic.so libcudnn_heuristic.so.9 \
        libcudnn_ops.so libcudnn_ops.so.9 \
        libnccl.so libnccl.so.2
      do
        cp -a "lib/x86_64-linux-gnu/$so" '%{install-root}%{libdir}/'
      done
      # DCGM, lshw, mig-parted, and nvtop
      install -Dm755 -t "$usr/bin" bin/dcgmi bin/dcgmproftester13 bin/nv-hostengine \
        bin/lshw bin/nvidia-mig-parted bin/nvtop
      cp -a lib/x86_64-linux-gnu/libdcgm.so.4 lib/x86_64-linux-gnu/libdcgm.so.4.8.0 \
        '%{install-root}%{libdir}/'
      cp -a libexec/datacenter-gpu-manager-4 "$usr/libexec/"
      cp -a share/datacenter-gpu-manager-4 "$usr/share/"
      cp -a share/nvidia-mig-manager "$usr/share/"
      for name in dcgm lshw mig-parted nvtop; do
        cp -a "share/licenses/$name" "$licenses/"
      done
      # TuneD (pure Python)
      cp -a lib/tuned "$usr/lib/"
      install -Dm755 -t "$usr/bin" bin/tuned bin/tuned-adm bin/tuned-ppd
      cp -a share/licenses/tuned "$licenses/"
      find '%{install-root}' -type d -exec chmod 0755 {} +
      chmod -R u=rwX,go=rX "$usr"
