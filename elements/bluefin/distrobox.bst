# Override: distrobox 2 (Go port).
# Replaces gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/distrobox.bst (shell-based)
# through the junction override in elements/gnome-build-meta.bst. Listing this
# element in bluefin/deps.bst is not enough: the shell element stays in the
# graph and overwrites this one.
#
# The install layout is upstream's `make install`, which keeps boxes made by
# the shell distrobox working:
# - distrobox-init, distrobox-export and distrobox-host-exec are real files in
#   %{bindir}. Shell-era boxes bind-mount those three host paths, so a box
#   fails to start when one is missing. The binary also uses them, in place of
#   its embedded copies, for the boxes it creates.
# - distrobox-<subcommand> links keep the v1 command names; launchers exported
#   from shell-era boxes run `distrobox-enter`.
#
# The go_module pins and files/distrobox/modules.txt mirror upstream's go.mod
# and the vendor/modules.txt that `go mod vendor` writes for the pinned tag.
kind: manual

build-depends:
- core/sandbox-tools.bst
# The version comes from `git describe`, as in upstream's Makefile.
- freedesktop-sdk.bst:components/git.bst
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
  - |
    version="$(git describe --tags --always)"
    CGO_ENABLED=0 go build -mod=vendor -trimpath -buildvcs=false \
      -ldflags="-s -w -X github.com/89luca89/distrobox/pkg/version.Version=${version}" \
      -o ./bin/distrobox ./cmd/distrobox

  install-commands:
  - install -Dm755 ./bin/distrobox "%{install-root}%{bindir}/distrobox"
  - |
    for cmd in assemble create enter ephemeral generate-entry list ls rm stop upgrade; do
      ln -sf distrobox "%{install-root}%{bindir}/distrobox-${cmd}"
    done
  - |
    for helper in init export host-exec; do
      install -Dm755 "internal/inside-distrobox/assets/distrobox-${helper}" \
        "%{install-root}%{bindir}/distrobox-${helper}"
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
  track: '2.*'
  ref: 2.0.0-rc.5-0-g564aaf9af6ad042bb06e96360a67de6930fa200d

- kind: local
  path: files/distrobox/modules.txt

- kind: go_module
  url: github:stretchr/testify.git
  module: github.com/stretchr/testify
  ref:
    go-version: v1.12.1
    git-ref: v1.12.1-0-g959dbdacf1533e155162811ea90c90117a420463
- kind: go_module
  url: github:urfave/cli.git
  module: github.com/urfave/cli/v3
  ref:
    go-version: v3.14.0
    git-ref: v3.14.0-0-g2f64589904992914a49b1c1869eba269e580bc5d
- kind: go_module
  url: github:yaml/go-yaml.git
  module: go.yaml.in/yaml/v3
  ref:
    go-version: v3.0.5
    git-ref: v3.0.5-0-ge16c7af9361b241fa02d91582fb59ce4954d8afc
- kind: go_module
  url: github:golang/sys.git
  module: golang.org/x/sys
  ref:
    go-version: v0.49.0
    git-ref: v0.49.0-0-gb6b8557e8e2974925aec7a136ba0e323eedc5f43
- kind: go_module
  url: github:golang/term.git
  module: golang.org/x/term
  ref:
    go-version: v0.47.0
    git-ref: v0.47.0-0-g0851034afad912733699827b3bb94436f059797f
- kind: go_module
  url: github:go-ini/ini.git
  module: gopkg.in/ini.v1
  ref:
    go-version: v1.67.3
    git-ref: v1.67.3-0-g360a98b83c8a17f72ea0938b07af630c39ad1b80
