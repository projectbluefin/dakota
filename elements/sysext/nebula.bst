# Upstream's binary archive does not include the MIT license.
kind: manual
(@): include/sysext-release.yml
sources:
- kind: tar
  base-dir: ''
  (?):
  - arch == "x86_64":
      url: github_files:slackhq/nebula/releases/download/v1.12.0/nebula-linux-amd64.tar.gz
      ref: 44bf6ae565cf7e5391ca49e8c5f9e3b825755c385eacf79a1f0d28a0b7d3fe51
  - arch == "aarch64":
      url: github_files:slackhq/nebula/releases/download/v1.12.0/nebula-linux-arm64.tar.gz
      ref: 1279bdde8ccaa0e8c0f90276a295cb471a1d10b5a5308d68d3ed519803df503a
- kind: remote
  url: github-raw:slackhq/nebula/v1.12.0/LICENSE
  ref: aefd0cce553f24945ce1c692c3c4f9fda581f078ba82977845715cd18565b3bd
- kind: local
  path: files/sysext-catalog/nebula.service
variables:
  extension: nebula
  extension-version: '$(cat nebula.version)'
  extension-reload-manager: '1'
config:
  build-commands:
  - |
    output=$(./nebula -version)
    version=${output#Version: }
    case "$version" in ''|*[!0-9.]*) exit 1;; esac
    printf '%s\n' "$version" >nebula.version
  install-commands:
    (>):
    - install -Dm755 -t "%{install-root}%{bindir}" nebula nebula-cert
    - install -Dm644 LICENSE "%{install-root}%{datadir}/licenses/nebula/LICENSE"
    - install -Dm644 -t "%{install-root}%{indep-libdir}/systemd/system" nebula.service
