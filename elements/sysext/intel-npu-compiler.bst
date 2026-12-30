# Intel NPU JIT compiler (libopenvino_intel_npu_compiler.so) extracted from
# the official linux-npu-driver v1.39.1 release tarball. Building
# vpux-compiler from source requires a separate embedded LLVM+MLIR fork; the
# runtime driver, Level Zero, oneTBB, and OpenVINO are all built from source.
kind: manual

(?):
- arch != 'x86_64':
    (!): Intel NPU compiler requires x86_64

sources:
- kind: tar
  base-dir: ''
  url: github_files:intel/linux-npu-driver/releases/download/v1.39.1/linux-npu-driver-v1.39.1.20261119-44517102376-ubuntu2604.tar.gz
  ref: 8003e3edc70ba5e4015df3c526a263fc950ee451d05d10c32813debad8957e96
  directory: npu-driver

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/binutils.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/gzip.bst
- freedesktop-sdk.bst:components/tar.bst
- freedesktop-sdk.bst:components/zstd.bst
- freedesktop-sdk.bst:components/xz.bst

variables:
  strip-binaries: ''

config:
  build-commands:
  - |
    set -euo pipefail
    deb="$(ls "$PWD"/npu-driver/intel-driver-compiler-npu_*.deb | head -n1)"
    test -f "$deb"
    mkdir -p work extracted
    (cd work && ar x "$deb")
    if [ -f work/data.tar.zst ]; then
      tar --no-same-owner --zstd -xf work/data.tar.zst -C extracted
    elif [ -f work/data.tar.xz ]; then
      tar --no-same-owner -xJf work/data.tar.xz -C extracted
    elif [ -f work/data.tar.gz ]; then
      tar --no-same-owner -xzf work/data.tar.gz -C extracted
    else
      tar --no-same-owner -xf work/data.tar.* -C extracted
    fi
    find extracted/usr/lib -maxdepth 3 | sort

  install-commands:
  - |
    set -euo pipefail
    libdir='%{install-root}%{libdir}'
    lic='%{install-root}%{datadir}/licenses/intel-npu-compiler'
    mkdir -p "$libdir" "$lic"
    for f in extracted/usr/lib/x86_64-linux-gnu/lib*.so*; do
      if [ -e "$f" ] || [ -L "$f" ]; then
        cp -a "$f" "$libdir/"
      fi
    done
    test -e "$libdir/libopenvino_intel_npu_compiler.so" || {
      echo "ERROR: libopenvino_intel_npu_compiler.so missing from $libdir" >&2
      ls -la "$libdir" >&2
      exit 1
    }
    for f in extracted/usr/share/doc/*/copyright; do
      if [ -f "$f" ]; then
        pkg="$(basename "$(dirname "$f")")"
        install -Dm644 "$f" "$lic/${pkg}.copyright"
      fi
    done
    chmod -R u=rwX,go=rX '%{install-root}/usr'
