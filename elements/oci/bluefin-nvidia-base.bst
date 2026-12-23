# The NVIDIA image without its boot layer. Nothing here depends on
# secure_boot_signing, so publish pulls this artifact from the cache that
# build.yml filled. oci/bluefin-nvidia.bst adds the kernel, NVIDIA modules,
# initramfs and Secure Boot pieces as one top layer (see
# oci/layers/bluefin-nvidia-boot-stack.bst); depmod runs there, not here.
kind: script

build-depends:
  - gnome-build-meta.bst:freedesktop-sdk.bst:components/fakecap.bst
  - gnome-build-meta.bst:freedesktop-sdk.bst:components/oci-builder.bst
  - freedesktop-sdk.bst:components/glib.bst
  - freedesktop-sdk.bst:components/man-db.bst
  - gnome-build-meta.bst:core-deps/dconf.bst
  - gnome-build-meta.bst:freedesktop-sdk.bst:vm/prepare-image.bst
  - oci/layers/bluefin-nvidia-init-scripts.bst
  - filename: oci/bluefin-base.bst
    config:
      location: /parent
  - filename: oci/layers/bluefin-nvidia.bst
    config:
      location: /layer
  - filename: oci/chunkah/bluefin-nvidia.bst
    config:
      location: /ownership
  - filename: oci/chunkah-metadata-tool.bst
    config:
      location: /ownership-tool

environment:
  LD_PRELOAD: /usr/libexec/fakecap/fakecap.so
  FAKECAP_DB: /fakecap

variables:
  # Distinct from the default Bluefin seed so the two variants don't
  # share machine IDs / partition UUIDs when both are deployed.
  sysroot-seed: 7f9c5d11-3a26-4b9e-8e21-1d4f3f9e2c57
  # Baked into org.opencontainers.image.ref.name: the `bootc upgrade`
  # origin. Gaming gets its own repo since tags are release channels.
  image-repo: dakota-nvidia
  ownership-variant: nvidia
  (?):
  - gaming == true:
      image-repo: dakota-nvidia-gaming
      ownership-variant: nvidia-gaming

config:
  commands:
    - mkdir /fakecap
    - |
      python3 /ownership-tool/ownership-tool/ownership_metadata.py verify-basis \
        --root /layer --basis /ownership/ownership/basis.json

    - |
      prepare-image.sh \
         --sysroot /layer \
         --initscripts /initial_scripts \
         --seed "%{sysroot-seed}" \
         --noroot --noboot --nodepmod >/dev/null

    - |
      systemd-sysusers --root /layer

    - |
      glib-compile-schemas /layer/usr/share/glib-2.0/schemas

    # bootc images must not have both /etc and /usr/etc.
    - |
      if [ -d /layer/usr/etc ]; then
        mkdir -p /layer/etc
        cp -a /layer/usr/etc/. /layer/etc/
        rm -rf /layer/usr/etc
      fi

    - |
      dconf update /layer/etc/dconf/db

    # Pre-build the man-db index cache for /usr/share/man (and /usr/man when
    # present) into /usr/lib/dakota/man-db and let systemd-tmpfiles copy it
    # into /var/cache/man when empty so `man -k` works on fresh installs.
    # MAN_DISABLE_SECCOMP=1 avoids seccomp/fakecap friction inside the sandbox.
    - |
      MANDB_CACHE=/layer/usr/lib/dakota/man-db
      MANDB_CONF="$(mktemp)"
      mkdir -p "$MANDB_CACHE"
      cat > "$MANDB_CONF" <<EOF
      MANDATORY_MANPATH /layer/usr/man
      MANDATORY_MANPATH /layer/usr/share/man
      MANDB_MAP /layer/usr/man ${MANDB_CACHE}/fsstnd
      MANDB_MAP /layer/usr/share/man ${MANDB_CACHE}
      SECTION 1 n l 8 3 0 2 3type 5 4 9 6 7
      EOF
      MAN_DISABLE_SECCOMP=1 mandb -C "$MANDB_CONF" --create --no-straycats --quiet /layer/usr/share/man
      if [ -d /layer/usr/man ]; then
        mkdir -p "${MANDB_CACHE}/fsstnd"
        MAN_DISABLE_SECCOMP=1 mandb -C "$MANDB_CONF" --create --no-straycats --quiet /layer/usr/man
      fi
      rm -f "$MANDB_CONF"
      find "$MANDB_CACHE" -type d -name 'cat*' -empty -delete
      if [ ! -s "${MANDB_CACHE}/index.db" ]; then
        echo "FATAL: pre-built man-db index is missing or empty at ${MANDB_CACHE}/index.db" >&2
        exit 1
      fi
      cat > /layer/usr/lib/tmpfiles.d/man-db.conf <<'EOF'
      C /var/cache/man 0755 root root a:1w /usr/lib/dakota/man-db
      x /var/cache/man/index*
      x /var/cache/man/*/index*
      EOF

    - |
      # FDSDK's Mesa merge path must stay a symlink so libgbm sees both
      # Mesa's DRI backend and NVIDIA's backend on hybrid systems.
      GBM_DIR="/layer%{libdir}/GL/lib/gbm"
      if [ ! -L "$GBM_DIR" ]; then
        echo "FATAL: $GBM_DIR is not the FDSDK Mesa merge symlink" >&2
        exit 1
      fi
      for backend in dri_gbm.so nvidia-drm_gbm.so; do
        if [ ! -e "$GBM_DIR/$backend" ]; then
          echo "FATAL: GBM backend $GBM_DIR/$backend is missing" >&2
          exit 1
        fi
      done

    # The boot layer owns every kernel module and runs depmod over them
    # without this root, so the base may hold neither modules (they would
    # skip signing and depmod, which breaks lockdown and Easy Anti-Cheat)
    # nor depmod configuration (the boot layer's depmod would ignore it).
    - |
      if [ -n "$(find /layer/usr/lib/modules -mindepth 1 -print -quit 2>/dev/null)" ]; then
        echo "FATAL: the base image has files under /usr/lib/modules; kernel modules belong in the boot layer" >&2
        find /layer/usr/lib/modules -mindepth 1 | head -n 20 >&2
        exit 1
      fi
      for dir in /layer/usr/lib/depmod.d /layer/etc/depmod.d; do
        if [ -n "$(find "$dir" -mindepth 1 -print -quit 2>/dev/null)" ]; then
          echo "FATAL: $dir is not empty; the boot layer's depmod cannot see base configuration" >&2
          exit 1
        fi
      done

    - |
      cd "%{install-root}"
      build-oci <<EOF
      mode: oci
      gzip: disabled
      images:
      - os: linux
        architecture: "%{go-arch}"
        parent:
          image: /parent
        layer: /layer
        comment: "Import Bluefin + NVIDIA layer"
        config:
          Labels:
            'com.github.containers.toolbox': 'true'
            'org.opencontainers.image.title': 'Bluefin NVIDIA'
            'org.opencontainers.image.description': 'A custom GNOME-based desktop image with NVIDIA proprietary driver'
            'org.opencontainers.image.vendor': 'Project Bluefin'
            'org.opencontainers.image.licenses': 'Apache-2.0 AND LicenseRef-NVIDIA-SLA'
            'org.opencontainers.image.url': 'https://projectbluefin.io'
            'org.opencontainers.image.source': 'https://github.com/projectbluefin/dakota'
            'containers.bootc': '1'
        index-annotations:
          'org.opencontainers.image.ref.name': 'ghcr.io/projectbluefin/%{image-repo}:latest'
      EOF

    # The NVIDIA compose layer is a full-root superset. Snapshot the completed
    # parent+child OCI archive directly so parent overlays and whiteouts cannot
    # drift from the sidecar.
    - |
      python3 /ownership-tool/ownership-tool/ownership_metadata.py finalize-oci \
        --layout "%{install-root}" --root /layer \
        --basis /ownership/ownership/basis.json \
        --arch "%{go-arch}" --variant "%{ownership-variant}" \
        --output /ownership/final.json
      mkdir -p "%{install-root}/.dakota"
      cp /ownership/final.json "%{install-root}/.dakota/ownership-final.json"
