# Docker built from source. The units, the docker group and the init binary
# belong to the host (sysext/docker-host.bst).
kind: manual
(@): include/sysext-release.yml
(?):
- arch != 'x86_64':
    (!): The local Docker catalog is for x86_64
build-depends:
  (>):
  - bluefin/docker/moby.bst
  - bluefin/docker/docker-cli.bst
  - bluefin/docker/containerd.bst
  - bluefin/docker/runc.bst
  - bluefin/docker/compose.bst
  - bluefin/docker/buildx.bst
  - freedesktop-sdk.bst:components/sed.bst
variables:
  extension: docker
  # Fourth component is the bundle revision, not part of Docker's version.
  # Raise it when anything but the engine version changes.
  extension-version: '$(cat docker.version).1'
config:
  build-commands:
  - |
    dockerd --version | sed -n 's/^Docker version \([0-9.]*\),.*/\1/p' >docker.version
    test -s docker.version
  install-commands:
    (>):
    - |
      usr='%{install-root}/usr'
      cd /usr
      install -Dm755 -t "$usr/bin" bin/docker bin/dockerd bin/docker-proxy \
        bin/containerd bin/containerd-shim-runc-v2 bin/ctr bin/runc
      install -Dm755 -t "$usr/libexec/docker/cli-plugins" \
        libexec/docker/cli-plugins/docker-compose libexec/docker/cli-plugins/docker-buildx
      mkdir -p "$usr/share/licenses/%{extension}"
      for name in moby docker-cli containerd runc docker-compose docker-buildx; do
        cp -a "share/licenses/$name" "$usr/share/licenses/%{extension}/"
      done
      chmod -R u=rwX,go=rX "$usr/share"
