#!/usr/bin/python3
"""Developer-tool management; firewall receipts authorize only our own cleanup."""

import ast
import fcntl
import json
import os
import re
import select
import stat
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

BREW = "/home/linuxbrew/.linuxbrew/bin/brew"
VMM_APP_ID = "org.virt_manager.virt-manager"
# The sandbox ships libvirt daemons but no emulator. Without this add-on the
# session daemon VMM starts for itself reports no QEMU and cannot create a VM.
VMM_QEMU_ADDON = "org.virt_manager.virt_manager.Extension.Qemu"
VMM_CONNECTIONS = "org.virt-manager.virt-manager.connections"
VMM_SYSTEM_URI = "qemu:///system"
VMM_SESSION_URI = "qemu:///session"
DEFAULT_REMOTE = "flathub"
# Only the Brewfile forms Dakota ships are understood; anything else fails
# closed rather than being silently skipped.
FLATPAK_ENTRY = re.compile(
    r'^\s*flatpak\s+"(?P<id>[^"]+)"\s*(?:,\s*remote:\s*"(?P<remote>[^"]+)")?\s*(?:#.*)?$'
)
FLATPAK_LINE = re.compile(r"^\s*flatpak(\s|$)")
APP_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
FIREWALL_RECEIPT = Path("/var/lib/dakota/virtualization/firewall.json")
# libvirt's own rule only trusts the libvirt group, so an administrator would be
# asked for a password every time Virtual Machine Manager opens its system
# connection. Setup owns this file only while it holds exactly this text.
POLKIT_RULE = Path("/etc/polkit-1/rules.d/50-dakota-libvirt.rules")
# Only polkitd and root may look inside rules.d, so this marker is how the
# unprivileged disable action learns that a rule may still need removing.
POLKIT_RECEIPT = FIREWALL_RECEIPT.parent / "polkit-rule"
POLKIT_RULE_TEXT = """\
// Written by ujust setup-virtualization; its disable action removes this file
// while it is unmodified. Administrators sitting at this machine manage system
// libvirt without a password. That access is equivalent to root.
polkit.addRule(function(action, subject) {
    if (action.id == "org.libvirt.unix.manage" &&
        subject.local && subject.active && subject.isInGroup("wheel")) {
        return polkit.Result.YES;
    }
});
"""
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
NETWORK_SYSFS = Path("/sys/class/net")
FIREWALL = ("sudo", "-n", "timeout", "15s", "firewall-cmd")
VIRSH = (
    "sudo", "-n", "timeout", "15s", "virsh", "--readonly",
    "--connect", "qemu:///system",
)
FIREWALL_SCOPES = {"permanent": ("--permanent",), "runtime": ()}
DRIVERS = (
    "qemu",
    "interface",
    "network",
    "nodedev",
    "nwfilter",
    "secret",
    "storage",
    "proxy",
)
SERVICES = tuple(f"virt{driver}d.service" for driver in DRIVERS)
# Never use virt*.socket globs: those would include remote TCP/TLS listeners.
SOCKETS = tuple(
    f"virt{driver}d{suffix}.socket"
    for driver in DRIVERS
    for suffix in ("", "-ro", "-admin")
)
HELPERS = (
    "virtlogd.socket",
    "virtlogd-admin.socket",
    "virtlockd.socket",
    "virtlockd-admin.socket",
)
BOOT_UNITS = SERVICES + SOCKETS + HELPERS
FOREIGN_UNITS = (
    "libvirtd.service",
    *(f"libvirtd{suffix}.socket" for suffix in ("", "-ro", "-admin", "-tcp", "-tls")),
    "virtproxyd-tcp.socket",
    "virtproxyd-tls.socket",
    "virtvboxd.service",
    "virtvboxd.socket",
    "libvirt-guests.service",
)


class SetupError(Exception):
    """A failed operation that should be reported without a traceback."""


def run(
    *args: str, capture: bool = False, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Run argument vectors only. Never interpolate a selection into a shell command."""
    try:
        return subprocess.run(
            args,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            env=env,
            check=False,
        )
    except OSError as error:
        raise SetupError(f"Could not run {args[0]}: {error}") from error


def checked(*args: str, capture: bool = False) -> str:
    result = run(*args, capture=capture)
    if result.returncode:
        raise SetupError(
            f"{args[0]} {args[1]} failed with exit code {result.returncode}."
        )
    return result.stdout or ""


def choose(header: str, options: list[str], *, multiple: bool = False) -> list[str]:
    flags = ["--no-limit", "--selected="] if multiple else []
    result = run("gum", "choose", *flags, f"--header={header}", *options, capture=True)
    if result.returncode in (1, 130, -2):  # Escape or Ctrl-C: no selection, no action.
        return []
    if result.returncode:
        raise SetupError("Could not display the menu.")
    selected = result.stdout.splitlines()
    selected = [item for item in selected if item]
    if any(item not in options for item in selected) or (
        not multiple and len(selected) > 1
    ):
        raise SetupError("Unknown menu selection; nothing was changed.")
    return list(dict.fromkeys(selected))


def confirm(prompt: str) -> bool:
    result = run("gum", "confirm", "--default=false", prompt)
    if result.returncode not in (0, 1, 130, -2):
        raise SetupError("Could not display the confirmation; nothing was changed.")
    return result.returncode == 0


def parse_brewfile(path: str) -> list[tuple[str, str]]:
    """Return (app id, remote) for each Flatpak entry; formula, cask and tap lines are brew's."""
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as error:
        raise SetupError(f"Cannot read Brewfile {path}: {error}") from error
    entries = []
    for line in lines:
        if not FLATPAK_LINE.match(line):
            continue
        match = FLATPAK_ENTRY.match(line)
        if not match:
            raise SetupError(
                f"Unsupported Flatpak entry in {path}: {line.strip()} "
                "Only 'flatpak \"id\"' with an optional 'remote:' is understood."
            )
        entries.append((match.group("id"), match.group("remote") or DEFAULT_REMOTE))
    return entries


def installed_flatpaks() -> set[str]:
    installed = set()
    for scope in ("system", "user"):
        result = run(
            "flatpak", "list", f"--{scope}", "--app", "--columns=application",
            capture=True,
        )
        installed.update(line for line in (result.stdout or "").splitlines() if line)
    return installed


def session_is_remote() -> bool:
    session = os.environ.get("XDG_SESSION_ID")
    if not session:
        return False
    result = run(
        "loginctl", "show-session", session, "-p", "Remote", "--value", capture=True
    )
    return result.returncode == 0 and (result.stdout or "").strip() == "yes"


def install_flatpaks(requests: list[tuple[str, str]]) -> None:
    """Install missing system Flatpaks so polkit can still ask for a password.

    Homebrew's bundle command always runs `flatpak install -y`. That flag does
    more than answer the "Proceed?" question: it marks the transaction
    non-interactive and the system helper then asks polkit with user
    interaction forbidden. Flatpak's shipped polkit rule lets wheel users in a
    local, active session install without a password, so seated desktops never
    notice, but a session without a seat (SSH, gnome-remote-desktop) needs an
    admin password and nothing is allowed to ask for it: every install fails
    with "Deploy not allowed for user" and no prompt.

    Flatpak only reads the "Proceed?" answer when stdin and stdout are both
    terminals; anything else counts as "no". So `--assumeyes` is dropped
    exactly when a terminal is present, letting Flatpak's own text polkit
    agent prompt on the tty, and kept otherwise so scripted callers behave as
    they always have. Already-installed apps are skipped so the transaction
    never fails on "already installed".
    """
    installed = installed_flatpaks()
    pending: dict[str, list[str]] = {}
    seen = set()
    for app_id, remote in requests:
        if app_id in seen:
            continue
        seen.add(app_id)
        if app_id in installed:
            print(f"{app_id} is already installed; leaving it unchanged.")
            continue
        pending.setdefault(remote, []).append(app_id)
    if not pending:
        print("All requested Flatpaks are already installed.")
        return
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if interactive and session_is_remote():
        print(
            "This session has no seat, so Flatpak will ask for your password before installing."
        )
    failed = []
    for remote, apps in pending.items():
        flags = [] if interactive else ["--assumeyes"]
        result = run("flatpak", "install", "--system", *flags, remote, *apps)
        if result.returncode:
            failed.append(f"{remote} (exit code {result.returncode})")
    if failed:
        raise SetupError("Flatpak installation failed from: " + ", ".join(failed))


def flatpak_install_command(args: list[str]) -> int:
    """CLI entry: dakota-devmode flatpak-install [--file BREWFILE]... [APP_ID]..."""
    usage = "Usage: dakota-devmode flatpak-install [--file BREWFILE]... [APP_ID]..."
    requests: list[tuple[str, str]] = []
    pending = list(args)
    while pending:
        arg = pending.pop(0)
        if arg == "--file":
            if not pending:
                print(usage, file=sys.stderr)
                return 2
            requests.extend(parse_brewfile(pending.pop(0)))
        elif arg.startswith("--file="):
            requests.extend(parse_brewfile(arg[len("--file="):]))
        elif arg.startswith("-"):
            print(usage, file=sys.stderr)
            return 2
        elif APP_ID.match(arg):
            requests.append((arg, DEFAULT_REMOTE))
        else:
            print(f"Invalid app ID: {arg}", file=sys.stderr)
            return 2
    if not requests:
        print(usage, file=sys.stderr)
        return 2
    install_flatpaks(requests)
    return 0


def flatpak_ids(scope: str, kind: str) -> list[str]:
    """IDs of the installed refs of one kind ("app" or "runtime") in one installation."""
    return checked(
        "flatpak", "list", f"--{scope}", f"--{kind}", "--columns=application",
        capture=True,
    ).splitlines()


def vmm_scope() -> str:
    """Installation `flatpak run` uses for VMM, or "". It prefers the user's own."""
    for scope in ("user", "system"):
        if VMM_APP_ID in flatpak_ids(scope, "app"):
            return scope
    return ""


def install_vmm_qemu_addon(scope: str) -> None:
    """Install the add-on that fills VMM's extension point.

    Flatpak only mounts an extension from the app's own architecture and
    branch, and only finds it in the app's installation, so all three and the
    remote are read from the installed app instead of being assumed.
    """
    if VMM_QEMU_ADDON in flatpak_ids(scope, "runtime"):
        print("The Virtual Machine Manager QEMU add-on is already installed; leaving it unchanged.")
        return
    info = ("flatpak", "info", f"--{scope}")
    ref = checked(*info, "--show-ref", VMM_APP_ID, capture=True).strip().split("/")
    origin = checked(*info, "--show-origin", VMM_APP_ID, capture=True).strip()
    if len(ref) != 4 or ref[:2] != ["app", VMM_APP_ID] or not all(ref) or not origin:
        raise SetupError("Could not identify the installed Virtual Machine Manager.")
    # Same terminal rule as install_flatpaks: --assumeyes forbids polkit prompts.
    flags = [] if sys.stdin.isatty() and sys.stdout.isatty() else ["--assumeyes"]
    result = run(
        "flatpak", "install", f"--{scope}", *flags, origin,
        f"runtime/{VMM_QEMU_ADDON}/{ref[2]}/{ref[3]}",
    )
    if result.returncode:
        raise SetupError(
            f"Installing the Virtual Machine Manager QEMU add-on failed (exit code {result.returncode})."
        )


def vmm_connection_setting(key: str, value: list[str] | None = None) -> list[str]:
    """Read, or with a value write, one string-list key of VMM's connection list.

    The Flatpak keeps its settings in a keyfile inside its own data directory,
    not in the host dconf database, so only gsettings run inside the sandbox
    reads and writes what the application itself will see.
    """
    gsettings = ("flatpak", "run", "--command=gsettings", VMM_APP_ID)
    if value is not None:
        text = "[" + ", ".join(f"'{item}'" for item in value) + "]"
        checked(*gsettings, "set", VMM_CONNECTIONS, key, text, capture=True)
        return value
    text = checked(*gsettings, "get", VMM_CONNECTIONS, key, capture=True).strip()
    try:
        # An empty list is printed with its GVariant type: "@as []".
        parsed = ast.literal_eval(text.removeprefix("@as "))
    except (ValueError, SyntaxError) as error:
        raise SetupError(f"Unexpected Virtual Machine Manager setting {key}: {text}") from error
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise SetupError(f"Unexpected Virtual Machine Manager setting {key}: {text}")
    return parsed


def configure_vmm_connections() -> None:
    """Give a VMM without connections the two that work in the sandbox.

    VMM picks its first connection by looking for /usr/bin/qemu*, which the
    sandbox never has, so a fresh profile opens on "Could not detect a default
    hypervisor" although both connections work. Only an empty list is filled:
    a list the user has edited is theirs. The session connection is listed but
    not opened automatically, because opening it starts a private daemon.
    """
    existing = vmm_connection_setting("uris")
    if existing:
        print(
            "Virtual Machine Manager already has connections ("
            + ", ".join(existing)
            + "); leaving them unchanged."
        )
        return
    uris = [VMM_SYSTEM_URI, VMM_SESSION_URI]
    vmm_connection_setting("uris", uris)
    vmm_connection_setting("autoconnect", [VMM_SYSTEM_URI])
    if (
        vmm_connection_setting("uris") != uris
        or vmm_connection_setting("autoconnect") != [VMM_SYSTEM_URI]
    ):
        raise SetupError("Virtual Machine Manager did not keep its new connections.")
    print(
        f"Virtual Machine Manager connections added: {VMM_SYSTEM_URI} (opens automatically) "
        f"and {VMM_SESSION_URI}. Restart Virtual Machine Manager if it is open."
    )


@dataclass(frozen=True)
class App:
    name: str
    package: str
    manager: str
    scope: str = ""

    @property
    def label(self) -> str:
        source = "Homebrew" if self.manager == "brew" else f"Flatpak, {self.scope}"
        return f"{self.name} ({source})"


# Only these known developer apps are eligible for removal. Fonts, CLI tools,
# image packages and unrelated applications are deliberately outside this catalog.
APPS = (
    App("Visual Studio Code", "ublue-os/tap/visual-studio-code-linux", "brew"),
    App(
        "Visual Studio Code Insiders",
        "ublue-os/tap/visual-studio-code-linux@insiders",
        "brew",
    ),
    App("VSCodium", "ublue-os/tap/vscodium-linux", "brew"),
    App("Antigravity IDE", "ublue-os/tap/antigravity-ide-linux", "brew"),
    App("Zed", "ublue-os/tap/zed-linux", "brew"),
    App("JetBrains Toolbox", "ublue-os/tap/jetbrains-toolbox-linux", "brew"),
    App("GNOME Builder", "org.gnome.Builder", "flatpak"),
    App("Clapgrep", "de.leopoldluley.Clapgrep", "flatpak"),
    App("Embellish", "io.github.getnf.embellish", "flatpak"),
    App("Podman Desktop", "io.podman_desktop.PodmanDesktop", "flatpak"),
    App("Dev Toolbox", "me.iepure.devtoolbox", "flatpak"),
    App("Virtual Machine Manager", VMM_APP_ID, "flatpak"),
)


def installed_apps() -> list[App]:
    apps = []
    if os.access(BREW, os.X_OK):
        casks = set(
            checked(
                BREW, "list", "--cask", "--full-name", "-1", capture=True
            ).splitlines()
        )
        apps.extend(
            app for app in APPS if app.manager == "brew" and app.package in casks
        )
    for scope in ("system", "user"):
        packages = set(
            checked(
                "flatpak",
                "list",
                f"--{scope}",
                "--app",
                "--columns=application",
                capture=True,
            ).splitlines()
        )
        apps.extend(
            replace(app, scope=scope)
            for app in APPS
            if app.manager == "flatpak" and app.package in packages
        )
    return apps


def uninstall_apps() -> None:
    try:
        inventory = {app.label: app for app in installed_apps()}
    except SetupError as error:
        raise SetupError(
            f"Could not inspect installed apps; nothing will be removed. {error}"
        ) from error
    if not inventory:
        print("No supported developer apps are installed. Nothing to uninstall.")
        return
    print("Choose apps with x, then Enter. Nothing is preselected; Escape cancels.")
    print(
        "System Flatpaks are shared by every user. Close selected apps before removing them."
    )
    selections = choose(
        "Uninstall selected developer apps", list(inventory), multiple=True
    )
    if not selections:
        return
    for label in selections:
        print(f"Remove: {label}")
    print(
        "User data, fonts, VM definitions and disks are kept. No zap or data cleanup is performed."
    )
    print("Removing JetBrains Toolbox does not uninstall the IDEs it manages.")
    print("Removing Virtual Machine Manager also removes its QEMU add-on.")
    print("This does not disable libvirt or remove image-owned QEMU/libvirt.")
    if not confirm("Uninstall only these selected apps?"):
        return
    failed = []
    for label in selections:
        app = inventory[label]
        try:
            if app.manager == "brew":
                result = run(
                    BREW,
                    "uninstall",
                    "--cask",
                    app.package,
                    env={**os.environ, "HOMEBREW_NO_AUTOREMOVE": "1"},
                )
            else:
                # No --assumeyes: it would forbid polkit from prompting, and
                # main() already guarantees a terminal for the confirmation.
                result = run(
                    "flatpak",
                    "uninstall",
                    f"--{app.scope}",
                    "--app",
                    "--no-related",
                    app.package,
                )
                # --no-related keeps the add-on, and nothing else can use it.
                if (
                    app.package == VMM_APP_ID
                    and not result.returncode
                    and VMM_QEMU_ADDON in flatpak_ids(app.scope, "runtime")
                ):
                    result = run(
                        "flatpak",
                        "uninstall",
                        f"--{app.scope}",
                        "--runtime",
                        "--no-related",
                        VMM_QEMU_ADDON,
                    )
            if result.returncode:
                failed.append(label)
        except SetupError as error:
            print(error, file=sys.stderr)
            failed.append(label)
    if failed:
        raise SetupError(
            "Could not uninstall: "
            + ", ".join(failed)
            + ". Other selections were attempted. Retry with: ujust uninstall-dev-apps"
        )
    print("Selected apps uninstalled; user data was kept.")


@dataclass(frozen=True)
class UnitState:
    name: str
    load: str
    boot: str
    active: str

    @property
    def enabled(self) -> bool:
        # Treat nonstandard enablement as configured, not as safe to ignore.
        return self.boot not in (
            "",
            "disabled",
            "masked",
            "masked-runtime",
            "not-found",
        )

    @property
    def running(self) -> bool:
        # Transitional states must not be mistaken for an inactive service.
        return self.active not in ("inactive", "failed")


def unit_states(units: tuple[str, ...]) -> dict[str, UnitState]:
    output = checked(
        "systemctl",
        "show",
        "--property=Id,LoadState,UnitFileState,ActiveState",
        *units,
        capture=True,
    )
    states = {}
    for block in output.strip().split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if not all(
            key in fields for key in ("Id", "LoadState", "UnitFileState", "ActiveState")
        ):
            raise SetupError(
                "Incomplete systemd state; refusing to change virtualization."
            )
        states[fields["Id"]] = UnitState(
            fields["Id"],
            fields["LoadState"],
            fields["UnitFileState"],
            fields["ActiveState"],
        )
    if set(states) != set(units):
        raise SetupError(
            "Could not inspect every requested unit; refusing to change virtualization."
        )
    return states


def virtualization_preflight() -> dict[str, UnitState]:
    states = unit_states(BOOT_UNITS)
    for state in states.values():
        if state.load != "loaded":
            raise SetupError(
                f"{state.name} is {state.load}. Missing or masked units must be resolved manually; "
                "nothing was changed."
            )
    # Do not silently migrate or reconfigure somebody's existing deployment.
    for state in unit_states(FOREIGN_UNITS).values():
        if state.enabled or state.running:
            raise SetupError(
                f"{state.name} is active or enabled. Manage this existing libvirt setup manually; "
                "nothing was changed."
            )
    return states


def default_nat_network(xml: str) -> tuple[str, str] | None:
    """Return bridge and UUID only for the standard-zone default NAT network."""
    try:
        network = ET.fromstring(xml)
    except ET.ParseError as error:
        raise SetupError("Could not parse the default libvirt network XML.") from error
    if network.tag != "network" or network.findtext("name") != "default":
        raise SetupError("Unexpected default libvirt network XML.")
    forward = network.find("forward")
    bridge = network.find("bridge")
    if forward is None or forward.get("mode") != "nat":
        return None
    if bridge is None:
        raise SetupError("The default NAT network has no bridge.")
    if bridge.get("zone", "libvirt") != "libvirt":
        return None
    name = bridge.get("name", "")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}", name):
        raise SetupError("The default NAT network has no usable bridge name.")
    try:
        network_uuid = str(uuid.UUID(network.findtext("uuid", "")))
    except ValueError as error:
        raise SetupError("The default NAT network has no valid UUID.") from error
    return name, network_uuid


def current_default_nat() -> tuple[str, str] | None:
    networks = checked(
        *VIRSH, "net-list", "--all", "--persistent", "--name", capture=True
    ).splitlines()
    if "default" not in networks:
        return None
    live = default_nat_network(checked(*VIRSH, "net-dumpxml", "default", capture=True))
    saved = default_nat_network(
        checked(*VIRSH, "net-dumpxml", "--inactive", "default", capture=True)
    )
    if live != saved:
        raise SetupError(
            "The default network's live and saved bridge/zone settings differ; "
            "resolve the pending network changes manually before retrying."
        )
    return live


@contextmanager
def firewall_receipt_lock(name: str = "firewall.lock"):
    """Root-owned locks serialize operations and receipt updates independently."""
    directory = FIREWALL_RECEIPT.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o755)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise SetupError("Untrusted virtualization firewall state directory.")
    fd = os.open(directory / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise SetupError("Untrusted virtualization firewall lock.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise SetupError("Another virtualization operation is running; wait for it to finish and retry.") from error
        yield
    finally:
        os.close(fd)


def operation_lock_worker() -> None:
    """Hold the machine-wide lock until the unprivileged parent's pipe closes."""
    with firewall_receipt_lock("operation.lock"):
        print("virtualization-lock-ready", flush=True)
        sys.stdin.read()


@contextmanager
def virtualization_operation_lock():
    # Keep the menu and user Flatpak inventory unprivileged. Only this small
    # lock holder runs as root; EOF releases its lock even if the parent exits.
    try:
        process = subprocess.Popen(
            ["sudo", "-n", "/usr/bin/python3", str(Path(__file__).resolve()), "_operation-lock"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
    except OSError as error:
        raise SetupError(f"Could not start virtualization operation lock: {error}") from error
    try:
        ready, _, _ = select.select([process.stdout], [], [], 15)
        if not ready or process.stdout.readline() != "virtualization-lock-ready\n":
            raise SetupError("Could not acquire virtualization operation lock; check the diagnostic above and retry.")
        yield
        if process.poll() is not None:
            raise SetupError("Virtualization operation lock exited unexpectedly; verify current state before retrying.")
    finally:
        process.stdin.close()
        process.stdin = None
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()


def firewall_recovery() -> str:
    """Read-only evidence, not permission to erase or adopt uncertain policy."""
    return (
        f"\nOwnership record: {FIREWALL_RECEIPT}\n"
        "Read-only inspection commands (a missing record is not proof of ownership):\n"
        f"  sudo cat {FIREWALL_RECEIPT}\n"
        "  sudo virsh --readonly --connect qemu:///system net-dumpxml --inactive default\n"
        "  sudo firewall-cmd --zone=libvirt --list-interfaces\n"
        "  sudo firewall-cmd --permanent --zone=libvirt --list-interfaces\n"
        "Keep the record and existing rules until an administrator has reviewed their ownership. "
        "Do not delete the record to force a retry."
    )


def load_firewall_receipt() -> dict | None:
    try:
        fd = os.open(FIREWALL_RECEIPT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise SetupError("Untrusted virtualization firewall receipt." + firewall_recovery())
        try:
            if info.st_size > 16384:
                raise ValueError("oversized receipt")
            receipt = json.loads(stream.read(16384))
            if not isinstance(receipt, dict) or set(receipt) != {
                "version", "bridge", "uuid", "boot_id", "permanent", "runtime"
            }:
                raise ValueError("unexpected receipt fields")
            if type(receipt["version"]) is not int or receipt["version"] != 1 or not re.fullmatch(
                r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}", receipt["bridge"]
            ):
                raise ValueError("unexpected receipt version or bridge")
            uuid.UUID(receipt["uuid"])
            uuid.UUID(receipt["boot_id"])
            if any(receipt[scope] not in ("none", "pending", "owned") for scope in FIREWALL_SCOPES):
                raise ValueError("unexpected ownership status")
        except (ValueError, TypeError, AttributeError) as error:
            raise SetupError("Invalid firewall receipt; refusing automatic changes." + firewall_recovery()) from error
    # A new boot's runtime binding belongs to libvirt/firewalld, not this helper.
    boot_id = BOOT_ID.read_text().strip()
    if receipt["boot_id"] != boot_id:
        receipt["runtime"] = "none"
        receipt["boot_id"] = boot_id
    return receipt


def save_firewall_receipt(receipt: dict) -> None:
    """Atomic, durable receipt update inside the root-owned locked directory."""
    if all(receipt[scope] == "none" for scope in FIREWALL_SCOPES):
        FIREWALL_RECEIPT.unlink(missing_ok=True)
    else:
        fd, name = tempfile.mkstemp(prefix=".firewall-", dir=FIREWALL_RECEIPT.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(receipt, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, FIREWALL_RECEIPT)
        finally:
            Path(name).unlink(missing_ok=True)
    fd = os.open(FIREWALL_RECEIPT.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def firewall_bindings(bridge: str) -> dict[str, str]:
    bindings = {}
    for scope, flags in FIREWALL_SCOPES.items():
        zones = checked(*FIREWALL, *flags, "--get-zones", capture=True).split()
        if "libvirt" not in zones:
            raise SetupError("The libvirt firewall zone is missing; check the image/firewalld configuration.")
        bindings[scope] = ""
        # --get-zone-of-interface exits 2 for 'no zone' AND CLI errors.
        # Successful listings avoid interpreting an error as an unbound bridge.
        for zone in zones:
            interfaces = checked(
                *FIREWALL, *flags, f"--zone={zone}", "--list-interfaces", capture=True
            ).split()
            if bridge in interfaces:
                if bindings[scope]:
                    raise SetupError(f"{bridge} appears in multiple {scope} firewall zones; refusing changes.")
                bindings[scope] = zone
    return bindings


def setup_virtualization_firewall() -> None:
    """Root worker, called with the receipt lock held."""
    receipt = load_firewall_receipt()
    checked(*FIREWALL, "--state", capture=True)
    network = current_default_nat()
    if network is None:
        if receipt:
            raise SetupError("The recorded default network changed." + firewall_recovery())
        print("No standard default NAT network; custom networking was not changed or verified.")
        return
    bridge, network_uuid = network
    if receipt and (receipt["bridge"], receipt["uuid"]) != network:
        raise SetupError("The recorded default network changed." + firewall_recovery())
    if receipt is None:
        receipt = {
            "version": 1, "bridge": bridge, "uuid": network_uuid,
            "boot_id": BOOT_ID.read_text().strip(), "permanent": "none", "runtime": "none",
        }
    bindings = firewall_bindings(bridge)
    for scope, zone in bindings.items():
        if zone not in ("", "libvirt"):
            # Once an administrator changes a binding, never reclaim it from
            # a stale receipt if they later move it back to libvirt themselves.
            receipt[scope] = "none"
            save_firewall_receipt(receipt)
            raise SetupError(
                f"{bridge} already belongs to firewall zone {zone}; "
                "leaving custom policy unchanged. Review it manually before retrying."
            )
        if zone and receipt[scope] == "pending":
            raise SetupError(
                "An interrupted firewall addition has uncertain ownership; "
                "Existing bindings were not adopted." + firewall_recovery()
            )
    # Persist intent BEFORE adding, then ownership only AFTER verification.
    # A crash in between is ambiguous, never permission to delete somebody's rule.
    for scope, flags in FIREWALL_SCOPES.items():
        if not bindings[scope]:
            receipt[scope] = "pending"
            save_firewall_receipt(receipt)
            checked(*FIREWALL, *flags, "--zone=libvirt", f"--add-interface={bridge}")
            interfaces = checked(
                *FIREWALL, *flags, "--zone=libvirt", "--list-interfaces", capture=True
            ).split()
            if bridge not in interfaces:
                raise SetupError(f"The libvirt firewall zone binding for {bridge} did not persist.")
            receipt[scope] = "owned"
            save_firewall_receipt(receipt)
    for flags in FIREWALL_SCOPES.values():
        interfaces = checked(
            *FIREWALL, *flags, "--zone=libvirt", "--list-interfaces", capture=True
        ).split()
        if bridge not in interfaces:
            raise SetupError(f"The libvirt firewall zone binding for {bridge} did not persist.")
    save_firewall_receipt(receipt)
    print(f"Default NAT bridge {bridge}: libvirt firewall zone verified now and permanently.")


def cleanup_virtualization_firewall() -> None:
    """Root worker; never infer ownership from a bridge name or zone alone."""
    receipt = load_firewall_receipt()
    if receipt is None:
        print(
            "No helper-owned firewall bindings recorded; existing bindings were kept. "
            "Bindings added manually or by older setup versions cannot safely be removed automatically."
            + firewall_recovery()
        )
        return
    require_no_active_guests()
    checked(*FIREWALL, "--state", capture=True)
    network = current_default_nat()
    if network != (receipt["bridge"], receipt["uuid"]):
        raise SetupError("The recorded default network changed." + firewall_recovery())
    bridge = receipt["bridge"]
    # Session VMs or other users of this bridge may not appear in the system
    # connection's guest list. Do not disrupt their networking either.
    ports = NETWORK_SYSFS / bridge / "brif"
    if ports.is_dir() and any(ports.iterdir()):
        raise SetupError(
            f"{bridge} still has attached interfaces; refusing firewall cleanup. "
            "Stop other bridge users and retry disable."
        )
    bindings = firewall_bindings(bridge)
    if any(receipt[scope] == "pending" and zone == "libvirt" for scope, zone in bindings.items()):
        raise SetupError("An interrupted firewall addition has uncertain ownership." + firewall_recovery())
    # Runtime is normally libvirt-owned and is kept when it predates setup.
    # Do not remove a runtime rule backed by pre-existing permanent policy.
    if receipt["permanent"] == "none" and bindings["permanent"]:
        receipt["runtime"] = "none"
    for scope, flags in FIREWALL_SCOPES.items():
        if receipt[scope] == "owned" and bindings[scope] == "libvirt":
            checked(*FIREWALL, *flags, "--zone=libvirt", f"--remove-interface={bridge}")
            interfaces = checked(
                *FIREWALL, *flags, "--zone=libvirt", "--list-interfaces", capture=True
            ).split()
            if bridge in interfaces:
                raise SetupError(f"The {scope} firewall binding for {bridge} was not removed; retry disable.")
        elif receipt[scope] != "none" and bindings[scope]:
            print(f"Kept changed {scope} firewall policy for {bridge}; it is no longer helper-owned.")
        receipt[scope] = "none"
        save_firewall_receipt(receipt)
    print("Helper-owned firewall bindings removed; pre-existing and custom policy was kept.")


def read_polkit_rule() -> str | None:
    """Current rule text, or None when absent. Anything but a small regular file is refused."""
    try:
        fd = os.open(POLKIT_RULE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise SetupError(f"Unexpected {POLKIT_RULE}; leaving it unchanged.") from error
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise SetupError(f"Unexpected {POLKIT_RULE}; leaving it unchanged.")
        return stream.read(16384).decode("utf-8", errors="replace")


def setup_virtualization_polkit() -> None:
    """Root worker: let local administrators use system libvirt without a password."""
    existing = read_polkit_rule()
    if existing is not None and existing != POLKIT_RULE_TEXT:
        print(f"{POLKIT_RULE} was edited; leaving the administrator's version unchanged.")
        return
    if not POLKIT_RULE.parent.is_dir():
        raise SetupError(f"{POLKIT_RULE.parent} is missing; check the image's polkit configuration.")
    # Intent first: a marker without a rule only costs one harmless cleanup.
    POLKIT_RECEIPT.touch(mode=0o644)
    if existing is None:
        fd, name = tempfile.mkstemp(prefix=".dakota-libvirt-", dir=POLKIT_RULE.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                # polkitd runs unprivileged and must be able to read its rules.
                os.fchmod(stream.fileno(), 0o644)
                stream.write(POLKIT_RULE_TEXT)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, POLKIT_RULE)
        finally:
            Path(name).unlink(missing_ok=True)
        if read_polkit_rule() != POLKIT_RULE_TEXT:
            raise SetupError(f"{POLKIT_RULE} did not persist.")
    print("Local administrators can manage system libvirt without a password.")


def cleanup_virtualization_polkit() -> None:
    """Root worker: remove the rule only while it is still exactly what setup wrote."""
    existing = read_polkit_rule()
    if existing is not None and existing != POLKIT_RULE_TEXT:
        print(f"{POLKIT_RULE} was edited; it is no longer helper-owned and was kept.")
    elif existing is not None:
        POLKIT_RULE.unlink()
        print("Passwordless libvirt access for local administrators removed.")
    POLKIT_RECEIPT.unlink(missing_ok=True)


def root_worker(name: str) -> None:
    # Use system Python, including when testing an uninstalled draft. The root
    # worker owns receipts and rules; the ordinary user process never writes them.
    checked("sudo", "-n", "/usr/bin/python3", str(Path(__file__).resolve()), name)


def firewall_action(action: str) -> None:
    root_worker(f"_firewall-{action}")


def require_no_active_guests() -> None:
    try:
        guests = checked(*VIRSH, "list", "--name", capture=True)
    except SetupError as error:
        raise SetupError(
            "Cannot verify active guests; no firewall cleanup or deactivation was attempted. "
            "Inspect with: sudo systemctl status virtqemud.socket virtnetworkd.socket\n"
            "Restore local libvirt management access and retry ujust manage-virtualization. "
            "Starting libvirt can autostart configured guests; do not restart it blindly."
        ) from error
    if guests.strip():
        raise SetupError(
            f"Active guests prevent disabling virtualization:\n{guests.strip()}\n"
            "Shut them down yourself, then retry ujust manage-virtualization."
        )


def setup_virtualization() -> None:
    print(
        "Virtualization setup installs Virtual Machine Manager and activates its system libvirt backend together."
    )
    print(
        "Virtual Machine Manager also gets its QEMU add-on, and system and user session connections "
        "if it has none yet."
    )
    print(
        "This is a persistent, machine-wide change requiring administrator authorization."
    )
    print(
        "Remote TCP/TLS listeners stay disabled. Existing guest/network/pool autostart settings are respected."
    )
    print(
        "The default NAT bridge will be assigned to the libvirt firewall zone now and permanently. "
        "Custom network zones are not replaced; firewalld must be running."
    )
    print(
        "Administrators (wheel) sitting at this machine will manage system virtual machines without "
        "a password. That access is equivalent to root."
    )
    if not confirm(
        "Install VMM, enable local libvirt with passwordless administrator access "
        "and configure its default NAT firewall?"
    ):
        print("Virtualization setup skipped; no changes were made.")
        return
    try:
        virtualization_preflight()
        checked("sudo", "-v")
        with virtualization_operation_lock():
            # State may have changed while confirmation/authorization was pending.
            virtualization_preflight()
            # Verify the backend before installing the GUI, not just the package download.
            checked("sudo", "-n", "systemctl", "enable", *BOOT_UNITS)
            checked("sudo", "-n", "systemctl", "start", *SOCKETS, *HELPERS)
            states = unit_states(BOOT_UNITS)
            if any(state.boot != "enabled" for state in states.values()):
                raise SetupError("Some units were not persistently enabled.")
            if any(states[unit].active != "active" for unit in SOCKETS + HELPERS):
                raise SetupError("Some local sockets did not start.")
            checked(
                "sudo",
                "-n",
                "timeout",
                "15s",
                "virsh",
                "--readonly",
                "--connect",
                "qemu:///system",
                "list",
                "--name",
                capture=True,
            )
            firewall_action("setup")
            root_worker("_polkit-setup")
            scope = vmm_scope()
            if scope:
                print(
                    "Virtual Machine Manager is already installed; leaving it unchanged."
                )
            else:
                install_flatpaks([(VMM_APP_ID, DEFAULT_REMOTE)])
                scope = "system"
            install_vmm_qemu_addon(scope)
            configure_vmm_connections()
    except SetupError as error:
        raise SetupError(
            f"Virtualization setup incomplete: {error} Some changes may remain. "
            "Retry with: ujust setup-virtualization"
        ) from error
    print(
        "Virtual Machine Manager is installed and system libvirt is responding. No reboot is required."
    )


def disable_virtualization(states: dict[str, UnitState]) -> None:
    if not FIREWALL_RECEIPT.exists() and not POLKIT_RECEIPT.exists() and not any(
        state.enabled for state in states.values()
    ) and not any(states[unit].running for unit in SERVICES + SOCKETS):
        print("Local activation is already disabled and no firewall cleanup is pending.")
        return
    print(
        "Close VM managers first. Disabling affects every user and prevents normal VM autostart next boot."
    )
    print(
        "VM definitions, disks, installed apps and autostart preferences are kept; no guest is shut down."
    )
    print(
        "Logging/locking helpers are not stopped, because stopping them can disrupt guests."
    )
    print(
        "Only firewall bindings recorded as added by this helper are removed. "
        "Pre-existing and custom network policy is kept."
    )
    print(
        "Passwordless libvirt access added by setup is removed, unless its rule file was edited."
    )
    if not confirm("Check for active guests, clean up owned firewall bindings, then disable libvirt?"):
        return
    checked("sudo", "-v")
    # Never stop virtlogd or virtlockd: guests outside this connection, or started
    # concurrently after the check, may still need them. Only stop management units.
    try:
        with virtualization_operation_lock():
            states = virtualization_preflight()
            stopped = not any(states[unit].running for unit in SERVICES + SOCKETS)
            if stopped:
                # Libvirt was turned off outside this helper, so guests cannot
                # be checked. Revoking access never disrupts one; do not let
                # the grant outlive the service it was added for.
                root_worker("_polkit-cleanup")
                if not FIREWALL_RECEIPT.exists() and not any(
                    state.enabled for state in states.values()
                ):
                    print("Local activation was already disabled; passwordless access cleanup is complete.")
                    return
            require_no_active_guests()
            # Clean up while the management sockets still permit guest/network
            # checks. On failure leave them available for a safe, verified retry.
            firewall_action("cleanup")
            if not stopped:
                root_worker("_polkit-cleanup")
            checked("sudo", "-n", "systemctl", "disable", *BOOT_UNITS)
            checked("sudo", "-n", "systemctl", "stop", *SOCKETS, *SERVICES)
            states = unit_states(BOOT_UNITS)
            if any(state.enabled for state in states.values()) or any(
                states[unit].running for unit in SERVICES + SOCKETS
            ):
                raise SetupError("Some units remain enabled or active.")
    except SetupError as error:
        raise SetupError(
            f"Deactivation may be partially applied: {error} Inspect ujust manage-virtualization."
        ) from error
    print("Local management activation disabled. VM data and applications were kept.")
    print(
        "Logging/locking helpers may remain active until reboot. Administrators can still start units manually."
    )


def virtualization() -> None:
    states = unit_states(BOOT_UNITS)
    print(f"{'Unit':28} {'Load':12} {'Boot':12} Now")
    for state in states.values():
        print(f"{state.name:28} {state.load:12} {state.boot:12} {state.active}")
    print(
        "Setup installs VMM, starts local sockets now, and enables the drivers at boot for configured autostart objects."
    )
    print(
        "It does not create VMs, networks or storage pools. "
        "It lets local administrators manage system libvirt without a password."
    )
    selection = choose(
        "Manage system virtualization",
        [
            "Set up or repair virtualization (VMM + libvirt)",
            "Disable local activation",
            "Back",
        ],
    )
    if not selection or selection[0] == "Back":
        return
    if selection[0] == "Set up or repair virtualization (VMM + libvirt)":
        setup_virtualization()
    else:
        disable_virtualization(virtualization_preflight())


def menu() -> None:
    print(
        "Dakota developer setup: rerunning this command does not automatically turn anything off."
    )
    print(
        "Apps and virtualization are managed separately; there is no image switch or global enabled marker."
    )
    try:
        print(f"Installed supported developer apps: {len(installed_apps())}")
    except SetupError as error:
        print(f"Installed app inventory is unavailable: {error}", file=sys.stderr)
    try:
        state = unit_states(("virtqemud.socket",))["virtqemud.socket"]
        print(
            f"QEMU management socket: {state.load}, boot={state.boot or 'unavailable'}, now={state.active}."
        )
        print("Other units may differ; use Manage virtualization for full state.")
    except SetupError as error:
        print(f"System virtualization status is unavailable: {error}", file=sys.stderr)
    selection = choose(
        "Manage developer tools",
        [
            "Add or retry developer tools",
            "Manage virtualization",
            "Uninstall selected developer apps",
            "Exit",
        ],
    )
    if not selection or selection[0] == "Exit":
        return
    if selection[0] == "Add or retry developer tools":
        checked("ujust", "install-dev-tools")
    elif selection[0] == "Manage virtualization":
        virtualization()
    else:
        uninstall_apps()


def main() -> int:
    # Private sudo entry points; no interactive menu or Flatpak action runs as root.
    workers = {
        "_firewall-setup": setup_virtualization_firewall,
        "_firewall-cleanup": cleanup_virtualization_firewall,
        "_polkit-setup": setup_virtualization_polkit,
        "_polkit-cleanup": cleanup_virtualization_polkit,
    }
    if len(sys.argv) == 2 and sys.argv[1] == "_operation-lock":
        if os.geteuid() != 0:
            print("Virtualization locking requires administrator authorization.", file=sys.stderr)
            return 1
        try:
            operation_lock_worker()
        except (SetupError, OSError) as error:
            print(f"Virtualization lock unavailable: {error}", file=sys.stderr)
            return 1
        return 0
    if len(sys.argv) == 2 and sys.argv[1] in workers:
        if os.geteuid() != 0:
            print("Privileged virtualization operations require administrator authorization.", file=sys.stderr)
            return 1
        try:
            with firewall_receipt_lock():
                workers[sys.argv[1]]()
        except (SetupError, OSError) as error:
            kind = "Firewall" if "firewall" in sys.argv[1] else "Access rule"
            print(f"{kind} operation incomplete: {error}", file=sys.stderr)
            return 1
        return 0
    actions = {
        "menu": menu,
        "virtualization": virtualization,
        "setup": setup_virtualization,
        "uninstall": uninstall_apps,
    }
    if len(sys.argv) >= 2 and sys.argv[1] == "flatpak-install":
        # Also used by ujust recipes; must work without a terminal, where it
        # keeps the traditional --assumeyes behavior.
        try:
            return flatpak_install_command(sys.argv[2:])
        except SetupError as error:
            print(error, file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("\nInterrupted. Retry the same command to continue.", file=sys.stderr)
            return 130
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] not in actions):
        print(
            "Usage: dakota-devmode [menu|virtualization|setup|uninstall|flatpak-install ...]",
            file=sys.stderr,
        )
        return 2
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(
            "Run ujust devmode in a terminal to manage developer tools.",
            file=sys.stderr,
        )
        return 1
    try:
        actions[sys.argv[1] if len(sys.argv) == 2 else "menu"]()
    except SetupError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "\nInterrupted. Any operations already completed are kept; check current state before retrying.",
            file=sys.stderr,
        )
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
