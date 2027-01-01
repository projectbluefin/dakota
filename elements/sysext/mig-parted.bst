# nvidia-mig-parted v0.15.2 (MIG Partition Editor) from vendored Go sources.
kind: manual

(?):
- arch != 'x86_64':
    (!): nvidia-mig-parted requires x86_64

sources:
- kind: git_repo
  url: github:NVIDIA/mig-parted.git
  track: v*.*.*
  exclude:
  - "*rc*"
  ref: v0.15.2-0-ge5488456142d04d27bf32520ee8e88d2e07d49c3

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

environment:
  GOROOT: "%{libdir}/go"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"
  GOFLAGS: "-mod=vendor"

variables:
  strip-binaries: ''
  local_ldflags: -Wl,-z,lazy

config:
  build-commands:
  - |
    go build -ldflags "-extldflags=-Wl,-z,lazy -s -w -X github.com/NVIDIA/mig-parted/internal/info.version=0.15.2 -X github.com/NVIDIA/mig-parted/internal/info.gitCommit=e5488456" \
      -o nvidia-mig-parted ./cmd/nvidia-mig-parted
  install-commands:
  - install -Dm755 nvidia-mig-parted "%{install-root}%{bindir}/nvidia-mig-parted"
  - install -Dm644 deployments/systemd/config-default.yaml "%{install-root}/usr/share/nvidia-mig-manager/config-default.yaml"
  - install -Dm644 LICENSE "%{install-root}/usr/share/licenses/mig-parted/LICENSE"
  - install -Dm644 THIRD_PARTY_NOTICES.md "%{install-root}/usr/share/licenses/mig-parted/THIRD_PARTY_NOTICES.md"
