# CPU inference for a local GGUF. No model, GPU stack, server or web UI.
kind: manual
(@): include/sysext-release.yml
sources:
- kind: tar
  url: github_files:ggml-org/llama.cpp/archive/refs/tags/b13526.tar.gz
  ref: 0f60099f56c3718639c8555dc924492fd44e3dbfbe8e2933f0800ec31f05b3a1
build-depends:
  (>):
  - freedesktop-sdk.bst:public-stacks/buildsystem-cmake.bst
  - freedesktop-sdk.bst:components/ninja.bst
variables:
  extension: machine-learning
  llama-build: '13526'
  extension-version: '0.%{llama-build}'
config:
  build-commands:
  - |
    cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF \
      -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF \
      -DGGML_BMI2=OFF -DGGML_SSE42=OFF -DLLAMA_BUILD_SERVER=OFF \
      -DLLAMA_BUILD_APP=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TESTS=OFF \
      -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_NUMBER=%{llama-build}
    cmake --build build --parallel %{max-jobs} --target llama-completion llama-bench
  install-commands:
    (>):
    - install -sDm755 -t '%{install-root}%{bindir}' build/bin/llama-completion build/bin/llama-bench
    - install -Dm644 -t '%{install-root}%{datadir}/licenses/%{extension}' LICENSE
