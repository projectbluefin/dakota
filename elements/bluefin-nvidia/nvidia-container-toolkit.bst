kind: manual
description: |
  NVIDIA Container Toolkit and libnvidia-container built in one element:
  nvidia-ctk, nvidia-cdi-hook, nvidia-container-runtime,
  nvidia-container-runtime-hook and nvidia-container-cli for Podman CDI and
  Docker --gpus passthrough. libnvidia-container's Makefile would download
  nvidia-modprobe and libtirpc at build time; both are pinned here as
  BuildStream sources and staged with the stamps its rules expect.

  The driver stays in the graphics deployment image and bootc owns the
  modules; this element only supplies userspace container tooling.

sources:
- kind: git_repo
  url: github:NVIDIA/nvidia-container-toolkit.git
  track: v*.*.*
  exclude:
  - "*rc*"
  ref: v1.20.3-0-g1f7f78de3121d9ac306e3edb700245b2b4fd717b
- kind: tar
  url: https://github.com/NVIDIA/libnvidia-container/archive/refs/tags/v1.20.2.tar.gz
  ref: 1e9c0fb2a495913008a02a9ba498f54f8f1514a3870144c0e35eabe10ed94573
  directory: libnvidia-container
- kind: tar
  url: https://github.com/NVIDIA/nvidia-modprobe/archive/550.54.14.tar.gz
  ref: 5687b0dfa6087dd480ae91e91ff1dca975794e35a2edcf9ec08d8f9cb98ef905
  directory: nvidia-modprobe
- kind: tar
  url: https://downloads.sourceforge.net/project/libtirpc/libtirpc/1.3.2/libtirpc-1.3.2.tar.bz2
  ref: e24eb88b8ce7db3b7ca6eb80115dd1284abc5ec32a8deccfed2224fc2532b9fd
  directory: libtirpc

build-depends:
- freedesktop-sdk.bst:components/go.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/libcap.bst
- freedesktop-sdk.bst:components/libseccomp.bst
- freedesktop-sdk.bst:components/pkg-config.bst
- freedesktop-sdk.bst:components/which.bst
- gnome-build-meta.bst:freedesktop-sdk-extra.bst:components/rpcsvc-proto.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:components/elfutils.bst
- freedesktop-sdk.bst:components/libcap.bst
- freedesktop-sdk.bst:components/libseccomp.bst

environment:
  GOROOT: "%{libdir}/go"
  GOPROXY: "off"
  GOTOOLCHAIN: "local"
  GOFLAGS: "-mod=vendor"

variables:
  local_ldflags: -Wl,-z,lazy

config:
  build-commands:
  - |
    set -euo pipefail
    # Pre-stage the dependencies libnvidia-container's Makefile would fetch.
    # Its recipes have no prerequisites on the stamp files, so an existing
    # stamp makes them a no-op.
    src=libnvidia-container/deps/src/nvidia-modprobe-550.54.14
    mkdir -p "$src"
    cp -a nvidia-modprobe/modprobe-utils "$src/"
    # Apply mk/nvidia-modprobe.patch without needing the patch tool.
    sed -i 's/^static int nvidia_cap_get_device_file_attrs(/int nvidia_cap_get_device_file_attrs(/' \
      "$src/modprobe-utils/nvidia-modprobe-utils.c"
    sed -i '/^int nvidia_cap_get_file_state(const char\* cap_file_path);/a int nvidia_cap_get_device_file_attrs(const char* cap_file_path, int *major, int *minor, char *name);' \
      "$src/modprobe-utils/nvidia-modprobe-utils.h"
    grep -q '^int nvidia_cap_get_device_file_attrs(' "$src/modprobe-utils/nvidia-modprobe-utils.c"
    grep -q 'int nvidia_cap_get_device_file_attrs(const char\* cap_file_path' \
      "$src/modprobe-utils/nvidia-modprobe-utils.h"
    touch "$src/.download_stamp"
    mkdir -p libnvidia-container/deps/src
    cp -a libtirpc "libnvidia-container/deps/src/libtirpc-1.3.2"
    touch libnvidia-container/deps/src/libtirpc-1.3.2/.download_stamp
  - |
    set -euo pipefail
    # libtirpc 1.3.2 relies on pre-C23 K&R prototypes; gcc defaults to gnu23.
    sed -i 's|^export CFLAGS   := |export CFLAGS   := -std=gnu11 |' \
      libnvidia-container/mk/libtirpc.mk
    make -C libnvidia-container -j"%{max-jobs}" \
      CC=gcc WITH_NVCGO=yes WITH_LIBELF=yes WITH_TIRPC=yes WITH_SECCOMP=yes \
      LIB_VERSION=1.20.2 REVISION=1.20.2 \
      prefix=%{prefix} libdir=%{libdir} bindir=%{bindir} \
      all
  - go build -ldflags "-s -w" ./cmd/nvidia-ctk
  - go build -ldflags "-s -w" ./cmd/nvidia-cdi-hook
  - go build -ldflags "-s -w" ./cmd/nvidia-container-runtime
  - go build -ldflags "-s -w" ./cmd/nvidia-container-runtime-hook
  install-commands:
  - |
    set -euo pipefail
    make -C libnvidia-container \
      CC=gcc WITH_NVCGO=yes WITH_LIBELF=yes WITH_TIRPC=yes WITH_SECCOMP=yes \
      LIB_VERSION=1.20.2 REVISION=1.20.2 \
      prefix=%{prefix} libdir=%{libdir} bindir=%{bindir} \
      DESTDIR=%{install-root} LDCONFIG=true \
      install
    root='%{install-root}'
    rm -rf "$root%{includedir}" "$root%{datadir}/doc" "$root%{libdir}/pkgconfig" \
      "$root%{libdir}/libnvidia-container.a" "$root%{libdir}/libnvidia-container.so" \
      "$root%{libdir}/libnvidia-container-go.so" "$root/usr/lib/debug"
    ln -sf libnvidia-container.so.1.20.2 "$root%{libdir}/libnvidia-container.so.1"
    ln -sf libnvidia-container-go.so.1.20.2 "$root%{libdir}/libnvidia-container-go.so.1"
    install -Dm644 -t "$root%{datadir}/licenses/libnvidia-container" \
      libnvidia-container/LICENSE libnvidia-container/COPYING \
      libnvidia-container/COPYING.LESSER libnvidia-container/NOTICE
  - install -Dm644 -t %{install-root}%{datadir}/licenses/nvidia-container-toolkit LICENSE
  - install -Dt %{install-root}%{bindir} -m755 nvidia-ctk nvidia-cdi-hook nvidia-container-runtime nvidia-container-runtime-hook
  - |
    install -Dt %{install-root}%{indep-libdir}/systemd/system -m644 \
            deployments/systemd/nvidia-cdi-refresh.{service,path}
