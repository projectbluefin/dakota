# NVIDIA redistrib_13.5.1.json, Linux x86_64 compiler subset. Local tests only.
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): CUDA Development requires x86_64
build-depends:
  (>):
  - freedesktop-sdk.bst:components/sed.bst
sources:
- kind: tar
  url: cuda_redist:cuda_nvcc/linux-x86_64/cuda_nvcc-linux-x86_64-13.5.79-archive.tar.xz
  ref: 76d11137cd996c32fbc81e6100625767101d6134a7f0a8d53ed6cbe8cb92b98d
  directory: nvcc
- kind: tar
  url: cuda_redist:cuda_crt/linux-x86_64/cuda_crt-linux-x86_64-13.5.79-archive.tar.xz
  ref: 4112b29757a19e88b2a3e580575f067b16e2699d331b4323967ee1951bc7be5c
  directory: crt
- kind: tar
  url: cuda_redist:cuda_cudart/linux-x86_64/cuda_cudart-linux-x86_64-13.5.76-archive.tar.xz
  ref: f1d6e5fa74d91c7c18ebeeb13d0067530ad288b6b173b643167a97b8870a3826
  directory: cudart
- kind: tar
  url: cuda_redist:libnvvm/linux-x86_64/libnvvm-linux-x86_64-13.5.79-archive.tar.xz
  ref: 00f710d7596767458b8fb40ed184d7649ec6861e88666cd96288b5daa46ec130
  directory: nvvm
- kind: tar
  url: cuda_redist:cccl/linux-x86_64/cccl-linux-x86_64-13.3.5.0.6-archive.tar.xz
  ref: 5139f641e72df6b0c64ee9e68cabaeafa9a5e36a4b1f7d370a1dc0dac62dd72f
  directory: cccl
- kind: tar
  url: cuda_redist:cuda_cuobjdump/linux-x86_64/cuda_cuobjdump-linux-x86_64-13.5.76-archive.tar.xz
  ref: f99aec216ff53cf22a0bee107dc990589274f5c315fd99e79ac8d72967bf0a7b
  directory: cuobjdump
- kind: tar
  url: cuda_redist:cuda_nvdisasm/linux-x86_64/cuda_nvdisasm-linux-x86_64-13.5.76-archive.tar.xz
  ref: 109cec9ca8341cccfab4c02310bcc5dd715a7f397dd37ab8c90bbef01f01231b
  directory: nvdisasm
variables:
  extension: cuda-development
  extension-version: '13.5.1.1'
config:
  install-commands:
    (>):
    - |
      usr='%{install-root}/usr'
      cuda="$usr/lib/cuda"
      target="$cuda/targets/x86_64-linux"
      mkdir -p "$target" "$usr/bin" '%{install-root}%{libdir}'
      for component in nvcc crt cudart nvvm cccl cuobjdump nvdisasm; do
        install -Dm644 "$component/LICENSE" "$usr/share/licenses/%{extension}/$component/LICENSE"
        for sub in "$component"/*; do
          case ${sub##*/} in
            LICENSE) ;;
            include|lib) cp -a "$sub" "$target/" ;;
            *) cp -a "$sub" "$cuda/" ;;
          esac
        done
      done
      ln -s lib "$target/lib64"
      for sub in include lib lib64; do ln -s "targets/x86_64-linux/$sub" "$cuda/$sub"; done
      for tool in nvcc cuobjdump nvdisasm ptxas nvlink; do ln -s "../lib/cuda/bin/$tool" "$usr/bin/$tool"; done
      # nvcc locates its profile and internal tools relative to argv[0].
      sed 's|\$(_HERE_)|/usr/lib/cuda/bin|g' "$cuda/bin/nvcc.profile" > "$usr/bin/nvcc.profile"
      # Device linking resolves these against argv[0] even with a profile.
      mkdir "$usr/bin/crt"
      for stub in link.stub prelink.stub; do ln -s "../../lib/cuda/bin/crt/$stub" "$usr/bin/crt/$stub"; done
      for lib in libcudart.so libcudart.so.13; do ln -s "../cuda/lib/$lib" "%{install-root}%{libdir}/$lib"; done
      chmod -R u=rwX,go=rX "$cuda"
