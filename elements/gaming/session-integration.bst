# Dakota's backends for the SteamOS hooks Steam calls in Gaming Mode.
#
# gaming/gamescope-session-steam.bst ships OGC's shims (steamos-update,
# steamos-session-select), which exec a distribution-provided script and do
# nothing useful when it is missing. These are Dakota's:
#
# - /usr/libexec/ogc/os-update: Steam's system update page, backed by uupd.
# - /usr/libexec/os-session-select: "Switch to Desktop" in Steam, and the
#   "Return to Gaming Mode" launcher in GNOME.
# - /usr/libexec/dakota-session-switch: the root helper that makes GDM start
#   the other session without a password. Its polkit action refuses everyone
#   until `ujust toggle-session-switch` opts the machine in; without the
#   opt-in a switch ends at the GDM greeter.
#
# SteamOS and Bazzite implement the session switch with steamos-manager,
# which only drives SDDM. Dakota's display manager is GDM.
kind: manual

sources:
- kind: local
  path: files/gaming-session

build-depends:
- core/sandbox-tools.bst

runtime-depends:
- bluefin/uupd.bst
- freedesktop-sdk.bst:components/polkit.bst
- freedesktop-sdk.bst:components/python3.bst
- gaming/gamescope-session-steam.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -Dm755 os-update "%{install-root}/usr/libexec/ogc/os-update"
    install -Dm755 os-session-select "%{install-root}/usr/libexec/os-session-select"
    install -Dm755 dakota-session-switch "%{install-root}/usr/libexec/dakota-session-switch"
    install -Dm644 -t "%{install-root}%{datadir}/polkit-1/actions" \
      io.projectbluefin.dakota.session-switch.policy
    install -Dm644 -t "%{install-root}%{datadir}/applications" \
      io.projectbluefin.dakota.ReturnToGamingMode.desktop
