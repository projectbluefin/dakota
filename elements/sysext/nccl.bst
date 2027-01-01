# NCCL 2.32.7 (CUDA 13.5) from the NVIDIA CUDA repository
# (ubuntu2604/x86_64), staged into /usr/lib/cuda so remote execution workers
# can unpack, strip and cache it independently of the base CUDA toolkit and
# cuDNN.
kind: manual
(?):
- arch != 'x86_64':
    (!): NCCL requires x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/libarchive.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:bootstrap/binutils.bst
sources:
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/libnccl2_2.32.7-1+cuda13.5_amd64.deb
  ref: 0324a2fc8ed1b29b3bbdcd3751011f3ef52d9066766823240f1e358a8b801531
- kind: remote
  url: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/x86_64/libnccl-dev_2.32.7-1+cuda13.5_amd64.deb
  ref: 6dc62524178b91c10fa21dc48b3a0cf26ad721a538630f2a6035b3176f12b682
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    usr='%{install-root}/usr'
    cuda="$usr/lib/cuda"
    target="$cuda/targets/x86_64-linux"
    licenses="$usr/share/licenses/nvidia-dgx/nccl"
    mkdir -p "$target/include" "$target/lib" "$licenses" '%{install-root}%{libdir}'
    for deb in *.deb; do
      pkg=${deb%%_*}
      dir="unpack/$pkg"
      mkdir -p "$dir/root"
      bsdtar -xf "$deb" -C "$dir"
      bsdtar -xf "$dir"/data.tar.* -C "$dir/root"
    done
    cp -a unpack/*/root/usr/include/nccl*.h "$target/include/"
    cp -a unpack/*/root/usr/lib/x86_64-linux-gnu/libnccl.so* "$target/lib/"
    for pc in unpack/*/root/usr/lib/x86_64-linux-gnu/pkgconfig/nccl.pc; do
      [ -f "$pc" ] || continue
      mkdir -p "$cuda/pkg-config"
      sed -e 's|^prefix=.*|prefix=/usr/lib/cuda|' \
          -e 's|^libdir=.*|libdir=${prefix}/lib|' \
          -e 's|^includedir=.*|includedir=${prefix}/include|' \
          "$pc" > "$cuda/pkg-config/nccl.pc"
      chmod 644 "$cuda/pkg-config/nccl.pc"
    done
    for lib in libnccl.so libnccl.so.2; do
      test -e "$target/lib/$lib"
      ln -s "../cuda/targets/x86_64-linux/lib/$lib" "%{install-root}%{libdir}/$lib"
    done
    for f in unpack/*/root/usr/share/doc/libnccl*/*; do
      [ -f "$f" ] || continue
      case ${f##*/} in
        copyright|LICENSE*|EULA*)
          pkg=$(basename "$(dirname "$f")")
          install -Dm644 "$f" "$licenses/$pkg/$(basename "$f")"
          ;;
      esac
    done
    for f in "$target/lib"/libnccl.so.*; do
      [ -f "$f" ] && [ ! -L "$f" ] && strip --strip-unneeded "$f"
    done
    chmod -R u=rwX,go=rX "$usr"
