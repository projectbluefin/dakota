# CUDA 13.5.1 heavy math libraries split out from cuda-core.bst so
# BuildStream remote execution workers can fetch, unpack, strip and cache them
# in parallel. Directory symlinks (lib64, cuda/{include,lib,lib64}) are owned
# exclusively by sysext/cuda-core.bst to avoid overlapping artifact paths.
kind: manual
(?):
- arch != 'x86_64':
    (!): CUDA math libraries require x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:bootstrap/binutils.bst
sources:
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcublas/linux-x86_64/libcublas-linux-x86_64-13.11.0.59-archive.tar.xz
  ref: ac479efa183ae2e7913b4fe13299ad5c093613b525f88e55433d9c7ffda04ed1
  directory: cublas
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcufft/linux-x86_64/libcufft-linux-x86_64-12.5.0.65-archive.tar.xz
  ref: 62ae0032784ab7f9288269ad6816952660c1ebd4374191df7286e0d20277efa4
  directory: cufft
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcurand/linux-x86_64/libcurand-linux-x86_64-10.4.5.76-archive.tar.xz
  ref: a0032471a9f3ea7b8c04b29c4666fb0e6c4139198334c5ba15943a86806d15cc
  directory: curand
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcusolver/linux-x86_64/libcusolver-linux-x86_64-12.4.2.4-archive.tar.xz
  ref: 6d082851398f05b23c79f40eb43135e23e2bc324ccd9751d9880108294af7623
  directory: cusolver
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcusparse/linux-x86_64/libcusparse-linux-x86_64-12.9.8.2-archive.tar.xz
  ref: fca039044840c759a22aa4b29dc8dcf090d32f626cfc4afdd2454b2d0d43fe9d
  directory: cusparse
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libcufile/linux-x86_64/libcufile-linux-x86_64-1.20.1.14-archive.tar.xz
  ref: 1b31050899244be65d4ef013a72948ebf9ac657862333c4b69c2f162f9af9996
  directory: cufile
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    usr='%{install-root}/usr'
    cuda="$usr/lib/cuda"
    target="$cuda/targets/x86_64-linux"
    licenses="$usr/share/licenses/nvidia-dgx"
    mkdir -p "$target" '%{install-root}%{libdir}'
    for component in cublas cufft curand cusolver cusparse cufile; do
      lic=$(find "$component" -maxdepth 1 -type f \( -name 'LICENSE*' -o -name 'EULA*' \) | head -n1)
      if [ -n "$lic" ]; then
        install -Dm644 "$lic" "$licenses/$component/$(basename "$lic")"
      fi
      for sub in "$component"/*; do
        case ${sub##*/} in
          LICENSE*|EULA*) ;;
          include|lib) cp -a "$sub" "$target/" ;;
          *) cp -a "$sub" "$cuda/" ;;
        esac
      done
    done
    if [ -d "$cuda/pkg-config" ]; then
      for pc in "$cuda/pkg-config"/*.pc; do
        [ -f "$pc" ] && sed -i 's|/usr/local/cuda-13\.[0-9]*|/usr/lib/cuda|g' "$pc"
      done
    fi
    for lib in \
        libcublas.so.13 libcublasLt.so.13 libnvblas.so.13 \
        libcufft.so.12 libcufftw.so.12 \
        libcufile.so.0 libcufile_rdma.so.1 \
        libcurand.so.10 \
        libcusolver.so.12 libcusolverMg.so.12 libcusparse.so.12; do
      test -e "$target/lib/$lib"
      ln -s "../cuda/lib/$lib" "%{install-root}%{libdir}/$lib"
    done
    find "$cuda" -type d \( -name doc -o -name docs -o -name man -o -name examples -o -name stubs \) -prune -exec rm -rf {} +
    find "$cuda" -type f -name '*.a' -delete
    find "$target/lib" -type f -name '*.so*' -print0 \
      | xargs -0 -r -P "%{max-jobs}" -n 1 strip --strip-unneeded
    chmod -R u=rwX,go=rX "$usr"
