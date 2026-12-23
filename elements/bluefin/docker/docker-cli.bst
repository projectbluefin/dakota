# The docker command.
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
  # Upstream keeps its module files under these names on purpose.
  - |
    cp vendor.mod go.mod
    cp vendor.sum go.sum
    tag="$(git describe --tags --always)"
    go build -ldflags "-s -w -X github.com/docker/cli/cli/version.Version=${tag#v} -X github.com/docker/cli/cli/version.GitCommit=$(git rev-parse --short HEAD)" \
      ./cmd/docker
  install-commands:
  - install -Dm755 -t "%{install-root}%{bindir}" docker
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/docker-cli" LICENSE NOTICE
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:docker/cli.git
  track: 'v*'
  exclude:
  - '*-rc*'
  - '*-beta*'
  ref: v29.10.2-0-g57d3ebd50e85d419aea23dcbab0d012e0863e930
