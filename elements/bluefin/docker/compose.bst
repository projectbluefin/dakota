# The "docker compose" plugin. Upstream does not vendor its Go modules, so
# files/scripts/generate_go_sources.py pins them for the release below.
kind: manual

(@): include/docker-compose-modules.yml
sources:
  (<):
  - kind: git_repo
    url: github:docker/compose.git
    track: 'v*'
    exclude:
    - '*-rc*'
    - '*-beta*'
    ref: v5.8.1-0-g60046ef6022f64924562cb01806aaee0353ea5a1
  - kind: local
    path: files/docker/compose-modules/modules.txt
    directory: vendor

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
    go build -ldflags "-s -w -X github.com/docker/compose/v5/internal.Version=$(git describe --tags --always)" \
      -o docker-compose ./cmd
  install-commands:
  - install -Dm755 -t "%{install-root}%{libexecdir}/docker/cli-plugins" docker-compose
  - install -Dm644 -t "%{install-root}%{datadir}/licenses/docker-compose" LICENSE NOTICE
  - "%{install-extra}"
