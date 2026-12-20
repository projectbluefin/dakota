# Optional system extensions (experimental)

This is a local test target, not a new OS edition or a remote repository.
It does not change the default OS graph, enable a new trust root, publish
artifacts, or remove installed software. In particular, Dakota already ships
Syncthing. The catalog must **refuse** to overlay it on those images.

## Build the patched components

Run `just sysext-components` from Dakota. BuildStream fetches pinned upstream
sources and applies `patches/bootc/` and `patches/chairlift/`. No sibling
checkout or fork is required. This builds the bootc CLI and initrd binary,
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
python3 files/scripts/generate_chairlift_sources.py out/chairlift-source/sysext-chairlift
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

Use a filter for the package's own files, a release element including
`include/sysext-release.yml`, and a compose element without integration.
Derive the version from the package. Set `extension-reload-manager: '1'`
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
| `binaries` | Nonempty array of executable basenames in `/usr/bin` |

```sh
just sysext-catalog pins.json https://example.invalid/x86_64/ out/metadata
```

The endpoint is a build input, not an argument from Control Center. The
output directory must not exist. The command writes `usr/lib/dakota-catalog/catalog.json`
and one `usr/lib/sysupdate.dakota-<id>.d/50-<id>.transfer` per entry. The
HTTPS directory contains `<id>_<version>.raw`, `SHA256SUMS` and its detached
`SHA256SUMS.gpg` signature. There is no production endpoint.

Use a separate BuildStream test composition containing this output, the
manager element, the host release metadata above, and the **public** test
trust material for both systemd import and verity. Require signed root and
usr images in this isolated guest. Do not change global administrator
extension policy on an installed machine. Test the GUI with the matching
ChairLift build, its image-installed `/usr/bin/chairlift-updex-helper`,
matching `io.projectbluefin.chairlift.updex.policy` and an explicitly enabled
`features_page.features_group`. Existing Dakota images disable that group.
The regular ChairLift package is not sufficient. Do not run helpers from a
user-writable path as root.

## Behavior and limits

- The read-only `list` operation never contacts the server. `enable ID` and
  `disable ID` are fixed operations behind the existing ChairLift PolicyKit
  actions. The OS rechecks membership. Both selection writes and offline boot
  preparation use one lock. There is no permanent manager process.
- Enabling checks a pinned digest, signed mount, release fields, ownership,
  modes, file types, attributes, collisions and a restricted path set. The
  profile only covers named binaries, licenses, release metadata, matching
  units and a user preset. Avoid caches, arbitrary scripts, and boot files.
- Shared intent lives in `/var/lib/dakota-catalog/enabled/`. Boot preparation
  checks cached images separately and creates volatile selections under
  `/run/extensions` before the stock systemd merge. Boot never downloads,
  switches an image, or vetoes a bootc update. An unavailable selection is
  retained; turn it off and back on to fetch the new approved pin.
- Disabling refuses a detected running executable and keeps the image and
  application data. The administrator-only `remove ID` operation removes
  just the disabled catalog revision after checking hard links, running
  executables and loop attachments. It is **not** a general garbage collector.
  Never vacuum unrelated revisions. No UI action deletes data.
- Digest pins are deployment-owned. Native sysupdate can deliver independent
  app versions, but changing the approved set independently of the host is
  **not** implemented. There is no automatic update, retry daemon, migration,
  continuous health monitoring, automatic retention policy or production
  signing workflow. Host pin changes can temporarily make a selection
  unavailable. Do not use for boot-critical software or remote access.
- Path checks and the workload snapshot do not make concurrent administrator
  actions atomic. Unmanaged images can still break a global merge. A merged
  image does not imply service readiness, network connectivity, user-session
  refresh or revocation of permissions.

Run `just validate` for offline tests, both normal host graphs and the
opt-in host and ISO tools graph. Include
actual KVM installation, invalid signatures and downloads, service checks,
bootc upgrade/rollback, disabled and busy states, offline restart, and
PolicyKit cancellation in qualification. Do not run these on the live host.
