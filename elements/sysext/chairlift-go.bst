# Build-only: ChairLift, updex and std require Go 1.27.5. Bootstrap with
# the SDK's 1.27.4; switch back to components/go.bst once it catches up.
kind: manual

sources:
- kind: tar
  url: go_downloads:go1.27.5.src.tar.gz
  ref: 72b8bac669666b1a72706f0703babf8936f316183afd4cdc479adb2a59b34779

build-depends:
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst

environment:
  GOROOT_BOOTSTRAP: "%{libdir}/go"
  CGO_ENABLED: "0"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"

variables:
  strip-binaries: ""

config:
  build-commands:
  - cd src && bash make.bash
  install-commands:
  - |
    install -d "%{install-root}%{libdir}/go/pkg" "%{install-root}%{bindir}"
    cp -r VERSION bin src "%{install-root}%{libdir}/go/"
    cp -r pkg/include pkg/tool "%{install-root}%{libdir}/go/pkg/"
    ln -s "../%{lib}/go/bin/go" "%{install-root}%{bindir}/go"
