# TuneD 2.29.0 with its pure-Python dependencies and the Dakota workstation
# profile. Python packages live under /usr/lib/tuned/lib, not system
# site-packages. Host units, D-Bus policy and /etc stay in
# sysext/nvidia-dgx-host.bst; this artifact also carries those files for
# that host element to copy.
kind: manual
build-depends:
- core/sandbox-tools.bst
- freedesktop-sdk.bst:components/sed.bst
sources:
- kind: git_repo
  url: github:redhat-performance/tuned.git
  track: 'v*.*.*'
  exclude:
  - '*-rc*'
  ref: v2.29.0-0-g7e72aef7813cd69357b3e5ebd45bfcd90f018feb
- kind: tar
  url: https://files.pythonhosted.org/packages/6a/45/770eda636216c62be4a06af01c7235923ca0580d72fd3e3178fb01b3ae01/pyudev-0.24.5.tar.gz
  ref: 4e7faaec419b81a902d057568101819f448972c0cf448bb9c22203e4fc6a8eb9
  directory: pyudev
- kind: tar
  url: https://files.pythonhosted.org/packages/e3/c0/fd5b18dde17c1249658521f69598f3252f11d9d7a980c5be8619970646e1/pyinotify-0.9.6.tar.gz
  ref: 9c998a5d7606ca835065cdabc013ae6c66eb9ea76a00a1e3bc6e0cfe2b4f71f4
  directory: pyinotify
- kind: tar
  url: https://cdn.kernel.org/pub/software/libs/python/python-linux-procfs/python-linux-procfs-0.7.4.tar.xz
  ref: 3a15e97b5e19279978e9aab5567416d76b8101f2cc82f95aca0f6f2dade4fbd7
  directory: procfs
- kind: tar
  url: https://files.pythonhosted.org/packages/4e/43/035dfe0cb01687c1940fdc008f46a43c41067e226e862df49327469764a0/pyasyncore-1.0.5.tar.gz
  ref: dd483d5103a6d59b66b86e0ca2334ad43dca732ff23a0ac5d63c88c52510542e
  directory: pyasyncore
variables:
  strip-binaries: ''
config:
  install-commands:
  - |
    set -euo pipefail
    root='%{install-root}'
    tuned="$root/usr/lib/tuned"
    install -d "$tuned/lib" "$tuned/profiles" "$root/usr/bin" \
      "$root/usr/lib/systemd/system" "$root/usr/share/dbus-1/system.d" \
      "$root/usr/share/polkit-1/actions" "$root/usr/lib/tmpfiles.d" \
      "$root/usr/share/licenses/tuned"
    cp -a tuned "$tuned/lib/"
    cp -a pyudev/src/pyudev "$tuned/lib/"
    cp -a pyinotify/python3/pyinotify.py "$tuned/lib/"
    cp -a pyasyncore/asyncore "$tuned/lib/"
    cp -a procfs/procfs "$tuned/lib/"
    cp -a profiles/* "$tuned/profiles/"
    install -Dm644 tuned.py "$tuned/lib/tuned-entry.py"
    install -Dm644 tuned-adm.py "$tuned/lib/tuned-adm-entry.py"
    install -Dm644 tuned-ppd.py "$tuned/lib/tuned-ppd-entry.py"
    install -d "$tuned/profiles/nvidia-base" \
      "$tuned/profiles/dakota-nvidia-workstation" \
      "$tuned/profiles/nvidia-workstation-performance" \
      "$tuned/profiles/nvidia-low-latency"
    cat >"$tuned/profiles/nvidia-base/tuned.conf" <<'EOF'
    [main]
    summary=Base NVIDIA tuning configuration for Project Bluefin

    [cpu]
    governor=performance

    [sysctl]
    vm.max_map_count=2147483642
    fs.inotify.max_user_watches=524288
    fs.inotify.max_user_instances=1024
    net.ipv4.conf.all.arp_announce=2
    net.ipv4.conf.default.arp_announce=2
    net.ipv4.conf.all.arp_ignore=1
    net.ipv4.conf.default.arp_ignore=1
    EOF
    cat >"$tuned/profiles/dakota-nvidia-workstation/tuned.conf" <<'EOF'
    [main]
    summary=Project Bluefin NVIDIA workstation (aligned with nvidia-tuned-profiles 25.10-3)
    include=throughput-performance,nvidia-base

    [sysctl]
    vm.swappiness=10
    kernel.numa_balancing=0
    EOF
    cat >"$tuned/profiles/nvidia-workstation-performance/tuned.conf" <<'EOF'
    [main]
    summary=NVIDIA workstation high-performance profile
    include=dakota-nvidia-workstation
    EOF
    cat >"$tuned/profiles/nvidia-low-latency/tuned.conf" <<'EOF'
    [main]
    summary=NVIDIA low-latency inference and high-throughput networking profile
    include=dakota-nvidia-workstation

    [sysctl]
    vm.swappiness=1
    vm.dirty_ratio=40
    vm.dirty_background_ratio=10
    net.core.rmem_max=268435456
    net.core.wmem_max=268435456
    net.core.rmem_default=67108864
    net.core.wmem_default=67108864
    net.ipv4.tcp_rmem=4096 87380 134217728
    net.ipv4.tcp_wmem=4096 65536 134217728
    net.core.netdev_max_backlog=10000
    net.core.default_qdisc=fq
    net.ipv4.tcp_congestion_control=bbr
    EOF
    for name in tuned tuned-adm tuned-ppd; do
      cat >"$root/usr/bin/$name" <<EOF
    #!/usr/bin/python3 -Es
    import runpy
    import sys
    sys.path.insert(0, '/usr/lib/tuned/lib')
    runpy.run_path('/usr/lib/tuned/lib/${name}-entry.py', run_name='__main__')
    EOF
      chmod 755 "$root/usr/bin/$name"
    done
    sed 's|/usr/sbin/tuned|/usr/bin/tuned|' tuned.service \
      >"$root/usr/lib/systemd/system/tuned.service"
    chmod 644 "$root/usr/lib/systemd/system/tuned.service"
    sed 's|/usr/sbin/tuned-ppd|/usr/bin/tuned-ppd|' tuned/ppd/tuned-ppd.service \
      >"$root/usr/lib/systemd/system/tuned-ppd.service"
    chmod 644 "$root/usr/lib/systemd/system/tuned-ppd.service"
    install -Dm644 dbus.conf "$root/usr/share/dbus-1/system.d/com.redhat.tuned.conf"
    install -Dm644 com.redhat.tuned.policy "$root/usr/share/polkit-1/actions/com.redhat.tuned.policy"
    install -Dm644 tuned.tmpfiles "$root/usr/lib/tmpfiles.d/tuned.conf"
    install -Dm644 COPYING "$root/usr/share/licenses/tuned/COPYING"
    for lic in pyudev/COPYING pyudev/COPYING.LESSER procfs/COPYING pyinotify/COPYING pyasyncore/LICENSE; do
      if [ -f "$lic" ]; then
        install -Dm644 "$lic" "$root/usr/share/licenses/tuned/$(dirname "$lic")/$(basename "$lic")"
      fi
    done
    chmod -R u=rwX,go=rX "$root/usr/lib/tuned"
