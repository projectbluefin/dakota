# rocminfo and rocm_agent_enumerator: HSA/ROCm device query utilities.
kind: cmake
(?):
- arch != 'x86_64':
    (!): rocminfo for AMD ROCm requires x86_64

sources:
- kind: tar
  url: github_files:ROCm/rocminfo/archive/refs/tags/rocm-7.2.4.tar.gz
  ref: 4e7a456d23c44f7d0136715635190134ba3c572bdc595515d28182c674a62e33

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:extensions/mesa/libdrm.bst
- sysext/hsa-rocr.bst

environment:
  LIBRARY_PATH: '%{libdir}/GL/default/lib'

variables:
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_INSTALL_PREFIX=/usr
    -DCMAKE_INSTALL_LIBDIR=%{lib}
    -DCMAKE_EXE_LINKER_FLAGS="-L%{libdir}/GL/default/lib -Wl,-rpath-link,%{libdir}/GL/default/lib"

config:
  install-commands:
    (>):
    - |
      if [ -f License.txt ]; then
        install -Dm644 License.txt '%{install-root}%{datadir}/licenses/rocminfo/License.txt'
      fi
