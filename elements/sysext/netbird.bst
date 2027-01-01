# Client only. Do not install the upstream UI, server or enrollment scripts.
kind: manual
(@): include/sysext-release.yml
sources:
- kind: tar
  base-dir: ''
  (?):
  - arch == "x86_64":
      url: github_files:netbirdio/netbird/releases/download/v0.85.2/netbird_0.85.2_linux_amd64.tar.gz
      ref: 1bc4c4c2349919c64a3686df5c92ce4dd562a1d612d43d2af55035c656d0bf00
  - arch == "aarch64":
      url: github_files:netbirdio/netbird/releases/download/v0.85.2/netbird_0.85.2_linux_arm64.tar.gz
      ref: 121dc48ff07169745eba05af2466d2fdb554266d347ea5a7fcfd72a9175968b9
- kind: local
  path: files/sysext-catalog/netbird.service
variables:
  extension: netbird
  extension-version: '$(cat netbird.version)'
  extension-reload-manager: '1'
config:
  build-commands:
  - |
    version=$(HOME=/tmp ./netbird version)
    case "$version" in ''|*[!0-9.]*) exit 1;; esac
    printf '%s\n' "$version" >netbird.version
  install-commands:
    (>):
    - install -Dm755 -t "%{install-root}%{bindir}" netbird
    - install -Dm644 -t "%{install-root}%{datadir}/licenses/netbird" LICENSE LICENSES/*.txt
    - install -Dm644 -t "%{install-root}%{indep-libdir}/systemd/system" netbird.service
