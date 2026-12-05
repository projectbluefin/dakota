# Override: distrobox next branch (Go port).
# Replaces gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/distrobox.bst (shell-based)
# through the junction override in elements/gnome-build-meta.bst. Listing this
# element in bluefin/deps.bst is not enough: the shell element stays in the
# graph and overwrites this one.
#
# distrobox-export, distrobox-host-exec and distrobox-init are embedded in the
# binary and copied into containers, so they are not installed on the host.
# Tracks 89luca89/distrobox:next — the full Go rewrite.
kind: manual

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/go.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

runtime-depends:
- freedesktop-sdk.bst:components/podman.bst

variables:
  strip-binaries: ""

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"

config:
  build-commands:
  - mv -vf modules.txt vendor/modules.txt
  - CGO_ENABLED=0 go build -mod=vendor -ldflags="-s -w" -o ./bin/distrobox ./cmd/distrobox

  install-commands:
  - install -Dm755 ./bin/distrobox "%{install-root}%{bindir}/distrobox"
  - |
    for cmd in assemble create enter ephemeral generate-entry list ls rm stop upgrade; do
      ln -sf distrobox "%{install-root}%{bindir}/distrobox-${cmd}"
    done
  - install -Dm644 completions/bash/distrobox "%{install-root}%{datadir}/bash-completion/completions/distrobox"
  - install -Dm644 completions/zsh/_distrobox "%{install-root}%{datadir}/zsh/site-functions/_distrobox"
  - install -d "%{install-root}%{mandir}/man1"
  - install -m644 man/man1/*.1 "%{install-root}%{mandir}/man1/"
  - |
    # Icon used by the desktop entries distrobox generates.
    install -Dm644 icons/terminal-distrobox-icon.svg "%{install-root}%{datadir}/icons/hicolor/scalable/apps/terminal-distrobox-icon.svg"
    for png in icons/hicolor/*/apps/terminal-distrobox-icon.png; do
      install -Dm644 "${png}" "%{install-root}%{datadir}/${png}"
    done
  - "%{install-extra}"

sources:
- kind: git_repo
  url: github:89luca89/distrobox.git
  track: next
  ref: 1.8.2.5-192-gc7478fdf5fa38fc7d07c4546e2684fa4a2dfe3b8

- kind: local
  path: files/distrobox/modules.txt

- kind: go_module
  url: github:davecgh/go-spew.git
  module: github.com/davecgh/go-spew
  ref:
    go-version: v1.1.1
    git-ref: v1.1.1-0-g8991bc29aa16c548c550c7ff78260e27b9ab7c73
- kind: go_module
  url: github:pmezard/go-difflib.git
  module: github.com/pmezard/go-difflib
  ref:
    go-version: v1.0.0
    git-ref: v1.0.0-0-g792786c7400a136282c1664665ae0a8db921c6c2
- kind: go_module
  url: github:stretchr/testify.git
  module: github.com/stretchr/testify
  ref:
    go-version: v1.11.1
    git-ref: v1.11.1-0-g2a57335dc9cd6833daa820bc94d9b40c26a7917d
- kind: go_module
  url: github:urfave/cli.git
  module: github.com/urfave/cli/v3
  ref:
    go-version: v3.5.0
    git-ref: v3.5.0-0-g495e1d30c76923fbefbc095c0b01f9398529bb67
- kind: go_module
  url: github:go-ini/ini.git
  module: gopkg.in/ini.v1
  ref:
    go-version: v1.67.0
    git-ref: v1.67.0-0-gb2f570e5b5b844226bbefe6fb521d891f529a951
- kind: go_module
  url: github:go-yaml/yaml.git
  module: gopkg.in/yaml.v3
  ref:
    go-version: v3.0.1
    git-ref: v3.0.1-0-gf6f7691b1fdeb513f56608cd2c32c51f8194bf51
