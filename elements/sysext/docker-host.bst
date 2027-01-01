# The parts of Docker that must exist before its extension merges: the units,
# their preset and the group that owns the socket. The units stay inactive
# until the extension is selected, and nothing enables them.
kind: manual
sources:
- kind: local
  path: files/docker
build-depends:
- core/sandbox-tools.bst
runtime-depends:
- freedesktop-sdk.bst:components/ca-certificates.bst
- freedesktop-sdk.bst:components/catatonit.bst
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/kmod.bst
- freedesktop-sdk.bst:components/libseccomp.bst
- freedesktop-sdk.bst:components/nftables.bst
- freedesktop-sdk.bst:components/procps.bst
- freedesktop-sdk.bst:components/systemd.bst
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    lib='%{install-root}%{indep-libdir}'
    install -Dm644 -t "$lib/systemd/system" docker.service docker.socket containerd.service
    install -Dm644 80-docker.preset "$lib/systemd/system-preset/80-docker.preset"
    install -Dm644 docker-sysusers.conf "$lib/sysusers.d/docker.conf"
