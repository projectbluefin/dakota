# The default image without its boot layer. Nothing here depends on
# secure_boot_signing, so publish pulls this artifact from the cache that
# build.yml filled. oci/bluefin.bst adds the kernel, initramfs and Secure
# Boot pieces as one top layer (see oci/layers/boot-stack.bst); depmod runs
# there, not here.
kind: script

build-depends:
  - gnome-build-meta.bst:freedesktop-sdk.bst:components/fakecap.bst
  - gnome-build-meta.bst:freedesktop-sdk.bst:components/oci-builder.bst
  - freedesktop-sdk.bst:components/glib.bst
  - freedesktop-sdk.bst:components/man-db.bst
  - gnome-build-meta.bst:core-deps/dconf.bst
  - gnome-build-meta.bst:freedesktop-sdk.bst:vm/prepare-image.bst
  - oci/layers/bluefin-init-scripts.bst
  - filename: oci/layers/bluefin.bst
    config:
      location: /layer
  - filename: oci/chunkah/bluefin.bst
    config:
      location: /ownership
  - filename: oci/chunkah-metadata-tool.bst
    config:
      location: /ownership-tool
  - filename: oci/mandb-prebuild-tool.bst
    config:
      location: /mandb-tool

(?):
- sysext_graphics or (sysext_experimental and not sysext_bootstrap):
    build-depends:
      (>):
      - filename: sysext/graphics-profile.bst
        config:
          location: /graphics

environment:
  LD_PRELOAD: /usr/libexec/fakecap/fakecap.so
  FAKECAP_DB: /fakecap

variables:
  sysroot-seed: b57666f6-0fe5-4310-adff-f256936d164d
  # Baked into org.opencontainers.image.ref.name: the `bootc upgrade`
  # origin. Gaming gets its own repo since tags are release channels.
  image-repo: dakota
  image-tag: latest
  ownership-variant: default
  final-ldconfig: ldconfig -r /layer -f /layer/etc/ld.so.conf
  (?):
  - sysext_graphics or (sysext_experimental and not sysext_bootstrap):
      # Compose integration prunes dangling links. Add the OS paths after
      # that pass, then rebuild the cache without deleting links to /run.
      # The runtime DDI already contains its own SONAME links.
      final-ldconfig: |
        python3 - <<'PY'
        from pathlib import Path
        import os, shutil
        src = Path('/graphics/host')
        for path in sorted(src.rglob('*')):
            dest = Path('/layer') / path.relative_to(src)
            if not path.is_symlink() and path.is_dir() and not dest.is_symlink():
                dest.mkdir(exist_ok=True)
            elif os.path.lexists(dest):
                raise SystemExit(f'Graphics path collides with host: {dest}')
            else:
                shutil.copy2(path, dest, follow_symlinks=False)
        PY
        # Only disposable VMs use a second OpenPGP identity.
        if [ -f /graphics/graphics.gpg ]; then
          cat /graphics/graphics.gpg >> /layer/etc/systemd/import-pubring.gpg
        fi
        ldconfig -X -r /layer -f /layer/etc/ld.so.conf
  - sysext_test != 'off':
      image-tag: sysext-test
  - sysext_test == 'ogc':
      image-repo: dakota-ogc
      ownership-variant: ogc
  - gaming == true:
      image-repo: dakota-gaming
      ownership-variant: gaming
  - sysext_bootstrap:
      image-tag: sysext-bootstrap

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
    # /usr/etc is an ostree implementation detail generated client-side;
    # the image should only ship /etc.
    - |
      if [ -d /layer/usr/etc ]; then
        mkdir -p /layer/etc
        cp -a /layer/usr/etc/. /layer/etc/
        rm -rf /layer/usr/etc
      fi

    - |
      dconf update /layer/etc/dconf/db

    # Pre-build the man-db index cache into /usr/lib/dakota/man-db and seed
    # /var/cache/man via tmpfiles.d so `man -k` works on fresh installs.
    - |
      sh /mandb-tool/prebuild-mandb.sh /layer

    - |
      # Rebuild the shared library linker cache for the sysroot.
      # Without this, any SO version bump (e.g. Mesa libgallium, Pipewire)
      # leaves /etc/ld.so.cache stale after a `bootc switch`. The stale
      # cache causes dlopen() failures for the new SO name — silently
      # breaking the component on first boot with no obvious error.
      #
      # Reproducer: PR #497 junction bump Mesa 26.0.5 → 26.0.6 caused
      # GNOME Shell "No GPUs found" boot loop (GDM never started).
      # Root cause: dri_gbm.so has no RPATH and relied on the linker
      # cache to find libgallium-26.0.6.so, which was not yet in
      # /etc/ld.so.cache on the deployed system.
      %{final-ldconfig}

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
        layer: /layer
        comment: "Import Bluefin layer"
        config:
          Labels:
            'com.github.containers.toolbox': 'true'
            'org.opencontainers.image.title': 'Bluefin'
            'org.opencontainers.image.description': 'A custom GNOME-based desktop image'
            'org.opencontainers.image.vendor': 'Project Bluefin'
            'org.opencontainers.image.licenses': 'Apache-2.0'
            'org.opencontainers.image.url': 'https://projectbluefin.io'
            'org.opencontainers.image.source': 'https://github.com/projectbluefin/dakota'
            'containers.bootc': '1'
        index-annotations:
          'org.opencontainers.image.ref.name': 'ghcr.io/projectbluefin/%{image-repo}:%{image-tag}'
      EOF

    # build-oci normalizes generated metadata. Bind ownership to the completed
    # archive, not its pre-packaging source tree.
    - |
      python3 /ownership-tool/ownership-tool/ownership_metadata.py finalize-oci \
        --layout "%{install-root}" --root /layer \
        --basis /ownership/ownership/basis.json \
        --arch "%{go-arch}" --variant "%{ownership-variant}" \
        --output /ownership/final.json
      mkdir -p "%{install-root}/.dakota"
      cp /ownership/final.json "%{install-root}/.dakota/ownership-final.json"
