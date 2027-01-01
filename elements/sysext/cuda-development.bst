# Official NVIDIA CUDA 13.5.1 Toolkit (core compiler/runtime + math libs
# including libcufile; excludes NPP/nvJPEG/cuda-gdb). cuDNN, NCCL, DCGM,
# mig-parted, nvtop, and lshw live in sysext/nvidia-dgx.bst.
# Host integration lives in sysext/cuda-development-host.bst.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): NVIDIA CUDA requires x86_64
build-depends:
  (>):
  - freedesktop-sdk.bst:components/findutils.bst
  - sysext/cuda-core.bst
  - sysext/cuda-math-libs.bst
variables:
  extension: cuda-development
  extension-version: '13.5.1.2'
config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      usr='%{install-root}/usr'
      licenses="$usr/share/licenses/%{extension}"
      mkdir -p "$usr/bin" "$usr/lib" "$licenses" '%{install-root}%{libdir}'
      cd /usr
      cp -a --reflink=auto lib/cuda "$usr/lib/"
      cp -a share/licenses/nvidia-dgx/. "$licenses/"
      cp -a bin/nvcc bin/cuobjdump bin/nvdisasm bin/ptxas bin/nvlink \
        bin/compute-sanitizer bin/nvcc.profile "$usr/bin/"
      cp -a bin/crt "$usr/bin/"
      for so in \
        libcudart.so libcudart.so.13 \
        libcublas.so.13 libcublasLt.so.13 libnvblas.so.13 \
        libcufft.so.12 libcufftw.so.12 \
        libcufile.so.0 libcufile_rdma.so.1 \
        libcupti.so.13 libcurand.so.10 \
        libcusolver.so.12 libcusolverMg.so.12 libcusparse.so.12 \
        libnvfatbin.so.13 libnvJitLink.so.13 libnvrtc.so.13 libnvtx3interop.so.1
      do
        cp -a "lib/x86_64-linux-gnu/$so" '%{install-root}%{libdir}/'
      done
      find '%{install-root}' -type d -exec chmod 0755 {} +
      chmod -R u=rwX,go=rX "$usr"
