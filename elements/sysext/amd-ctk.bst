# AMD Container Toolkit (amd-ctk + amd-container-runtime) for Podman/Docker
# GPU passthrough via CDI (/run/cdi/amd.json).
kind: manual
(?):
- arch != 'x86_64':
    (!): amd-ctk for AMD ROCm requires x86_64

(@): include/amd-ctk-modules.yml

sources:
  (>):
  - kind: tar
    url: github_files:ROCm/container-toolkit/archive/refs/tags/v1.4.0.tar.gz
    ref: 9a6e99443479632fdaf6136a0f4324d876123d8819aba0b95786d8a0ac927c32
  - kind: local
    path: files/amd-rocm/amd-ctk-modules.txt

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/go.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

environment:
  GOROOT: '%{libdir}/go'
  GOARCH: '%{go-arch}'
  CGO_ENABLED: '0'
  GOPROXY: 'off'
  GOTOOLCHAIN: 'local'

config:
  build-commands:
  - |
    set -euo pipefail
    mkdir -p vendor
    mv -vf amd-ctk-modules.txt vendor/modules.txt
    go build -mod=vendor -trimpath -buildvcs=false \
      -ldflags="-s -w -X main.Version=v1.4.0" \
      -o bin/amd-ctk ./cmd/amd-ctk
    go build -mod=vendor -trimpath -buildvcs=false \
      -ldflags="-s -w -X main.Version=v1.4.0" \
      -o bin/amd-container-runtime ./cmd/container-runtime
  install-commands:
  - install -Dm755 bin/amd-ctk '%{install-root}%{bindir}/amd-ctk'
  - install -Dm755 bin/amd-container-runtime '%{install-root}%{bindir}/amd-container-runtime'
  - install -Dm644 LICENSE '%{install-root}%{datadir}/licenses/amd-ctk/LICENSE'
