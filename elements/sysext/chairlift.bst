# Experimental catalog host only. Build the UI and both PolicyKit helpers
# together; the regular image still pairs its helper with the Homebrew cask.
kind: manual

(@): include/chairlift-modules.yml
sources:
  (<):
  - kind: git_repo
    url: github:projectbluefin/chairlift.git
    ref: v26.12.9-26-g9a6b76591cb9e9e78673a34c9a4b6ca15abfea84
  - kind: patch_queue
    path: patches/chairlift
  - kind: local
    path: files/chairlift/modules.txt
    directory: vendor

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- sysext/chairlift-go.bst

depends:
- freedesktop-sdk.bst:components/polkit.bst

variables:
  strip-binaries: ""

environment:
  GOROOT: "%{libdir}/go"
  GOARCH: "%{go-arch}"
  CGO_ENABLED: "0"
  GOFLAGS: "-mod=vendor -buildvcs=false -trimpath"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"

config:
  build-commands:
  - go test -run '^Test(Catalog|Stream)' ./internal/updexhelper ./internal/helperexec
  install-commands:
  - make install PREFIX="%{prefix}" DESTDIR="%{install-root}"
  - |
    # common.bst owns these. Keep the existing bootc authorization policy.
    rm "%{install-root}%{datadir}/chairlift/config.yml" \
       "%{install-root}%{datadir}/polkit-1/actions/io.projectbluefin.chairlift.bootc.policy"
    # Do not launch a different build from a user's Homebrew PATH.
    sed -i 's|^Exec=chairlift-wrapper$|Exec=%{bindir}/chairlift-wrapper|' \
      "%{install-root}%{datadir}/applications/io.projectbluefin.chairlift.desktop"
    sed -i 's|^exec chairlift |exec %{bindir}/chairlift |' "%{install-root}%{bindir}/chairlift-wrapper"
    install -Dm644 LICENSE "%{install-root}%{datadir}/licenses/chairlift/LICENSE"
  - "%{install-extra}"
