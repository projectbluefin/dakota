# CUDA 13.5.1 core compiler, runtime and developer tools split out from
# cuda-math-libs.bst so BuildStream remote execution workers can fetch, unpack,
# strip and cache them in parallel and avoid re-staging heavy math libraries
# when tuning compiler wrappers or profiles.
kind: manual
(?):
- arch != 'x86_64':
    (!): CUDA Toolkit requires x86_64
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:bootstrap/binutils.bst
sources:
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvcc/linux-x86_64/cuda_nvcc-linux-x86_64-13.5.79-archive.tar.xz
  ref: 76d11137cd996c32fbc81e6100625767101d6134a7f0a8d53ed6cbe8cb92b98d
  directory: nvcc
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_crt/linux-x86_64/cuda_crt-linux-x86_64-13.5.79-archive.tar.xz
  ref: 4112b29757a19e88b2a3e580575f067b16e2699d331b4323967ee1951bc7be5c
  directory: crt
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_cudart/linux-x86_64/cuda_cudart-linux-x86_64-13.5.76-archive.tar.xz
  ref: f1d6e5fa74d91c7c18ebeeb13d0067530ad288b6b173b643167a97b8870a3826
  directory: cudart
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_culibos/linux-x86_64/cuda_culibos-linux-x86_64-13.5.76-archive.tar.xz
  ref: 72eab9a2c664fcd20229dee662c9f021a9c6a29ad2b2621e45bab0cadc337784
  directory: culibos
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libnvvm/linux-x86_64/libnvvm-linux-x86_64-13.5.79-archive.tar.xz
  ref: 00f710d7596767458b8fb40ed184d7649ec6861e88666cd96288b5daa46ec130
  directory: nvvm
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cccl/linux-x86_64/cccl-linux-x86_64-13.3.5.0.6-archive.tar.xz
  ref: 5139f641e72df6b0c64ee9e68cabaeafa9a5e36a4b1f7d370a1dc0dac62dd72f
  directory: cccl
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_cuobjdump/linux-x86_64/cuda_cuobjdump-linux-x86_64-13.5.76-archive.tar.xz
  ref: f99aec216ff53cf22a0bee107dc990589274f5c315fd99e79ac8d72967bf0a7b
  directory: cuobjdump
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvdisasm/linux-x86_64/cuda_nvdisasm-linux-x86_64-13.5.76-archive.tar.xz
  ref: 109cec9ca8341cccfab4c02310bcc5dd715a7f397dd37ab8c90bbef01f01231b
  directory: nvdisasm
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvrtc/linux-x86_64/cuda_nvrtc-linux-x86_64-13.5.79-archive.tar.xz
  ref: cbca98465aca0b57ff78c9c0020143dea77aa49d948f889a7bc5917470e65613
  directory: nvrtc
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libnvptxcompiler/linux-x86_64/libnvptxcompiler-linux-x86_64-13.5.79-archive.tar.xz
  ref: 26eb91b5145dcad044a05f37601cc7a1bc4c5d671a188f08a0d20d9c7146d619
  directory: nvptxcompiler
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libnvfatbin/linux-x86_64/libnvfatbin-linux-x86_64-13.5.76-archive.tar.xz
  ref: 3ee2a787f29ddd2c3b6097144e7e83b9126ca2fd1e6f7ff051cac5a9cb5a0741
  directory: nvfatbin
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/libnvjitlink/linux-x86_64/libnvjitlink-linux-x86_64-13.5.79-archive.tar.xz
  ref: a1e42017fcf530e351613c1a736e0e439685dd0dfb5731e19882cf428640d3f0
  directory: nvjitlink
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvml_dev/linux-x86_64/cuda_nvml_dev-linux-x86_64-13.5.79-archive.tar.xz
  ref: a96426198501cf22fb63b84a689cc6cfbd906fb6b869dfcfdab309201bb8c7df
  directory: nvml_dev
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_cupti/linux-x86_64/cuda_cupti-linux-x86_64-13.5.76-archive.tar.xz
  ref: 3687e304bc656c7e0217caa3fa4cefd2c7f8ad11cb37132f7419ecbadba56baa
  directory: cupti
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvtx/linux-x86_64/cuda_nvtx-linux-x86_64-13.5.76-archive.tar.xz
  ref: 83b443f536a90eb4ff5152c0bf2ab4dc29cb181d1566d55b8380d9b4990e38fc
  directory: nvtx
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_profiler_api/linux-x86_64/cuda_profiler_api-linux-x86_64-13.5.76-archive.tar.xz
  ref: a3f464af85361933d7aabf83eb6852c5c8e5849d999b22ff72b61b50b8e03527
  directory: profiler_api
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_sanitizer_api/linux-x86_64/cuda_sanitizer_api-linux-x86_64-13.5.76-archive.tar.xz
  ref: 4309177d99a9a925e7b759a2f17b965e701c44c249f2a48b3bdebac416f143b1
  directory: sanitizer_api
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvprune/linux-x86_64/cuda_nvprune-linux-x86_64-13.5.76-archive.tar.xz
  ref: 2449943a952e81266ac6ff8bedea64b6dc44446a3ef85bea54eebafc343c69e1
  directory: nvprune
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_cuxxfilt/linux-x86_64/cuda_cuxxfilt-linux-x86_64-13.5.76-archive.tar.xz
  ref: 38a75eb830c99a4d20624ba9af408ca45a287195ea1f109750ed0f8adee49b07
  directory: cuxxfilt
- kind: tar
  url: https://developer.download.nvidia.com/compute/cuda/redist/cuda_tileiras/linux-x86_64/cuda_tileiras-linux-x86_64-13.5.79-archive.tar.xz
  ref: 77d8f5ce84e8845d3156238856e890e2aad3f3585ee8be96be0a8409c5633c43
  directory: tileiras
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
    mkdir -p "$target" "$usr/bin" '%{install-root}%{libdir}'
    for component in nvcc crt cudart culibos nvvm cccl cuobjdump nvdisasm nvrtc \
        nvptxcompiler nvfatbin nvjitlink nvml_dev cupti nvtx profiler_api \
        sanitizer_api nvprune cuxxfilt tileiras; do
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
    # Directory symlinks belong solely to cuda-core.bst to avoid overlaps.
    ln -s lib "$target/lib64"
    for sub in include lib lib64; do ln -s "targets/x86_64-linux/$sub" "$cuda/$sub"; done
    for tool in nvcc cuobjdump nvdisasm ptxas nvlink compute-sanitizer; do
      ln -s "../lib/cuda/bin/$tool" "$usr/bin/$tool"
    done
    # nvcc locates its profile and internal tools relative to argv[0].
    sed -e 's|\$(_HERE_)|/usr/lib/cuda/bin|g' \
        -e 's|"-L\$(TOP)/\$(_TARGET_DIR_)/lib\$(_TARGET_SIZE_)/stubs" ||g' \
        "$cuda/bin/nvcc.profile" > "$usr/bin/nvcc.profile"
    if [ -d "$cuda/pkg-config" ]; then
      for pc in "$cuda/pkg-config"/*.pc; do
        [ -f "$pc" ] && sed -i 's|/usr/local/cuda-13\.[0-9]*|/usr/lib/cuda|g' "$pc"
      done
    fi
    # Device linking resolves these against argv[0] even with a profile.
    mkdir "$usr/bin/crt"
    for stub in link.stub prelink.stub; do
      ln -s "../../lib/cuda/bin/crt/$stub" "$usr/bin/crt/$stub"
    done
    for lib in libcudart.so libcudart.so.13 \
        libcupti.so.13 libnvfatbin.so.13 libnvJitLink.so.13 \
        libnvrtc.so.13 libnvtx3interop.so.1; do
      test -e "$target/lib/$lib"
      ln -s "../cuda/lib/$lib" "%{install-root}%{libdir}/$lib"
    done
    # The driver, not this extension, owns libcuda and the kernel modules.
    find "$cuda" -type d \( -name doc -o -name docs -o -name man -o -name examples -o -name stubs \) -prune -exec rm -rf {} +
    find "$cuda" -type f -name 'libcuda.so*' -delete
    find "$cuda" -type f -name '*.a' ! -name 'libcudadevrt.a' -delete
    # Parallel strip of ELF binaries/shared libraries, pruning headers and licenses.
    find "$cuda" \( -name include -o -name pkg-config \) -prune -o -type f -print0 \
      | xargs -0 -r -P "%{max-jobs}" -n 8 sh -c '
          for f; do
            if [ "$(od -An -N4 -tx1 "$f" | tr -d " \n")" = 7f454c46 ]; then
              strip --strip-unneeded "$f" || true
            fi
          done
        ' _
    chmod -R u=rwX,go=rX "$usr"
