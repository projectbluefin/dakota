kind: manual

description: |
  Lets containers made before Dakota moved to AppArmor start.

  Distrobox adds a volume on /sys/fs/selinux to each box it creates while that
  directory exists. The kernel only creates it when SELinux is active, and
  nothing can create it afterwards, so those boxes fail to start with "mkdir
  /sys/fs/selinux: Permission denied". Podman cannot remove a volume from an
  existing container.

  This hook drops that one mount from the configuration podman hands to the
  runtime. The container itself is not changed, so it still starts after a
  rollback. A failing hook stops the container, so the filter is run here.
  It is not in podman's default hook folder, where it would break every
  "podman build" as root; 50-dakota-hooks.conf points podman to it.
  See --hooks-dir in podman(1), and oci-hooks(5).

build-depends:
- core/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:components/jq.bst
- freedesktop-sdk.bst:components/podman.bst

variables:
  strip-binaries: ""
  hook: "%{datadir}/containers/dakota-hooks.d/50-drop-selinuxfs-mount.json"

config:
  install-commands:
  - |
    install -Dm644 50-drop-selinuxfs-mount.json "%{install-root}%{hook}"
    install -Dm644 50-dakota-hooks.conf \
      "%{install-root}%{datadir}/containers/containers.conf.d/50-dakota-hooks.conf"

  - |
    # Run the hook's own command: only the SELinux mount goes, numbers above
    # 2^53 keep their value, and a container without mounts passes through.
    filter() { "$(jq -r .hook.path "%{install-root}%{hook}")" "$(jq -r '.hook.args[1]' "%{install-root}%{hook}")" "$(jq -r '.hook.args[2]' "%{install-root}%{hook}")"; }
    out="$(echo '{"mounts":[{"destination":"/sys"},{"destination":"/sys/fs/selinux"}],"limit":18446744073709551615}' | filter)"
    test "${out}" = '{"mounts":[{"destination":"/sys"}],"limit":18446744073709551615}'
    test "$(echo '{"a":1}' | filter)" = '{"a":1}'

sources:
- kind: local
  path: files/podman
