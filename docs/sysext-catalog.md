# Optional system extensions (experimental)

**Do not switch an installed machine on the strength of a successful build.**
Normal images do not acquire the catalog, its keys or its Control Center
setting. The VM commands use throwaway keys. Local signing never publishes.

## Experimental CI

Every push to `projectbluefin/dakota:sysext-test` automatically builds,
signs, verifies and publishes the experimental generation. No per-build
variables, deployment environment or manual dispatch are needed.

**One-time setup:** get signing and redistribution approval before the first
push. Restrict stream writes to trusted maintainers and Mergeraptor. Seed
`sysext-test` with the reviewed integration branch, including
[sysext-test.yml](../.github/workflows/sysext-test.yml). This first push is
already a release, not a rehearsal. Land **only**
[sync-sysext-test.yml](../.github/workflows/sync-sysext-test.yml) on `testing`.
The sync uses the existing Mergeraptor installation in Dakota, requesting
Contents and Workflows write access to carry changes to workflow files.

Each `testing` push merges the latest `testing` tip into `sysext-test`.
Mergeraptor's push triggers the same release workflow as a maintainer fix.
An up-to-date sync makes no commit. A conflict or concurrent stream edit
stops the sync rather than overwriting stream work. Resolve conflicts on
`sysext-test`; the sync can also be retried from `testing`. To retry a
failed release, re-run **all jobs** for the current stream tip.

Only the unsigned build writes to the shared BuildStream cache. Signing
requires isolated ephemeral x86-64 signing runners with no shared CAS socket.
The existing `DAKOTA_SECURE_BOOT_KEY` signs the boot chain and modules.
The two DDI steps use repository secrets named `DAKOTA_{SYSEXT,DEPLOYMENT_IMAGES}_KEY`
and their matching `_PASSPHRASE` secrets, plus `DAKOTA_UPDATE_METADATA_KEY`
and `DAKOTA_UPDATE_METADATA_PASSPHRASE`. These step inputs are removed from
the environment before launching subprocesses. Only public metadata and
graphics integration trees pass between jobs, in a SHA-256 checked archive.

Publication writes fifteen optional DDIs, three graphics DDIs and two signed
listings to `https://projectbluefin.dev/sysext-test/<sha>-<run>-<attempt>/`.
CI verifies each download before building the OS images. Catalog hashes in
`sysext-test/pins/<level>/` prevent changing the bytes behind a cached version.
If a pin differs, investigate the build and bump the affected version for an
intentional change. Never replace the pin to make publication pass.

GHCR generation tags are `<tag>-<sha>-<run>-<attempt>`, where the tag is
`sysext-test` or `sysext-bootstrap`. A push alone is not proof of signing. CI
signs and attests by digest and checks the six receipts, Cosign workflow
identity, source revision and branch tip before moving the
[experimental tags](#image-and-migration-graphs). GHCR updates one tag at a
time, the four bootstrap tags first: a new bootstrap can migrate to the
previous modular generation, but an older bootstrap cannot carry software
into a new one. If a move fails, inspect all six digests and the job summary
before retrying. Earlier objects may remain. No production tags or ISO are
updated. This does not enforce OS signatures on installed clients or test
hardware.

## Experimental signing

`just sysext-trust-check` checks the tracked public files in
`files/sysext-trust/`, X.509 self-signatures and validity, and the OpenPGP
signing identity, self-signature and expiry. Compare the fingerprints with
the separately held originals when reviewing or rotating keys. All three
expire **2028-12-19 UTC**. These are experimental identities only.

| Purpose | Fingerprint (X.509 SHA-256 or OpenPGP) |
| --- | --- |
| Optional DDIs | `9251FFB8FE7B83C6B169E3D0073284471B2E9BCE4EFDE1A0CB12EBF70EF9F572` |
| Deployment DDIs | `763DA39DDE02EFA64DCE6395595E513DE781CD07285401FCD04E539B097FE662` |
| Both checksum listings | `F4535EC2B9E0AB58973BAAFD91B9C1526DFDB698` |

`-o sysext_experimental true` is restricted to the x86-64 Standard and OGC
`sysext_test` targets and the native bootstraps. It rejects disposable
graphics. The final OCI targets also require `secure_boot_signing`.
For example, to build just the public verification material without any
private inputs:

```sh
just bst -o sysext_test standard -o sysext_experimental true build sysext/trust.bst
```

The modular OS installs both certificates under `/usr/lib/verity.d/` and
one binary `/etc/systemd/import-pubring.gpg`. Only the deployment certificate
goes into its initramfs. A native bootstrap has both certificates and the
import keyring in its real root: it verifies the graphics and application
images of the incoming update before staging it.
Real-root systemd trust is shared, not a per-role sandbox. The signing step
checks each embedded CMS signature with its designated certificate. BuildStream
verifies the signed listing against the pins before rendering each host
fragment; the running OS separately enforces exact hashes. This does **not**
authenticate the OS update origin. Retain old trust and immutable objects
through the supported upgrade and offline rollback window when rotating.

### Build, sign and assemble separately

1. On a builder without experimental credentials, `just sysext-catalog-export`
   stages every inspected payload under `.build-sysext-catalog/`. For
   graphics, the existing protected Secure Boot build must already have built
   `sysext/graphics.bst` for both `-o sysext_test standard` and
   `-o sysext_test ogc`, with `-o sysext_experimental true` and
   `-o secure_boot_signing true`. `just sysext-graphics-export-signed` only
   checks out these artifacts into `.build-sysext-graphics/`. Do not use the
   unsigned VM export. Never use remote execution or push caches for private
   Secure Boot inputs.
2. On an isolated, unprivileged x86-64 Linux signing host, review the exact
   revision and corresponding exports before making credentials available.
   Use systemd 258+ with systemd's sysext partition definitions, zstd-enabled
   EROFS, `veritysetup`, `modinfo`, `zstd`, OpenSSL 3+ and GnuPG. Provide a
   private, external `CREDENTIALS_DIRECTORY` containing only the selected
   role's encrypted PKCS#8 file (`dakota-sysext.key` or
   `dakota-deployment-images.key`) and its matching `.passphrase` file in
   place of `.key`. Provide a dedicated external `GNUPGHOME` with the
   metadata signing key available via its agent. Directories must be private
   and files owner-only. Never put secrets in Git, environment values, the
   checkout, artifact caches or logs. No signing recipe calls BuildStream,
   reads a vault, changes permissions or publishes.
3. Supply separate immutable HTTPS generation directories. These are example
   **placeholders**, not configured storage:

   ```sh
   just sysext-sign catalog https://example.invalid/sysext-test/revision/catalog/
   just sysext-sign graphics https://example.invalid/sysext-test/revision/graphics/
   ```

   The graphics signer verifies both five-module sets against Dakota's existing
   public module certificate and checks their ABIs. Repart reserves a verity
   signature partition; OpenSSL signs the root hash and repart joins it. The
   signer verifies the embedded signature and data, then signs and verifies
   `SHA256SUMS` over the final bytes. The completed directories appear under
   `.build-sysext-experimental/{catalog,graphics}/` only after verification.
   Keep each generation together. Do not re-sign unchanged revisions or
   overwrite previous bytes. Automatic cross-generation reuse is not provided.
4. Return only the public metadata (`*.json`, `endpoint`, catalog `arch`,
   `web/SHA256SUMS` and `web/SHA256SUMS.gpg`) to the matching build, retaining
   the matching graphics `host/` and `boot/` trees. `web/` contains the
   download objects, not OS layers. Existing Secure Boot and Cosign signing
   responsibilities are unchanged. Local assembly grants no redistribution
   approval and does not configure a trusted OS update origin.

## Build the catalog

From the Dakota checkout on a native Linux builder with `just`, Podman,
Python 3.11+, OpenSSL, GnuPG (`gpg`, `gpgconf`, `gpgv`), `systemd-repart`
with `--make-ddi=sysext`, and `mkfs.erofs` with zstd:

```sh
just sysext-test https://127.0.0.1:5188/
```

The example URL is a **guest-local** HTTPS directory, not a server started
by this recipe. Supply the actual test directory, with a trailing slash,
before building. The guest must trust the HTTPS server independently.

On x86-64 the full catalog contains these entries. ARM remains limited to
NetBird, Nebula and Syncthing. The Standard and OGC kernels use the same DDIs.

| Control Center entry | Contents | Scope |
| --- | --- | --- |
| Gaming | Steam, Gamescope and Gaming Mode, i686 runtime, SDL mappings, MangoHud, vkBasalt, Gaming Flatpak declarations | Reboot for controller support, tuning, provisioning and session discovery. Use Dakota for OS updates. |
| Virtualization | QEMU x86-64, `qemu-img`, `qemu-io`, `virtiofsd`, libvirt tools and daemons, Incus client and daemon | Restart to apply changes. Host policy and guest agents stay native. No setuid bridge helper. |
| Docker | Docker Engine, CLI, containerd, runc, Compose and Buildx, built from source | Nothing starts on its own. The OS keeps the units and the `docker` group. |
| Developer Tools | `nspawn`, `flatpak-builder`, `debuginfod`, `bpftool`, `bpftop`, `trace-cmd`, sysstat, `nicstat`, `tiptop`, `numactl` | Sysprof and `debuginfod-find` stay native |
| NVIDIA Container Support | `nvidia-ctk`, CDI and legacy container runtimes and hooks | For Podman and Docker. Not a driver. |
| NVIDIA CUDA | Compiler, runtime, math libraries and binary tools. The ID is `cuda-development`. | Not a GPU driver. No NPP, nvJPEG or cuda-gdb. |
| NVIDIA DGX | cuDNN, NCCL, DCGM, `nvidia-mig-parted`, `nvtop`, `lshw` | Turns on the two above |
| AMD ROCm Workstation | HIP, HSA and OpenCL runtime, `amd-smi`, `amd-ctk`, `amdgpu_top`, LACT | No compiler. Build in containers. |
| Intel oneAPI | OpenVINO and Level Zero with the NPU driver and compiler | CPU and NPU. No GPU plugin. |
| Machine Learning | llama.cpp `llama-completion` and `llama-bench` | CPU inference with a local GGUF; no bundled model or server |
| Tailscale | `tailscale`, `tailscaled`, dormant `tailscaled.service` | No enrollment or enablement preset |
| NetBird | `netbird` and dormant `netbird.service` | Client only |
| Nebula | `nebula`, `nebula-cert`, dormant `nebula.service` | Supply `/etc/nebula/config.yaml` before starting |
| Network Management | `ethtool`, `ipcalc`, `iperf3` | No change to NetworkManager or VPN clients |
| Syncthing | `syncthing` and its user service | No automatic sync |

**Virtualization:** Enabling verifies the download and records
`pending-enable`. Disabling records `pending-disable` without unmounting the
software underneath running guests. Either change can be cancelled before
reboot. Shut down guests normally before restarting. The native service
presets remain disabled; selecting software does not grant management access,
start a network or initialize an Incus storage pool. System units, PolicyKit,
AppArmor, firewall definitions, system accounts and configuration stay in the
host. The release marker and prepared image link gate the service units.

**Docker:** After enabling, run `systemctl enable --now docker.socket`. It
uses the nftables backend, which does not support Swarm, and starting it turns
on IPv4 forwarding. Membership of the `docker` group is equivalent to root;
nothing adds a user to it. Stop `docker.socket`, `docker.service` and
`containerd.service` before disabling. Images and volumes in `/var/lib/docker`
and `/var/lib/containerd` are kept. After a Compose update changes `go.mod`,
regenerate its module pins from a checkout of the pinned release:

```sh
python3 files/scripts/generate_go_sources.py compose path/to/compose
```

**Developer Tools:** The units, D-Bus and polkit files of `nspawn` and sysstat
stay in the OS and do nothing without the extension. sysstat's collection
timers remain disabled, as on a native image.

**libnuma:** ROCm and `numactl` both link it, and two extensions cannot
supply the same file, so `sysext/libnuma-host.bst` keeps that one library in
the OS. Do the same for any other library that two extensions need.

**Service switches:** The AMD ROCm switch enables and starts LACT and AMD
container device setup. The NVIDIA DGX switch does the same for DCGM and
NVIDIA persistence. Turning an extension off stops and disables them first,
because a running one would block it. The units belong to the OS and are
listed in `HOST_SERVICES` in `catalog.py`. Their presets disable them, since a
preset applies only on a machine's first boot. A later `systemctl disable`
is respected. A service that fails is named on the extension's row.

**NVIDIA container devices:** The OS starts `nvidia-cdi-refresh` at boot, and it
skips itself while the extension is missing. `BOOT_UNITS` in `catalog.py` starts
it again when the extension is switched on or a retry brings it back. Without
that, GPU containers fail until the next restart. Add any other unit that the OS
starts at boot only for an extension.

**GPU environment:** `/etc/profile.d/cuda.sh` and `amd-rocm.sh` set variables
only while their extension is merged, so open a new terminal after a change.
Do not use `environment.d`, which has no such condition.

**OpenCL:** The host's loader reads
`/usr/lib/x86_64-linux-gnu/GL/default/lib/OpenCL/vendors` and ignores
`/etc/OpenCL/vendors`. An extension ships its ICD file there.

**DCGM exporter:** Copy
`/usr/share/nvidia-dgx/quadlets/dcgm-exporter.container` to
`~/.config/containers/systemd/` to run it. It listens on `127.0.0.1:9400`
only. For a Prometheus server on another machine, change the port line to
`9400:9400` in the copy and open the port in the firewall. Anyone who can
reach the port can then read the metrics.

**Gaming (x86-64):** Enable Gaming on either kernel, then reboot. At GDM
choose **Gaming Mode**, or use **Return to Gaming Mode** in GNOME. Steam's
**Switch to Desktop** returns to GNOME. Both switches stop at GDM unless
`ujust toggle-session-switch` was explicitly enabled. Use Dakota's usual
system updater: the modular host omits the Steam privileged update helpers
and their permissive policy.

The OS owns the session-switch helper, InputPlumber and its policies. On a
boot with a verified Gaming selection and merged release, `dakota-gaming.service`
activates Valve and InputPlumber rules and gaming sysctls in `/run` and
allows the controller and suspend services to run. The extension supplies
the same six Flathub preinstall declarations as native Gaming; installation
needs connectivity and the normal Flatpak preinstall service. The offline
live guest masks that service. To disable, return to GNOME, quit Steam and
games, turn Gaming off and reboot. Live removal does not undo boot settings,
stop the controller daemon or uninstall Flatpaks, games or user data.

Enabling a client adds files. It does not start a tunnel, sign in, import
credentials or change routes. Start services separately. After enabling
Syncthing, use `systemctl --user daemon-reload` before starting its user unit.
Steam downloads its client into user state when first launched. Desktop menus
may need a new login. Installation does not test or
configure hardware. Do not redistribute these local test artifacts; review
the upstream licenses, particularly NVIDIA and Valve, before publication.

The recipe builds the payloads, checks the trees and their release
markers, then signs EROFS disk images and their checksum listing **outside**
BuildStream. It generates fresh seven-day test identities in a private
temporary directory and discards the private keys. Never use these keys for
hardware soak tests. The output is private and ignored by Git:

- `.build-sysext/web/`: the only directory intended for the isolated test
  server. It contains the raw images, `SHA256SUMS` and `SHA256SUMS.gpg`.
- `.build-sysext/`: pins, endpoint, architecture, public verity certificate
  and public import keyring. `sysext/catalog.bst` consumes only those five
  files. It checks the reviewed entry set, builder architecture and SDK level
  and generates the host catalog and per-component transfer definitions.

`just sysext-test-check` reuses the existing output, builds the host
components, verifies the listing and pinned bytes, and checks the graphs
below. It does not sign again. To start a new test, move the previous
`.build-sysext/` aside and use a fresh guest. A new key pair and new raw
bytes are **not** an in-place update of the same published version.

## Exercise every switch in an isolated guest

On a Linux x86-64 KVM builder with QEMU, edk2 and `mkfs.erofs`, use the
loopback endpoint above, then run:

```sh
just sysext-test-guest standard desktop   # Interactive local QEMU window
just sysext-test-guest                    # Automated probes on Standard
just sysext-test-guest ogc                # Automated probes on OGC instead
```

This builds `iso/live.bst` with the chosen `sysext_test` kernel. It does not replace `.build-iso`, attach a host disk,
start a host server, or change the host boot configuration. The unsigned
live ISO boots under virtual UEFI without Secure Boot or a network card.
A read-only second disk carries the signed catalog and a tiny synthetic
GGUF fixture. Only the guest creates a temporary loopback HTTPS identity.
In `desktop` mode, close the installer, open **Control Center → Features →
System Extensions** and toggle entries. The VM has no internet access. The
live user's existing permissions differ from an installed account's. Power
off the guest to discard the session. A GTK-enabled QEMU build is required.

In `check` mode, the observer calls the installed ChairLift helper, not the
graphical switches or a PolicyKit dialog. It also simulates retained requests
for two missing pins, returns HTTP 404 for one and checks the other activates,
then retries the missing one. It tests both installed systemd post-update
hooks, including a busy catalog lock. Only in the disposable guest, it replaces
the main updater command with `true`. This is not a real OS update. It
prefetches Network Management from the signed loopback catalog, removes
that unused download as administrator, then tests that virtualization waits
for offline boot preparation. The administrator
probe starts a transient paused libvirt domain and queries the Incus daemon.
It also follows an NVIDIA DGX download through the same pipes as Control
Center, cancels it, kills the caller of a second attempt, and checks that a
third one keeps the finished part. It then tries AMD ROCm alone, Developer
Tools with it, and Developer Tools alone.
The application probes run unprivileged. With the server stopped, the observer
rebuilds the selection, checks Gaming boot jobs, InputPlumber, controller
rules and tuning, disables every extension and re-enables Network Management
from cache. It checks that a running `iperf3` blocks disablement, completes a
loopback transfer and retries. After disablement an image still held by a
mount namespace must remain cached until it is safe to remove. This is not
a reboot, a persistent install, or a test of real GPU execution.

**Modular hosts:** a `sysext_test` host has no native Tailscale, Syncthing
or VM host executables. It retains the two Quick Settings toggles and the
Tailscale setup helper, which work while the matching extension is enabled,
and `qemu-ga`, the Incus guest agent, shared dependencies and OS-owned
service integration. The live probe simulates the next boot's selection with
all workloads stopped; it does not persist changes across a power cycle. Do
not use the live guest to migrate an existing machine, manage real VMs or
test ChairLift's Developer Mode.

## Image and migration graphs

| BuildStream options | Target | Intended role |
| --- | --- | --- |
| `-o sysext_test standard` | `oci/bluefin.bst` | `dakota:sysext-test`, Standard kernel |
| `-o sysext_test ogc` | `oci/bluefin.bst` | `dakota-ogc:sysext-test`, OGC kernel, x86-64 |
| `-o gaming false -o deployment_images true -o sysext_bootstrap true` | `oci/bluefin.bst` | `dakota:sysext-bootstrap` |
| `-o gaming true -o deployment_images true -o sysext_bootstrap true` | `oci/bluefin.bst` | `dakota-gaming:sysext-bootstrap` |
| `-o gaming false -o deployment_images true -o sysext_bootstrap true` | `oci/bluefin-nvidia.bst` | `dakota-nvidia:sysext-bootstrap` |
| `-o gaming true -o deployment_images true -o sysext_bootstrap true` | `oci/bluefin-nvidia.bst` | `dakota-nvidia-gaming:sysext-bootstrap` |

The two catalog hosts use the same software selection, patched bootc,
ChairLift and `SYSEXT_LEVEL`. The OGC choice does not add Gaming. Their
local BuildStream mode rejects release signing, legacy Gaming and native
NVIDIA editions. Inspect either graph with, for example,
`just bst -o sysext_test ogc show --deps all oci/bluefin.bst`.
`just sysext-test-check` builds components and resolves these graphs. Use
`just sysext-test-guest` for a catalog-only VM, or the separate graphics
recipes below to include signed NVIDIA images.

`just sysext-bootstrap EDITION` builds one local bootstrap OCI without
importing or switching to it. It and the catalog images use two attempts on
counted systemd-boot upgrades. The ESP is writable with restrictive mount
options so blessing can rename an entry. `boot-complete.target` requires the
display manager. This does not establish accelerated rendering or restart a
hung OS.

### Migrating a native edition

A bootstrap is its native edition plus patched bootc, the experimental trust,
`/usr/libexec/dakota-catalog` and a one-shot switch unit, with no catalog of
its own. It exists
because stock bootc cannot prepare a modular image. Each edition keeps its
kernel:

| Installed edition | Bootstrap | Modular image |
| --- | --- | --- |
| `dakota` | `dakota:sysext-bootstrap` | `dakota:sysext-test` |
| `dakota-gaming` | `dakota-gaming:sysext-bootstrap` | `dakota-ogc:sysext-test` |
| `dakota-nvidia` | `dakota-nvidia:sysext-bootstrap` | `dakota:sysext-test` |
| `dakota-nvidia-gaming` | `dakota-nvidia-gaming:sysext-bootstrap` | `dakota-ogc:sysext-test` |

Switch to the bootstrap and reboot. Once that boot is blessed and the network
is up, `dakota-bridge-switch.service` switches to the modular image by
itself. It stages the image and never reboots: the next restart enters the
modular image. A desktop notification with a **Restart** button then opens
the session's usual restart dialog. The switch unit, the notifier and its
user units exist only in the bootstrap image and write nothing to `/etc` or
a home directory, so none of them is present after the restart. Only the
`/var/lib/dakota-bridge/switched` marker remains. A failure, including no
network, leaves nothing staged and is retried every ten minutes. A retry
keeps every image that was already downloaded and verified. Staging does not
install the image, only a clean shutdown does. If power is lost first, the
next boot of the bootstrap stages it again. After a rollback or an automatic
fallback the machine stays on the bootstrap until someone switches again by
hand. `dakota-catalog migration-pending` makes that decision: it looks for a
modular image in the rollback slot and records the answer in the marker. An
empty marker comes from an earlier bootstrap and always means stay.
**Do not switch a native edition directly to a modular
image:** nothing would carry its software or its NVIDIA driver, and stock
bootc gives the first boot no trial counter.

When the bootstrap stages an image that ships a download list, bootc hands
that plan to the helper before it writes any boot entry:

- Every catalog entry whose programs the bootstrap ships itself becomes a
  request: Tailscale, Syncthing, Virtualization and Developer Tools on all four,
  Gaming on the Gaming editions and NVIDIA Container Support on the NVIDIA editions.
  Nothing else is requested. Docker is new, so it is never requested.
- Each requested image is downloaded and checked against the incoming pins and
  signature. The modular OS inspects it at its first boot. Requests are recorded under
  `/var/lib/dakota-catalog/enabled/` only after all of them pass.
- Any failure stops the switch with nothing staged. The running edition is
  unchanged and the switch can be retried. Verified downloads are reused.
- A system service that was enabled on the bootstrap is enabled once on the
  modular host after its extension first merges. A service that was disabled
  stays disabled. Identity, keys and data in `/var`, `/etc` and home
  directories are not touched.
- Hardware decides NVIDIA graphics, with the live installer's test: any
  NVIDIA display controller, including a secondary one. On such a machine
  the helper creates `/var/lib/bootc/boot-images` with the `graphics`
  profile when it is absent, whatever the edition. If the incoming driver
  supports the card, bootc then acquires and verifies the kernel-matched
  driver images and fails the switch without them. A plain edition that ran
  nouveau comes out on the NVIDIA driver, as a fresh install would. A card
  the driver does not support stays on nouveau. An NVIDIA edition whose
  card is gone gets no driver images. An image that has no such profile, including the bootstraps and
  every native edition, is staged without images and the selection is kept.

The first modular boot needs no network. After it, these are ordinary
selections: turning one off in Control Center is respected by later updates.
A machine that rolls back to the bootstrap and switches again gets the
bootstrap's native software requested again.

A modular host that was installed while its image still shipped native
copies has no requests recorded for them. Its existing selections are kept,
but switch it to its bootstrap, which then returns it to the modular image,
or re-enable the four entries in Control Center after updating.

`just sysext-migration-audit` checks all four routes with the experimental
public metadata staged. It compares x86-64 kernel and runtime graphs, not
live machines. Each bootstrap must equal its published edition plus the
migration pieces. Every native element missing from the modular image must
be an input of the payload that replaces it, and the modular image must not
keep a native copy. Catalog inspection separately requires the actual
session, overlays and preinstall files. Neither check approves an installed
switch.

Qualify each route on an installed machine through the first offline boot, a
normal update, offline rollback and a fresh switch back to the native edition
after the rollback slot has rotated. Confirm Mesa, Vulkan, video
acceleration, home, Flatpaks, Tailscale identity and routes, sync data and
VM access. On non-NVIDIA routes require no graphics mounts, blacklist or
NVIDIA boot argument. On Gaming routes confirm Steam libraries, session
switching, controller access, suspend and resume and overlays on hardware.
On NVIDIA routes test with only the NVIDIA-driven display connected: a boot
on virtual graphics does not establish that outcome.

## Prepare the graphics inputs

On x86-64, `just sysext-graphics` builds `sysext/graphics.bst` twice, with
Standard and OGC respectively. The operation does not require a catalog,
private keys, a local driver installation or historical image layers. It
refuses to overwrite `.build-sysext-graphics/`. The private output contains:

- `runtime/`: one copy of the matching NVIDIA userspace, including VA-API,
  both ELF architectures, SONAME aliases, device and sleep integration.
- `{standard,ogc}/modules/`: five open driver modules, matching firmware,
  modprobe and module-loading configuration. Only this tree and `runtime/`
  are DDI inputs. Neither is an optional catalog entry.
- `{standard,ogc}/host/` and `{standard,ogc}/boot/`: OS paths pointing into
  `/run/bootc/images/`, loader configuration and native depmod indexes.
  Generate the indexes before replacing the module files with links.
- `trees.json`: SHA-256 fingerprints covering paths, modes, file contents
  and link destinations. The export fails if the two runtime trees differ.
  These are **not** hashes of signed DDIs and cannot be used as bootc pins.

## Boot signed graphics in an isolated catalog VM

Start with the loopback catalog and unsigned export above. Run these as an
unprivileged user on the same x86-64 KVM builder:

```sh
just sysext-graphics-sign         # Once per export, shared by both kernels
just sysext-graphics-iso          # Standard offline ISO
just sysext-graphics-guest        # Plain and selected boots of that same ISO
just sysext-graphics-iso ogc      # Separate kernel regression fixture
just sysext-graphics-guest ogc
```

Signing uses new seven-day graphics identities, **not the catalog keys**.
Private keys are created outside the checkout and discarded before assembly.
`.build-sysext-boot/` holds the public certificate and import keyring, tree
fingerprints and final pins in `graphics.json`, and the three signed DDIs
and signed checksum listing in `web/`. Keep the matching unsigned export.
`python3 -B files/sysext-catalog/sign_graphics.py --check` checks those trees,
the certificate expiry, listing signature, sizes and hashes without signing.
The ISO recipes run this check and refuse to overwrite an existing
`.build-sysext-boot/{standard,ogc}/dakota-live.iso` or touch `.build-iso`.

`-o sysext_graphics true` requires an x86-64 `sysext_test` VM. BuildStream consumes
only the OS fragments, pins and public trust. The real root has both verity
certificates and a combined systemd import keyring. This is shared test
trust, not per-signer isolation. Each manifest pins its own exact bytes.
Only the graphics certificate goes into the initramfs. The OS gains the
runtime links after compose cleanup; the final `ldconfig -X` updates the
cache without pruning links into future mounts. The boot layer installs the
matching depmod indexes after the plain kernel's depmod pass.

Each ISO carries one kernel and the corresponding signed modules image and
shared runtime **outside** the OS manifest. The live initrd selects graphics
before bootc sets up the root. After bootc verifies and mounts the selected
images, systemd-tmpfiles copies the matching module configuration and unit
files into `/run` before switching root. Absent sources are skipped on plain
boots, so no dangling module configuration or unconditional nouveau blacklist
is needed. The payloads are not optional catalog entries.

That copy is too late to keep nouveau off the card: nouveau is in the
initramfs and binds during device detection, before the images are mounted.
The profile therefore ships `boot-images.d/graphics.kargs.toml`, the same
arguments a native NVIDIA edition has in `kargs.d`. Patched bootc adds them
to the boot entry of a deployment that uses the profile and removes them
from one that does not, and the installer writes them for a new install. A
profile selected only by the live initrd, as on the ISO, has no such entry.

Those arguments leave a card the driver does not support with no driver at
all. The driver package lists the cards it supports, and the build turns
the ones for the open kernel modules of the current branch into
`boot-images.d/graphics.devices`, one `vendor:device` pair per line. The
selection stays a wish for NVIDIA graphics: bootc uses the images and the
arguments only when one of those cards is present, and otherwise stages the
deployment as if the image had no profile, so the card keeps nouveau. A
later driver that drops a card has the same effect on the next update. The
live selector applies the same list from the initrd before an install.
Disposable VM images carry no list, because their tests select the profile
with synthetic PCI attributes.

bootc mounts each image below `/run/bootc/.mounts`, which only root can
enter, and binds its `/usr` to `/run/bootc/images/NAME/usr`. systemd-repart
makes an image's own root directory private to root. Mounted in the path,
it would hide the libraries from the desktop, which loads them as an
ordinary user. Checks of the libraries therefore run unprivileged: a test
that runs as root can read them either way.

`dakota-graphics-check.service` fails on a deployment that was staged for a
listed card when another driver, or none, has that card, or when a user
cannot enter the exposed directories. The desktop comes up either way, on
software rendering, so this failed unit is what reports it.

The selected test supplies synthetic NVIDIA display PCI attributes only
while the live selector runs. Both guests use virtual graphics, no NIC and
no host disks. The second disk supplies the signed graphics listing, never
the graphics payloads. The test checks selection, mounts, ABI, module
dependencies and individual driver libraries, then runs all catalog
probes. **Only the disk images and listings are signed.** The VM kernels
and modules are not Secure Boot signed. Do not install this media, enroll
its trust, or use its offline origin for updates. This does not test a real
GPU, early hardware binding, Secure Boot, migration or a release channel.

## Build the patched components

Run `just sysext-components` from Dakota. BuildStream fetches pinned upstream
sources and applies `patches/bootc/` and `patches/chairlift/`. The bootc
queue is ordered: boot counting and durable updates, then the boot images
built on them, then the catalog request. No sibling checkout or fork is
required. This builds the bootc CLI and initrd binary,
ChairLift UI and helpers, and the separate catalog manager. It does not
assemble an ISO, configure an update endpoint or sign anything.

The image switches are independent. For an experimental OS graph with both:

```sh
BST_FLAGS='-o deployment_images true -o sysext_catalog true' just bst show --deps all oci/bluefin.bst
```

- `deployment_images` patches the existing bootc release in place, including
  the GNOME OS override and ISO tools. The catalog does not require it.
- `sysext_catalog` selects the source-built ChairLift instead of the packaged
  cask helper and adds the SDK generation to release metadata. The upstream
  desktop entry and wrapper use absolute paths to the image build. Common
  still owns the bootc policy and ChairLift configuration. Do not add the
  manager to an image without its reviewed metadata and public trust.

When rebasing ChairLift, update the git pin and reapply the patch before
regenerating the Go inputs. With Go 1.27.5 or later, from the Dakota root:

```sh
just bst source checkout --directory /src/out/chairlift-source sysext/chairlift.bst
python3 files/scripts/generate_go_sources.py chairlift out/chairlift-source/sysext-chairlift
```

Use an empty output directory. Review `files/chairlift/modules.txt` and
`include/chairlift-modules.yml` together. The build uses pinned module ZIPs
and `-mod=vendor` without a network connection. Remove the build-only Go
element once the SDK satisfies the minimum in `go.mod`.

## Build a payload

```sh
just bst build sysext/syncthing.bst sysext/manager.bst
just bst artifact checkout --deps none --no-integrate --directory /src/out/syncthing sysext/syncthing.bst
BST_FLAGS='--no-colors -o sysext_catalog true' just bst build oci/os-release.bst bluefin-nvidia/os-release.bst
```

Test both `BUILD_GAMING=false` and `BUILD_GAMING=true`. Normal builds keep
the original metadata. The generation follows the Freedesktop SDK branch, not a daily
build number or an ABI guarantee.

Add an entry to `files/sysext-catalog/entries.json` with a unique `id`,
`name` and `binaries` list. The build loads `elements/sysext/<id>.bst`.
For existing packages follow Syncthing: filter the package's own files,
add a release element and compose without integration. A self-contained
client can install just its allowed files alongside the descriptor from
`include/sysext-release.yml` in one manual element. Register new upstream
sources in `scripts/update_sources.py`. Derive the version from the package. Set `extension-reload-manager: '1'`
when shipping a matching system unit so PID 1 rediscovers it. This does not
start the service. User managers and desktop launchers are separate.

Sign only after checkout, outside BuildStream and remote execution. Use a
separate disposable test identity for a local `systemd-repart --offline=yes
--make-ddi=sysext` build with root-owned EROFS contents, verity and an
embedded signature. Never stage a private key in the project or artifact
cache. Inspect the full tree before approving its digest. A signature does
not sandbox an executable or make a unit safe. A change to the bytes needs
a new, immutable version, including packaging-only changes.

## Assemble a disposable host

The reviewed input to `just sysext-catalog` is a JSON object with `schema: 1`
and an `entries` array. Each entry has exactly these fields:

| Field | Meaning |
| --- | --- |
| `id` | Lowercase identifier, also the image and component name stem |
| `name` | Plain display name |
| `version` | Two to four decimal components from `SYSEXT_VERSION_ID` |
| `level` | Host and extension `SYSEXT_LEVEL` |
| `sha256` | Lowercase SHA-256 of the **signed** raw image |
| `size` | Raw image length in bytes. Required for experimental publication and prefetch; legacy local catalogs may omit it. |
| `binaries` | Nonempty array of executable basenames in `/usr/bin` |

```sh
just sysext-catalog pins.json https://example.invalid/x86_64/ out/metadata
```

The endpoint is a build input, not an argument from Control Center. The
output directory must not exist. The command writes `usr/lib/dakota-catalog/catalog.json`
and one `usr/lib/sysupdate.dakota-<id>.d/50-<id>.transfer` per entry. The
HTTPS directory contains `<id>_<version>.raw`, `SHA256SUMS` and its detached
`SHA256SUMS.gpg` signature. There is no production endpoint.

The `sysext_test` option supplies the manager, public test trust and
metadata, and enables `features_page.features_group` in the image's
ChairLift configuration. Test **Features → System Extensions** with the
matching image-installed helper and policy. The manager requires a signed
image before selection, without overriding global administrator extension
policy. Do not run helpers from a user-writable path as root.

## Behavior and limits

- Each mount of an extension logs `device-mapper: reload ioctl ... failed:
  Required key not available` and `verity: Root hash verification failed
  (-ENOKEY)`. The kernel only trusts the Secure Boot key, so it declines the
  extension's signature, and systemd then verifies it against the
  certificates in `/usr/lib/verity.d/` and mounts the image. `veritysetup
  status` reports the result as verified. systemd 263 can load those
  certificates into the kernel's own `.dm-verity` keyring at boot
  (`systemd-keyring-setup.service`, with `dm_verity.keyring_unsealed=1`),
  which removes the failed first attempt. Do not add them to the kernel's
  built-in trusted keys instead: that keyring also verifies kernel modules.
- The catalog switches are in the ChairLift this image ships. A ChairLift
  installed from Homebrew, with its launcher in
  `~/.local/share/applications`, takes precedence in the application grid
  and has no extension list. Remove that cask to use the image's own.
- The read-only `list` operation never contacts the server. It supplies each
  row's text and says whether its switch is on and usable. It also orders the
  rows, names their groups and supplies the question to ask before a switch
  that turns on others. ChairLift knows no states or groups, and shows a row it
  cannot read without hiding the others. NVIDIA is a heading with the driver's
  status, not a switch. Entries for hardware the computer lacks go to a
  collapsed group, except one that is on. `enable ID` and `disable ID` are fixed operations behind the existing ChairLift PolicyKit
  actions. The OS rechecks membership. Both selection writes and offline boot
  preparation use one lock. There is no permanent manager process.
- Enabling checks a pinned digest, signed mount, release fields, ownership,
  modes, file types, attributes, collisions and a restricted path set. The
  default profile covers named binaries, licenses, release metadata, matching
  units and a user preset. Gaming, CUDA, virtualization, Docker and Developer Tools also have explicitly scoped
  trees and file lists in `catalog.py`. Links must be relative and resolve
  inside the same image. Never add system policy, caches or boot files.
- Shared intent lives in `/var/lib/dakota-catalog/enabled/`. Boot preparation
  checks cached images separately and creates volatile selections under
  `/run/extensions` before the stock systemd merge. Boot never downloads,
  switches an image, or vetoes a bootc update. An unavailable selection is
  retained. After a successful scheduled or manual `uupd` service run, an
  optional `ExecStartPost` invokes `reconcile` for the **running** OS pins.
  This retries each missing request separately; one failure does not veto
  the OS job or clear intent. `dakota-catalog-retry.timer` does the same every
  15 minutes for the first three hours after a boot. Virtualization activation waits for a reboot.
  A download may take 30 minutes, or longer for a large image: the limit
  allows for 128 KiB/s. ChairLift's own limit is only a backstop, so the
  manager reports its own failure and is not killed halfway.
  Retry at the next successful run or turn the switch off and back on.
  Direct `uupd` CLI runs do not execute systemd drop-ins.
- `enable` downloads every missing part before it turns any of them on. With
  `--progress`, `enable` and `disable` write one JSON object per line to
  standard output: `text`, `fraction` when it is known, `cancel` while
  cancelling has an effect, and `error` with `cancelled` at the end. The
  numbers are the ones systemd-sysupdate reports to its service manager.
  Standard input must then be a pipe that the caller holds open. Closing it
  cancels a download, because an unprivileged ChairLift cannot signal a root
  helper. The kernel closes it when ChairLift exits or crashes, with the same
  result. Finished parts are kept and the interrupted one starts over. Once
  installation starts, a change always finishes or is undone. Downloads
  during an OS update report no progress.
- During staging, patched bootc passes the incoming OS's download list and
  deployment digest to the **running** manager. The manager only downloads: it
  fetches the listed files for the extensions in use and what they require,
  checks signature, size and digest, and leaves live selections untouched. It
  never judges the contents, because an older manager cannot know what a newer
  extension may contain. The new OS checks against its own catalog and
  filesystem at its first boot, before activation, and turns on a requirement
  that an extension in use has gained. When `bootc status` reports that
  deployment as staged, ChairLift shows changed versions.
- The list exists twice. `downloads.json` is read by managers that ignore
  fields they do not know, so **add new fields only there**. `prefetch.json` is
  the strict form for images from before it, which reject any other field.
- **An extension can delay an OS update for three hours, never block it.** If a
  download fails, or another change holds the lock, the manager exits with
  status 75 and bootc stages nothing. The retry timer runs `bootc upgrade`
  again every 15 minutes, without downloading the OS image again. The clock
  starts at the first failure, is kept in `/var/lib/dakota-catalog/waiting.json`,
  and stops only when every file is there, so a newer image cannot restart it.
  After that the update goes ahead without the extension. Every other failure
  goes ahead at once: a crash, a list that cannot be read, wrong contents, or
  an extension that the new OS has dropped. That way a broken manager cannot
  block the update that fixes it. `dakota-catalog stop-waiting` ends the wait.
  This is not an independent application update channel. Only a native
  bootstrap, which has no catalog, treats its requests as required without a
  limit. See [Migrating a native edition](#migrating-a-native-edition).
- The running OS checks the listing signature, so a new listing key must ship
  in at least one release before anything is signed with it alone.
- PID 1 plans the boot before extensions merge, so it skips an enabled unit
  that only an extension supplies. After the merge `dakota-catalog-services.service`
  starts the Tailscale, NetBird and Nebula services that are enabled with
  `systemctl` and whose extension is active. It never starts a disabled
  service. Units that the OS supplies for an extension are ordered after the
  merge and need no such step.
- Images from before `downloads.json` still check a new image against their own
  file list. When an entry's files change, an update from one of those cannot
  fetch it in advance, and it is missing after the restart until the retry
  timer downloads it. Keep an entry's ID when its contents change: a new ID
  loses the request. Raise its version, because the same version with
  different contents is refused.
- Live disablement refuses a detected running executable. Virtualization is
  deferred to restart instead. Both keep the image and application data.
  The administrator-only `remove ID` operation removes
  just the disabled catalog revision after checking hard links, running
  executables and loop attachments. It is **not** a general garbage collector.
  The manager raises sysupdate's instance limit when necessary to make room
  for an acquisition without implicitly vacuuming rollback data. Prefetch and
  reconciliation record incoming and running catalogs by deployment digest.
  Reconciliation reclaims retired revisions only under the bootc writer lock,
  when all remaining deployments have known catalogs. Unknown deployments,
  active links, hard links and loop attachments prevent unsafe cleanup.
  Never vacuum unrelated revisions. No UI action deletes data.
- Digest pins are deployment-owned. Native sysupdate can deliver independent
  app versions, but changing the approved set independently of the host is
  **not** implemented. There is no continuous health
  monitoring or production signing workflow. Host pin
  changes can temporarily make a selection unavailable. Do not use for
  boot-critical software or remote access.
- Path checks and the workload snapshot do not make concurrent administrator
  actions atomic. Unmanaged images can still break a global merge. A merged
  image does not imply service readiness, network connectivity, user-session
  refresh or revocation of permissions.

Run `just validate` for offline tests, both normal host graphs and the
opt-in host and ISO tools graph. Include
actual KVM installation, invalid signatures and downloads, service checks,
bootc upgrade/rollback, disabled and busy states, offline restart, and
PolicyKit cancellation in qualification. Do not run these on the live host.
