# Live ISO

The live ISO boots the image's own kernel into a desktop session and installs
by moving that running session onto the target disk. There is no separate
installer environment and no restart between "live" and "installed".

Everything it needs is in this repository: `elements/iso/` and
`files/live-iso/`.

## How it works

The ISO has two partitions, written by `systemd-repart --el-torito=yes`, so
the same file boots as a USB stick and as an optical disc.

| Partition | Content |
|---|---|
| ESP (`DAKOTA`) | The image's boot chain, kernel and initramfs, one loader entry, a small extra initramfs with the live hook, and the Secure Boot certificate for enrolment |
| Seed (`dakota-live`) | A btrfs seed filesystem laid out like a bootc composefs install: the composefs repository, `state/deploy/<id>/` and `/var` |

1. **Live boot.** The loader entry carries `dakota.live` and an optional
   composefs digest (`composefs.digest=?...`), because the seed has no
   fs-verity. The initramfs hook adds a zram device to the read-only seed, so
   the root is writable in memory.
2. **Install.** The installer partitions the disk (ESP plus a root partition,
   by default LUKS sealed to the TPM), adds the root device to the live
   filesystem and removes the zram device and the seed. btrfs moves the data while the session keeps
   running.
3. **Finish.** fs-verity is turned on for every object, the installed loader
   entry requires it, the deployment's `.origin` file is adjusted for the
   detected GPU hardware, and the live user, automatic login and installer files
   are scheduled for removal at the next boot.
4. **Flatpaks.** The ISO carries no Flatpaks. Once the system is on the disk
   the installer runs `flatpak preinstall` as the transient unit
   `dakota-flatpak-preinstall.service`, so the image's preinstalled
   applications download into the running session without a restart. It needs
   a network. The installed system's first boot runs
   `flatpak-preinstall.service`, which installs whatever is still missing.

### Second disk for `/var/home`

When two or more usable disks are attached, the installer offers an optional
**Use a Second Disk for Personal Files** toggle under **Personal Files**. It
partitions the second disk with `systemd-repart` (`Type=linux-generic`,
`Label=var-home`, `Format=btrfs`) and mounts it at `/var/home` via
`/etc/systemd/system/var-home.mount` (ordered `Before=home.mount` so `/home`
follows it). Everything else—including `/var` and the composefs root—stays on
the primary disk, so single-disk installs are unchanged.

- **Early mount and Homebrew:** The daemon waits for `brew-setup.service`,
  copies `/var/home/linuxbrew` to the second disk, and mounts `/var/home` and
  `/home` before `HandOver()` so account setup creates users directly on the
  second disk.
- **Root cleanup:** `_move()` removes the hidden Homebrew copy on the root
  disk, and `cleanup.py` non-recursively bind-mounts `/var` on first boot to
  remove any hidden `live` or `linuxbrew` directory underneath the mount.
- **Encryption:** When disk encryption is enabled, the second disk is formatted
  with LUKS2 using the same recovery key as the system disk (so one recovery
  key unlocks both disks, including the second disk on its own if the system
  disk fails) plus a random keyfile stored on the encrypted root disk
  (`/etc/cryptsetup-keys.d/home.key`, unlocked via `/etc/crypttab` with no
  second prompt).
- **Missing disk behavior:** `var-home.mount` uses `WantedBy=local-fs.target`
  with a 15-second device timeout (`nofail,x-systemd.device-timeout=15s` in
  `/etc/crypttab`, or a `.device.d/timeout.conf` drop-in when unencrypted). If
  the second disk is absent at boot, the system still reaches GDM and
  `dakota-home-disk-check.service` enables a GDM login banner plus console and
  MOTD messages instructing the user to reconnect the disk and restart. Once the
  disk returns, the banner and `/etc/dconf/profile/gdm` are cleared
  automatically.

### Unified NVIDIA ISO

An ISO built from `dakota-nvidia` works on both NVIDIA and non-NVIDIA hardware.
At install time the daemon (`origin.py`) scans `/sys/bus/pci/devices` for PCI
display-class devices (`0x03xxxx`) with vendor `0x10de`:

- **NVIDIA GPU present:** the installed `.origin` file keeps the NVIDIA image
  reference (e.g. `ghcr.io/projectbluefin/dakota-nvidia:testing`).
- **No NVIDIA GPU present:** the installed `.origin` file is rewritten to the
  matching non-NVIDIA image (e.g. `ghcr.io/projectbluefin/dakota:testing`) so
  the first `bootc upgrade` automatically rebases the machine to the lighter
  non-NVIDIA image.

A machine switched this way still runs the NVIDIA image until that first
update is applied and the machine restarts. For that time the installer
(`origin.py`, `hold_nvidia_back`) writes three things into the installed
`/etc`:

- a modprobe deny-list for the NVIDIA modules, which `systemd-modules-load`
  skips without an error, and masks for the NVIDIA units that fail or load
  the driver without the hardware;
- `dakota-nvidia-switch.timer`, which starts `uupd.service` two minutes after
  startup, so the update is staged then and not at the updater's next
  scheduled run;
- `dakota-nvidia-switch-cleanup.service`, which removes all of these files on
  the first start of an image that is not an NVIDIA one. An update carries
  `/etc` over, so nothing else would.

A new unit in the NVIDIA image that fails without the hardware needs an entry
in `NVIDIA_UNITS`. bootc cannot stage the switch from the live session itself:
it looks for the ESP the session was started from, which is the install
media's.

Units that must not run in the live session (updates, Flatpak preinstall, ESP
automounts) are masked through `systemd.mask=` on the live loader entry.
The masks last until the next restart, also after the install, which is why
the installer does not start `flatpak-preinstall.service` itself.

## Building

```bash
just iso                  # from oci/bluefin.bst, for pull requests and local work
just iso IMAGE ORIGIN     # from an exported or published image, for releases
```

Both write `dakota-live.iso`, `dakota-live.json` and
`dakota-live.repart.json` to `.build-iso/`.

`IMAGE` is anything skopeo reads; `ORIGIN` is the reference the installed
system updates from:

```bash
just iso docker://ghcr.io/projectbluefin/dakota:testing ghcr.io/projectbluefin/dakota:testing
```

Release ISOs use the second form. The image BuildStream produces is not the
published one: `just export` squashes it, stamps the version and re-chunks
it. An ISO built from `oci/bluefin.bst` therefore installs a system with
`VERSION_ID=0` whose first update replaces the whole image. Built from the
published image, the installed system is that image, and `bootc upgrade
--check` reports no changes.

In both forms BuildStream supplies the tools: `iso/tools.bst` holds
everything `files/live-iso/build.py` runs. `iso/live.bst` builds with it;
the second form opens it as a sandbox with `bst shell`.

`iso/live.bst` keeps the composefs repository in the sandbox's tmpfs,
because the importer needs `O_TMPFILE` and the build sandbox's root does not
provide it. That build needs about 9 GB of RAM. The second form writes to
`.build-iso/` on disk.

## Limits the build enforces

- **ESP at most 256 MiB.** Firmware that boots the ESP from an optical disc
  can fail above that. The build stops and names the initramfs size when the
  boot files do not fit.
- **No unused space in the seed.** `check-seed.py` runs `btrfs check` on the
  seed and stops the build when the image holds more than 2 GiB that nothing
  uses. The shrink only cuts the image off after its last chunk, so the
  saving from the patch below can be lost without any error.
- **Seed compression.** The default zstd level packs the seed in about a
  minute. `SEED_ZSTD_LEVEL=15` makes the ISO about 0.3 GB smaller and takes
  about eight minutes longer.

## The installer

`iso/installer.bst` builds the installer (a D-Bus service and a GTK
application) and the live session's settings into one tree, and
`build.py` lays that tree into the seed's `/etc` and `/var` and adds the
live user. None of it is in the image. The element also writes
`cleanup-paths`, the list `cleanup.py` works through on the installed
system's first boot to remove those files, itself included.

The live user is a system account (below 1000) marked `SystemAccount=true`
in AccountsService. GDM then still offers initial setup when the live user
logs out, which is how the account is created while the install runs.

The account has no password, and the image's PAM setup refuses an empty one.
So nothing in the live session may ask for a password:

- **Root without a password.** A sudo rule and a polkit rule give the live
  user every right (`data/sudoers-live`, `data/polkit-live.rules`).
  Otherwise GNOME Disks, or anything else that asks an administrator, shows
  a prompt that no answer satisfies. sudo goes by the last rule that
  matches, and the live user is in `wheel`, so the rule's file sorts after
  the image's `wheel`. `build.py` gives the rule its mode (0440), because a
  BuildStream artifact keeps only the executable bit. Both files are in `cleanup-paths`, and the element
  fails to build when they are not.
- **The session comes back.** GDM logs a user in automatically only once
  per boot. A live session that ended, or failed to start, would leave the
  screen on a login prompt the live user cannot pass. GDM's timed login
  starts the session again after five seconds. An install turns both
  logins off and reloads GDM before it hands over: account setup must not
  be interrupted by the live user logging in again.

The service (`daemon.py`) decides everything that matters; the application
only shows it.

- **Who may use it.** Root, or a member of `wheel` in the active local
  session. The service keeps running after the install, on a system that
  has real accounts by then, and it can erase disks and holds the recovery
  key.
- **Which disks.** The service lists them (`disks.py`): the whole disks
  that `systemd-repart` can partition, never the install media, never one
  that is read-only or under 10 GB. A disk "contains data" when it has
  partitions or a filesystem; a partition table without partitions is an
  empty disk, as it is for `systemd-repart` and `bootc`. The service checks
  the chosen disk again before erasing, by name, by the kernel's disk
  sequence number, and by serial number and size, so a disk that took over
  the name in the meantime is refused.
  The application asks for confirmation every time and names the disk.
- **A disk that is in use.** A disk that held a system before carries more
  than filesystems, and the live session activates what it finds: volume
  groups, RAID arrays, swap. The desktop mounts a partition the user opens
  in Files. Any of them keeps the kernel from letting go of a partition.
  The service takes them off from the top down (`disks.release_steps`):
  unmount, swap off, deactivate the volume group, close the LUKS volume,
  stop the array. Every filesystem is unmounted before any device is
  touched, the deepest mount point first, because one partition can be
  mounted inside another. A group or an array with members on other disks is
  stopped as a whole. Only then does it erase, the signatures inside every
  partition first, because those outlive the partition table. Erasing
  before the disk is free would not help: it would leave an empty disk
  that still cannot be partitioned.
- **A program that keeps the disk busy is ended.** A terminal left in a
  folder on the disk, or a document opened from it, would make a step
  above fail. The user has confirmed the erase by then, so the service ends
  what holds the disk (`end_users`: SIGTERM, then SIGKILL) and repeats the
  step. It finds the programs by device number: the filesystems mounted
  from the disk, read from the mount table, and the disk's own devices
  held open. Going by the mount table is what keeps it from ever taking
  the live session's own filesystem for one of the disk's.
- **Encryption is on by default and can be turned off.** An encrypted
  disk opens at startup in one of two ways, and the choice is a row of its
  own right under the switch ("Unlock at Startup"), not behind a dialog:
  - **Automatically**, the default: the TPM 2.0 unlocks the disk and
    nothing is typed. It needs a TPM.
  - **With a passphrase** the user sets in the installer and types at every
    start. The disk is not tied to the TPM at all, so this also works on a
    computer without one, or for someone who does not want a disk that
    opens by itself.

  Both get the recovery key. Without a TPM the switch starts off, as it did
  when encryption was not possible there, and turning it on offers the
  passphrase only. The service refuses an install it cannot do before
  anything is erased. The passphrase goes to the service in the install
  call, is held in memory until the disk has it, and is never written to
  the saved state or the journal. The application keeps what was typed
  until the install is on its way, so that a disk that could not be
  prepared can be tried again without typing it a second time. An unencrypted install has no recovery
  key and no TPM unit; the rest is the same.
- **The startup prompt waits.** systemd gives the root device 90 seconds
  and then drops to emergency mode, from which even the right passphrase
  no longer boots. So every encrypted install boots with
  `rootflags=x-systemd.device-timeout=infinity`: the passphrase prompt
  stays until it is answered. That matters for the automatic unlock too,
  which asks for the long recovery key after a firmware update.
- **One fixed layout.** The whole system disk is erased and gets an ESP and
  one btrfs root (with an optional whole second disk for `/var/home`). There
  is no partition editor and no dual boot.
- **The installer can be opened again.** It starts with the live session,
  and "Try Bluefin" closes it. "Install Bluefin" in the app grid opens it
  again.
- **One identity.** The application ID, the desktop entry and its
  `StartupWMClass` are all `org.projectbluefin.Installer`. The entry is in
  `/usr/local/share/applications` (which is `/var/usrlocal`), so the account
  created during the install sees it too. Only the user's own
  `~/.local/share/applications` would leave that account's dock showing
  `installer.py` with a generic icon. The D-Bus name of the service is a
  separate thing and stays `org.gnome.Installer1`.
- **The icon is one of Bluefin's dinosaurs,** picked at random on every boot
  of the ISO from `/usr/share/ublue-os/bluefin-logos` by
  `dakota-installer-icon.service` (`icon.py`), before the display manager
  starts. It cannot change later in the same boot: the desktop keeps the
  icon it drew first.
- **Two phases.** Preparing the disk (partition, encrypt, unlock) can fail
  without harm: the user is back at the disk list with the reason and can
  try again. Only when the session starts to move does the application hand
  over to account setup. A failure after that point cannot be undone, and
  the message says to restart from the install media.
- **The hand-over.** The application covers the screen with "Starting
  account setup", and the service then asks GDM for a second display
  (`CreateTransientDisplay`), waits for initial setup to start on it, and
  only then ends the live session. Two things about the order are
  deliberate:
  - Ending the live session first leaves the screen black until GDM has
    started initial setup. Starting setup first replaces that with the
    setup session's own empty screen, which the cover matches in colour.
  - The live session must not take the screen back while the setup session
    starts, to hide that empty screen. GNOME Shell then never gets its
    input devices: setup draws, and ignores the mouse and keyboard.
- **The recovery key** is given out only after the install has finished, is
  never written to the journal, and is forgotten when the user leaves the
  final page. The service keeps the outcome in `/run`, so the key survives a
  crash and restart of the service. The final page also shows it as a QR
  code, because the clipboard does not survive the restart. `qr.py` makes it
  with freedesktop-sdk's libqrencode, which the element puts on the ISO
  beside the installer; the image does not carry the library. Without it
  the page shows the key as text only.
- **Flatpaks are announced.** While `dakota-flatpak-preinstall.service` runs
  the dock has no browser and no app store. The final page says so while it
  is open. Once the user closes it or chooses "Keep Using Bluefin", a
  notification says so, and another says when they are in: the application
  stays running without a window until then. It asks systemd for the unit's
  state and reads the result the unit leaves in
  `/run/dakota-installer/apps-result`, because the service has stopped by
  then.
- **A Secure Boot key that cannot be queued** does not fail the install. The
  final page says how to enrol it later.

## Patched tools

| Patch | Why |
|---|---|
| `patches/btrfs-progs/` | `mkfs.btrfs --shrink` keeps the block groups it allocated ahead of need. Removing the empty ones takes about 2.9 GiB out of the ISO. Used by `iso/btrfs-progs.bst` only; the image keeps freedesktop-sdk's build. |

The image `oci/bluefin.bst` produces lacks `/sys`, and its layer archives
lack their end marker, which the composefs importer rejects. `fix-layout.py`
repairs both. Exported and published images have neither problem, and it
leaves those byte for byte, so the manifest digest stays the one the
registry serves.

## Reproducibility

The ESP and the seed filesystem are deterministic for the same input:
`mkfs.fat --invariant`, and `mkfs.btrfs` 7.3 with `SOURCE_DATE_EPOCH` and
`DETERMINISTIC_SEED=1`.

One file still differs between builds: the composefs importer writes the
manifest record's references in hash-map order, which changes on every run.
It has no effect on the installed system. Two ISOs from the same image are
identical except for that object and the metadata that points to it.

## Testing

```bash
just validate                                     # includes the unit tests for the build helpers, the installer's disk rules and the CI script
python3 scripts/iso_smoke_boot.py ISO --media usb # boots in QEMU until the desktop is up
python3 scripts/iso_install_test.py ISO           # installs in QEMU, hands over to account setup, boots the installed disk
python3 scripts/iso_install_test.py ISO --second-disk --screenshots DIR  # two-disk /var/home install, missing-disk banner, recovery, and PNG captures
```

The boot test gives the guest no network. It passes when the display manager
has started and is still running ten seconds later, fails at once on
emergency mode, and reports units that failed during boot as warnings.

A pull request labelled `build` that changes the ISO build gets ISOs built
from the `:pr-N` images that run pushed (`dakota` and `dakota-nvidia`), in
the `pr-test` job. Each is booted in QEMU, uploaded as `<image>-pr-N.iso`
and linked from the run summary. A system installed from one follows
`:pr-N`. The job is not a required check, and the ISOs are deleted when the
pull request closes. They are public while they exist, like the `:pr-N`
images.

A scrub of the live session's filesystem reports checksum errors on the seed
device. That is a property of scrubbing a seed from its sprout and not damage;
check an ISO's seed offline with `btrfs check --check-data-csum` instead.

The install test boots the ISO the same way with a disk beside it and no
network. A script in the guest (`scripts/iso_install_guest.py`) first checks
the live session: the live user is root through sudo and polkit without a
password, and the session comes back after it is ended. It then puts on the
disk what a used disk carries (a mounted filesystem, a RAID array, LVM on
LUKS with swap on, and plain LVM) and drives the install daemon over D-Bus
as the application would, with two programs still keeping the disk busy:
it starts an install, hands over to account setup once the session is
moving, and waits for the install to finish. It fails when the disk cannot
be released, when a program that held it is left running, when the live session ends before account
setup is running, when the screen goes anywhere but account setup, when the
setup session loses its input devices, or when the install does not finish. The
installed disk is then booted on its own. Nothing clicks or types, so no
account is made, and the disk is not encrypted because the test machine has
no TPM. A pull request that changes the ISO runs both tests on the ISO it
builds.

## Weekly publication

`.github/workflows/build-iso.yml` runs weekly on Mondays at 03:00 UTC for `testing` (and on manual
`workflow_dispatch`) to resolve and cosign-verify
`ghcr.io/projectbluefin/dakota-nvidia:testing` (default), build and QEMU
smoke-boot the ISO, keyless-sign `bluefin-testing-x86_64.iso-CHECKSUM`
(`.sigstore.json`, `.sig`, and `.pem`), rotate
`bluefin-testing-x86_64-backup-{1,2,3}.iso` (and `-CHECKSUM`), and upload to
`R2:testing` (`https://projectbluefin.dev`). On manual `workflow_dispatch`, the
`channel` dropdown can also be set to `stable` to build `dakota-nvidia:stable`
as `bluefin-stable-x86_64.iso` (rotating `bluefin-stable-x86_64-backup-{1,2,3}.iso`),
along with `bluefin-stable-x86_64.iso.torrent` and `.torrent-CHECKSUM`. The
torrent's web seed points at the fixed `https://projectbluefin.dev/bluefin-stable-x86_64.iso`
URL, so after a newer stable ISO overwrites that URL, an older `.torrent` only
matches BitTorrent peers (the web seed will fail piece hash checks).

After a verified stable promotion, `execute-release.yml` calls this workflow
with `channel=stable`. It checks the image revision and digest against the
promotion, verifies the signature and uses the promoted commit's installer
and ISO tooling. Watch **Stable live ISO** in the release run, not a separate
scheduled run. For [manual hotfix recovery](stable-hotfix.md#4-check-the-stable-live-iso),
select the release branch **and** `channel=stable`.
