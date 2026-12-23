# The release series is the one moby's Dockerfile pins as RUNC_VERSION.
# Upstream's libpathrs tag is left out: the SDK has no libpathrs, and runc
# falls back to its Go implementation.
kind: manual

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:components/gcc.bst
- freedesktop-sdk.bst:components/pkg-config.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/libseccomp.bst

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
    go build -buildmode=pie -tags "seccomp urfave_cli_no_docs" \
      -ldflags "-s -w -X main.gitCommit=$(git describe --long --always)" -o runc .
  install-commands:
  - install -Dm755 -t "%{install-root}%{bindir}" runc
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/runc" LICENSE NOTICE
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:opencontainers/runc.git
  track: 'v1.5.*'
  exclude:
  - '*-rc*'
  ref: v1.5.3-0-g46365c62967c76a765a5e347f48f0c7b3b571fe9
