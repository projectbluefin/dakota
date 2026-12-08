kind: junction

sources:
- kind: git_repo
  url: gnome:gnome-build-meta.git
  track: gnome-51
  ref: 51.1-70-gfae3e8fcaa139b3aeea77a3a60a3d82258af041c
- kind: patch_queue
  path: patches/gnome-build-meta

config:
  options:
    arch: '%{arch}'
    x86_64_v3: false
    # Compile inside each element's own sandbox. Compiler-level remote
    # execution makes buildbox-casd start a second sandbox per source file,
    # which limits the whole execution host to about one compile a second.
    # passthrough also keeps build sandboxes from writing compile results into
    # the shared action cache, unlike upload-local-build. See docs/ci.md.
    recc: passthrough
    (?):
    - arch == 'x86_64' and x86_64_v3:
        x86_64_v3: true

  overrides:
    # This along with the patches is required and has to match what gnome-build-meta is using
    freedesktop-sdk.bst: freedesktop-sdk.bst

    # Replace the element so the OCI image doesn't have any apps
    core/meta-gnome-core-apps.bst: core/meta-gnome-core-apps.bst

    # Override to track bootc ahead of gnome-build-meta upstream (gnome-50 is at v1.12.1)
    # Remove when gnome-50 ships bootc >= v1.15.1 and files are identical
    gnomeos-deps/bootc.bst: gnomeos-deps/bootc.bst

    # Install dnsmasq under %{prefix}; see the element for the exit condition
    freedesktop-sdk-extra.bst:components/dnsmasq.bst: core/dnsmasq.bst

    # Ship the Go distrobox. Without this override gnome-build-meta still
    # pulls in the shell distrobox, which stages over bluefin/distrobox.bst.
    freedesktop-sdk-extra.bst:components/distrobox.bst: bluefin/distrobox.bst

    gnomeos-deps/plymouth-gnome-theme.bst: bluefin/plymouth-bluefin-theme.bst

    # Replace the element so the OCI image generates Bluefin's os-release file
    oci/integration/os-release.bst: oci/os-release.bst

    # Kernel modules: signed in publish builds, plain everywhere else
    gnomeos/initramfs/signed-modules.bst: bluefin/unsigned-modules.bst
    (?):
    - secure_boot_signing == true:
        gnomeos/initramfs/signed-modules.bst: bluefin/signed-modules.bst

    plugins/buildstream-plugins.bst: plugins/buildstream-plugins.bst
    plugins/buildstream-plugins-community.bst: plugins/buildstream-plugins-community.bst
