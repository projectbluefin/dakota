# cuDNN 9.29.0 (CUDA 13) shared libraries and headers staged into
# /usr/lib/cuda so remote execution workers can unpack, strip and cache it
# independently of the base CUDA toolkit and NCCL.
kind: manual
(?):
- arch != 'x86_64':
    (!): cuDNN requires x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:bootstrap/binutils.bst
sources:
- kind: tar
  url: https://developer.download.nvidia.com/compute/cudnn/redist/cudnn/linux-x86_64/cudnn-linux-x86_64-9.29.0.40_cuda13-archive.tar.xz
  ref: 2d3bd3b2a0eea4ac499f6c42004d14c38bb485bb771f7df1c445baf0352cb9c6
  directory: cudnn
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    usr='%{install-root}/usr'
    target="$usr/lib/cuda/targets/x86_64-linux"
    licenses="$usr/share/licenses/nvidia-dgx/cudnn"
    mkdir -p "$target/include" "$target/lib" "$licenses" '%{install-root}%{libdir}'
    cp -a cudnn/include/. "$target/include/"
    cp -a cudnn/lib/libcudnn*.so* "$target/lib/"
    install -Dm644 cudnn/LICENSE "$licenses/LICENSE"
    for path in "$target/lib"/libcudnn*.so "$target/lib"/libcudnn*.so.9; do
      [ -e "$path" ] || continue
      name=$(basename "$path")
      ln -s "../cuda/targets/x86_64-linux/lib/$name" "%{install-root}%{libdir}/$name"
    done
    find "$target/lib" -type f -name 'libcudnn*.so*' -print0 \
      | xargs -0 -r -P "%{max-jobs}" -n 1 strip --strip-unneeded
    chmod -R u=rwX,go=rX "$usr"
