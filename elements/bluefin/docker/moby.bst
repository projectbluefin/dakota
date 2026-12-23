# Docker Engine. It links libsystemd for the journald log driver and runs
# nft for its nftables backend. docker-host.bst supplies the init binary.
kind: manual

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:components/gcc.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/systemd.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/systemd-libs.bst

variables:
  strip-binaries: ""

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"
  GOFLAGS: "-mod=vendor -trimpath -buildvcs=false"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"
  CGO_ENABLED: "1"

config:
  build-commands:
  - |
    tag="$(git describe --tags --always --match 'docker-v*')"
    go build -buildmode=pie -tags "grpcnotrace nri_no_wasm journald" \
      -ldflags "-s -w -X github.com/moby/moby/v2/dockerversion.Version=${tag#docker-v} -X github.com/moby/moby/v2/dockerversion.GitCommit=$(git rev-parse --short HEAD)" \
      ./cmd/dockerd
    CGO_ENABLED=0 go build -ldflags "-s -w" ./cmd/docker-proxy
  install-commands:
  - install -Dm755 -t "%{install-root}%{bindir}" dockerd docker-proxy
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/moby" LICENSE NOTICE
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:moby/moby.git
  track: 'docker-v*'
  exclude:
  - '*-rc*'
  - '*-beta*'
  ref: docker-v29.10.2-0-gd47b4722349508a1cdad9fe684a649feedec33de
