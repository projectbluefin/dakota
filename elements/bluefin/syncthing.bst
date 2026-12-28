# The release source archive includes the complete Go vendor tree and web UI.
kind: manual

sources:
- kind: tar
  url: github:syncthing/syncthing/releases/download/v2.2.0/syncthing-source-v2.2.0.tar.gz
  ref: 52c5d17cb293e491485f284f4148cb9d0379c68c087179d350ee7bbb993b5540

build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:components/gcc.bst

runtime-depends:
- gnome-build-meta.bst:core-deps/systemd.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ""

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"
  GOFLAGS: "-mod=vendor -buildvcs=false -trimpath"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"
  CGO_ENABLED: "1"
  BUILD_USER: "dakota"
  BUILD_HOST: "buildstream"
  SOURCE_DATE_EPOCH: "1"

config:
  build-commands:
  # The release source archive ships a RELEASE file containing the exact tag;
  # fail loudly if upstream ever drops it rather than building unknown-dev.
  - test -s RELEASE
  - go run build.go --no-upgrade build

  install-commands:
  - install -Dm755 syncthing "%{install-root}%{bindir}/syncthing"
  - install -Dm644 etc/linux-systemd/user/syncthing.service "%{install-root}%{indep-libdir}/systemd/user/syncthing.service"
  # The Quick Settings control starts it on demand. Do not start sharing or
  # generate an identity during image construction or for every login.
  - |
    install -d "%{install-root}%{indep-libdir}/systemd/user-preset"
    printf 'disable syncthing.service\n' > "%{install-root}%{indep-libdir}/systemd/user-preset/80-syncthing.preset"
  - install -Dm644 LICENSE "%{install-root}%{datadir}/licenses/syncthing/LICENSE"
  - "%{install-extra}"
