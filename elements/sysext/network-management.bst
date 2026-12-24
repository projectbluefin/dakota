# Standalone tools only. No NetworkManager replacement or background service.
kind: manual
(@): include/sysext-release.yml
sources:
- kind: tar
  url: kernel_pub:software/network/ethtool/ethtool-7.2.tar.xz
  ref: 44256ddf4631ed08d816b7b8725f4b2e0f05e96b8c7ca64ee5c81449da2b6507
  directory: ethtool
- kind: tar
  url: esnet:iperf/iperf-3.22.1.tar.gz
  ref: de018b5252e2a7068c89fac8b35a295d83334f2b7814aa9532a2a8107b04a4a9
  directory: iperf
- kind: tar
  url: gitlab_files:ipcalc/ipcalc/-/archive/1.0.3/ipcalc-1.0.3.tar.gz
  ref: 451f323764f37ea6057e0ade60a0473938232ab2a92b97ffdc8c4860a8c76cfc
  directory: ipcalc
build-depends:
  (>):
  - freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst
  - freedesktop-sdk.bst:public-stacks/buildsystem-meson.bst
  - freedesktop-sdk.bst:components/libmnl.bst
  - freedesktop-sdk.bst:components/openssl.bst
variables:
  extension: network-management
  # This bundle has three independent upstream versions.
  extension-version: '1.0'
config:
  build-commands:
  - cd ethtool && ./configure --prefix=/usr && make -j%{max-jobs}
  - cd iperf && ./configure --prefix=/usr --disable-shared --enable-static && make -j%{max-jobs}
  - meson setup --wrap-mode=nodownload --buildtype=release -Duse_maxminddb=disabled build ipcalc
  - ninja -C build
  install-commands:
    (>):
    - install -Dm755 -t '%{install-root}%{bindir}' ethtool/ethtool iperf/src/iperf3 build/ipcalc
    - |
      licenses='%{install-root}%{datadir}/licenses/%{extension}'
      install -Dm644 -t "$licenses/ethtool" ethtool/COPYING ethtool/LICENSE
      install -Dm644 -t "$licenses/iperf" iperf/LICENSE
      install -Dm644 -t "$licenses/ipcalc" ipcalc/COPYING
