# The release series is the one moby's Dockerfile pins as CONTAINERD_VERSION.
# Without cgo, as upstream's static releases: no btrfs snapshotter.
kind: manual

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/go.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"
  GOFLAGS: "-mod=vendor -trimpath -buildvcs=false"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"
  CGO_ENABLED: "0"

config:
  build-commands:
  - |
    pkg=github.com/containerd/containerd/v2/version
    go build -o _bin/ -tags urfave_cli_no_docs \
      -ldflags "-s -w -X ${pkg}.Version=$(git describe --tags --always) -X ${pkg}.Revision=$(git rev-parse HEAD)" \
      ./cmd/containerd ./cmd/containerd-shim-runc-v2 ./cmd/ctr
  install-commands:
  - install -Dm755 -t "%{install-root}%{bindir}" _bin/containerd _bin/containerd-shim-runc-v2 _bin/ctr
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/containerd" LICENSE NOTICE
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:containerd/containerd.git
  track: 'v2.4.*'
  exclude:
  - '*-rc*'
  - '*-beta*'
  ref: v2.4.3-0-g4c315d1b6e22360ebab31214e9e4302f503988df
