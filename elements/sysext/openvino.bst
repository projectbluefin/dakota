kind: cmake

# OpenVINO inference runtime with CPU and NPU plugins.
# Pinned to 2026.5.1 to match intel-npu-driver v1.39.1 and level-zero v1.34.0.
# GPU plugin is disabled until IGC / NEO compute-runtime are packaged.
# Uses git_repo + git_module instead of kind: git so dulwich never triggers
# host git-lfs smudge filters on docs/ SVG assets.

(?):
- arch != 'x86_64':
    (!): OpenVINO sysext build requires x86_64

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/boost.bst
- sysext/onetbb.bst
- sysext/intel-level-zero.bst
- sysext/intel-npu-driver.bst
- freedesktop-sdk.bst:components/grep.bst
- freedesktop-sdk.bst:components/sed.bst
- freedesktop-sdk.bst:components/python3.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/libdrm.bst

sources:
- kind: git_repo
  url: github:openvinotoolkit/openvino.git
  track: '2026.5.*'
  ref: 2026.5.1-0-gab249a03430353404a8946c3dca889f7a469d78f
- kind: git_module
  url: github:openvinotoolkit/oneDNN.git
  path: src/plugins/intel_cpu/thirdparty/onednn
  ref: 12bc410b707814ea1e9082094cb2e930c9e6c319
- kind: git_module
  url: github:herumi/xbyak.git
  path: thirdparty/xbyak
  ref: 431abd865e70a46d56f5aa0e1f87572decb60169
- kind: git_module
  url: github:madler/zlib.git
  path: thirdparty/zlib/zlib
  ref: 51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf
- kind: git_module
  url: github:zeux/pugixml.git
  path: thirdparty/pugixml
  ref: ee86beb30e4973f5feffe3ce63bfa4fbadf72f38
- kind: git_module
  url: github:gflags/gflags.git
  path: thirdparty/gflags/gflags
  ref: 8f30ebfb2b206a8bd3a97ffe3b59009a952343e6
- kind: git_module
  url: github:onnx/onnx.git
  path: thirdparty/onnx/onnx
  ref: 2bb50465112feca9003e1ed654d77f01ff1415ca
- kind: git_module
  url: github:protocolbuffers/protobuf.git
  path: thirdparty/protobuf/protobuf
  ref: d6511091a0cab1ad13f676a02676ad2a0e5eb9ae
- kind: git_repo
  url: github:abseil/abseil-cpp.git
  directory: thirdparty/protobuf/protobuf/third_party/abseil-cpp
  track: lts_2023_08_02
  ref: 4a2c63365eff8823a5221db86ef490e828306f9d
- kind: git_module
  url: github:intel/ittapi.git
  path: thirdparty/ittapi/ittapi
  ref: ca45fef1a12cef3316e6ff362a4d36571270e392
- kind: git_module
  url: github:nlohmann/json.git
  path: thirdparty/json/nlohmann_json
  ref: 9cca280a4d0ccf0c08f47a99aa71d1b0e52f8d03
- kind: git_module
  url: github:google/flatbuffers.git
  path: thirdparty/flatbuffers/flatbuffers
  ref: 595bf0007ab1929570c7671f091313c8fc20644e
- kind: git_module
  url: github:google/snappy.git
  path: thirdparty/snappy
  ref: 2c94e11145f0b7b184b831577c93e5a41c4c0346
- kind: git_module
  url: github:openvinotoolkit/mlas.git
  path: src/plugins/intel_cpu/thirdparty/mlas
  ref: d1bc25ec4660cddd87804fcf03b2411b5dfb2e94
- kind: git_module
  url: github:oneapi-src/level-zero.git
  path: thirdparty/level_zero/level-zero
  ref: 934714b278f850d164627eeaaa043eee02785a9e
- kind: git_module
  url: github:intel/level-zero-npu-extensions.git
  path: src/plugins/intel_npu/thirdparty/level-zero-ext
  ref: b11dc98b48f9f0dbb8c3b44f73b42f295a32097f
- kind: git_module
  url: github:jbeder/yaml-cpp.git
  path: src/plugins/intel_npu/thirdparty/yaml-cpp
  ref: da82fd982c260e7f335ce5acbceff24b270544d1
- kind: git_module
  url: github:openvinotoolkit/telemetry.git
  path: thirdparty/telemetry
  ref: 8abddc3dbc8beb04a39b5ea40cbba5020317102f
- kind: git_module
  url: github:libxsmm/libxsmm.git
  path: src/plugins/intel_cpu/thirdparty/libxsmm
  ref: 13df674c4b73a1b84f6456de8595903ebfbb43e0
- kind: git_module
  url: github:axboe/liburing.git
  path: thirdparty/liburing/liburing
  ref: d41bf9220ec39277ff235379e9089d9e0fd6c2a5
- kind: git_module
  url: github:intel/ipf.git
  path: src/plugins/auto/thirdparty/ipf
  ref: 3eaebe1f2512bd273c7a9153ff6b71c70f2ee705

variables:
  strip-binaries: ''
  cmake-local: >-
    -DCMAKE_BUILD_TYPE=Release
    -DBUILD_SHARED_LIBS=ON
    -DENABLE_INTEL_CPU=ON
    -DENABLE_INTEL_NPU=ON
    -DENABLE_INTEL_GPU=OFF
    -DENABLE_PYTHON=OFF
    -DENABLE_SAMPLES=ON
    -DENABLE_TESTS=OFF
    -DENABLE_WHEEL=OFF
    -DTHREADING=TBB
    -DENABLE_SYSTEM_TBB=ON
    -DENABLE_TBBBIND_2_5=OFF
    -DENABLE_JS=OFF
    -DENABLE_OV_ONNX_FRONTEND=ON
    -DENABLE_OV_TF_FRONTEND=ON

config:
  install-commands:
    (>):
    - |
      set -euo pipefail
      mkdir -p '%{install-root}%{bindir}'
      for tool in benchmark_app hello_query_device; do
        src="$(find bin -type f -name "$tool" -executable | head -n 1 || true)"
        if [ -n "$src" ]; then
          install -Dm755 "$src" '%{install-root}%{bindir}/'"$tool"
        fi
      done
      install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/openvino/LICENSE'
