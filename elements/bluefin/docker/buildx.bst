# The "docker buildx" plugin.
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
    pkg=github.com/docker/buildx
    go build -ldflags "-s -w -X ${pkg}/version.Version=$(git describe --tags --always) -X ${pkg}/version.Revision=$(git rev-parse HEAD) -X ${pkg}/version.Package=${pkg}" \
      -o docker-buildx ./cmd/buildx
  install-commands:
  - install -Dm755 -t "%{install-root}%{libexecdir}/docker/cli-plugins" docker-buildx
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/docker-buildx" LICENSE
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:docker/buildx.git
  track: 'v*'
  exclude:
  - '*-rc*'
  ref: v0.39.1-0-g334b63fe2bb0f0e89a8fd067704a0d113f57ec25
