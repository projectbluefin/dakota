"""AppArmor is active, its profiles have their includes, and the boot test checks it."""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import iso_smoke_boot as smoke  # noqa: E402


def console(lsm: str, profiles: list[str]) -> str:
    # The serial port ends lines with CR LF.
    return "\r\n".join([smoke.FAILED_UNITS, smoke.END, smoke.APPARMOR, lsm, *profiles,
                        smoke.APPARMOR_END, smoke.PASSED, ""])


ACTIVE = "lockdown,capability,landlock,apparmor,bpf,ima"
ENFORCED = [f"{name} (enforce)" for name in smoke.ENFORCED_PROFILES]


class KernelTests(unittest.TestCase):
    def test_apparmor_is_the_only_exclusive_module(self):
        config = (REPO / "files/linux/dakota-config.sh").read_text()
        order = re.search(r'^value_str LSM "([^"]+)"$', config, re.M).group(1).split(",")
        for module in ("apparmor", "landlock", "lockdown", "bpf"):
            self.assertIn(module, order)
        for module in ("selinux", "smack", "tomoyo"):
            self.assertNotIn(module, order)
        self.assertRegex(config, r"(?m)^remove SECURITY_SELINUX$")

    def test_both_kernels_check_the_final_config(self):
        for name in ("linux-fdsdk", "linux-ogc"):
            element = (REPO / f"elements/core/{name}.bst").read_text()
            self.assertIn("""grep -q '^CONFIG_LSM="[^"]*,apparmor,' .config""", element)
            self.assertIn("grep -q '^# CONFIG_SECURITY_SELINUX is not set$' .config", element)
            self.assertIn(". ./dakota-config.sh", element)


class ProfileTests(unittest.TestCase):
    def test_profiles_are_an_explicit_dependency(self):
        self.assertIn("- bluefin/apparmor-profiles.bst", (REPO / "elements/bluefin/deps.bst").read_text())

    def test_shared_files_are_installed(self):
        element = (REPO / "elements/bluefin/apparmor-profiles.bst").read_text()
        for directory in ("abi", "abstractions", "local", "tunables"):
            self.assertIn(f'"${{src}}/{directory}"', element)

    def test_libvirt_can_read_vm_files_behind_the_var_links(self):
        element = (REPO / "elements/bluefin/apparmor-profiles.bst").read_text()
        self.assertIn("@{HOMEDIRS}+=/var/home/", element)
        self.assertIn("/var/{mnt,opt,srv}/** r,", element)


class OldContainerTests(unittest.TestCase):
    """Containers made while SELinux was active mount /sys/fs/selinux, which is gone."""

    HOOK = json.loads((REPO / "files/podman/50-drop-selinuxfs-mount.json").read_text())

    def test_the_hook_is_in_the_image(self):
        self.assertIn("- bluefin/podman-selinuxfs-hook.bst", (REPO / "elements/bluefin/deps.bst").read_text())
        element = (REPO / "elements/bluefin/podman-selinuxfs-hook.bst").read_text()
        # "podman build" as root fails if it finds a precreate hook in the default folder.
        self.assertIn("/containers/dakota-hooks.d/50-drop-selinuxfs-mount.json", element)
        self.assertNotIn("oci/hooks.d", element)
        self.assertIn("/containers/containers.conf.d/50-dakota-hooks.conf", element)
        config = (REPO / "files/podman/50-dakota-hooks.conf").read_text()
        self.assertIn('hooks_dir = ["/usr/share/containers/dakota-hooks.d", {append=true}]', config)
        self.assertIn("- freedesktop-sdk.bst:components/jq.bst", element)

    def test_it_only_filters_the_configuration(self):
        self.assertEqual(self.HOOK["stages"], ["precreate"])
        self.assertEqual(self.HOOK["hook"]["path"], "/usr/bin/jq")

    @unittest.skipUnless(shutil.which("jq"), "needs jq")
    def test_only_the_selinux_mount_is_dropped(self):
        def run(config: dict) -> dict:
            args = ["jq", *self.HOOK["hook"]["args"][1:]]
            return json.loads(subprocess.run(args, input=json.dumps(config), text=True,
                                             capture_output=True, check=True).stdout)

        kept = [{"destination": path} for path in ("/sys", "/sys/fs/cgroup", "/sys/fs/selinux2", "/x/sys/fs/selinux")]
        rest = {"process": {"env": ["A=\u00fc<>&\""], "rlimits": [{"hard": 2**64 - 1}]}}
        self.assertEqual(run({**rest, "mounts": [*kept, {"destination": "/sys/fs/selinux"}]}), {**rest, "mounts": kept})
        self.assertEqual(run({**rest, "mounts": kept}), {**rest, "mounts": kept})
        self.assertEqual(run(rest), rest)


class BootCheckTests(unittest.TestCase):
    def test_passes_when_profiles_are_enforced(self):
        self.assertEqual(smoke.apparmor_problem(console(ACTIVE, ENFORCED)), "")

    def test_fails_when_selinux_holds_the_slot(self):
        problem = smoke.apparmor_problem(console("lockdown,capability,landlock,selinux,bpf,ima", []))
        self.assertIn("not an active", problem)

    def test_fails_when_a_profile_is_missing_or_only_complains(self):
        self.assertIn("virtqemud", smoke.apparmor_problem(
            console(ACTIVE, [line for line in ENFORCED if "virtqemud" not in line])))
        self.assertIn("dnsmasq", smoke.apparmor_problem(
            console(ACTIVE, [line.replace("dnsmasq (enforce)", "dnsmasq (complain)") for line in ENFORCED])))

    def test_fails_without_a_report(self):
        self.assertIn("did not report", smoke.apparmor_problem(smoke.PASSED))

    def test_failed_units_are_still_read(self):
        self.assertEqual(smoke.failed_units(console(ACTIVE, ENFORCED)), [])

    def test_pull_request_boots_require_apparmor(self):
        self.assertIn('"--require-apparmor"', (REPO / "scripts/pr_test.py").read_text())


if __name__ == "__main__":
    unittest.main()
