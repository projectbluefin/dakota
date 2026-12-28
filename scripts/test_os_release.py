#!/usr/bin/env python3
"""IMAGE_REF in include/os-release.yml must not claim signature verification.

No containers signature policy covers ghcr.io/projectbluefin yet
(projectbluefin/common#1133): /etc/containers/policy.json falls through to
insecureAcceptAnything and no projectbluefin key ships. os-release IMAGE_REF
and the baked image-info.json image-ref must therefore use the unverified
transport, and must match what files/firstboot/ublue-booted-image-sync writes
at boot for the same image, so a machine never reports both forms.
"""

import re
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]
OS_RELEASE = REPOSITORY / "include/os-release.yml"
SYNC = REPOSITORY / "files/firstboot/ublue-booted-image-sync"
ELEMENTS = (
    REPOSITORY / "elements/oci/os-release.bst",
    REPOSITORY / "elements/bluefin-nvidia/os-release.bst",
)
# Every published image name: os-release-repo for each element and option.
REPOS = ("dakota", "dakota-gaming", "dakota-nvidia", "dakota-nvidia-gaming")


def image_ref_template() -> str:
    matches = re.findall(r'^\s*IMAGE_REF:\s*"([^"]*)"\s*$',
                         OS_RELEASE.read_text(), re.MULTILINE)
    if len(matches) != 1:
        raise AssertionError(f"expected one IMAGE_REF in {OS_RELEASE}, found {matches}")
    return matches[0]


def sync_prefix(case: str) -> str:
    """The prefix ublue-booted-image-sync writes for a transport:signature case."""
    match = re.search(rf'^\s*{re.escape(case)}\)\s*prefix="([^"]*)"\s*;;',
                      SYNC.read_text(), re.MULTILINE)
    if not match:
        raise AssertionError(f"{SYNC} has no prefix for case {case}")
    return match.group(1)


class ImageRefTests(unittest.TestCase):
    def test_image_ref_is_unverified(self) -> None:
        template = image_ref_template()
        self.assertNotIn("ostree-image-signed", template)
        self.assertTrue(template.startswith("ostree-unverified-registry:"), template)

    def test_image_ref_matches_booted_image_sync_for_each_image(self) -> None:
        # bootc reports transport "registry" and no signature for these
        # images, so ublue-booted-image-sync takes the registry:insecure case.
        prefix = sync_prefix("registry:insecure")
        template = image_ref_template()
        for repo in REPOS:
            with self.subTest(repo=repo):
                self.assertEqual(template.replace("%{os-release-repo}", repo),
                                 f"{prefix}ghcr.io/projectbluefin/{repo}")

    def test_os_release_and_image_info_share_the_value(self) -> None:
        text = OS_RELEASE.read_text()
        self.assertIn('IMAGE_REF="${IMAGE_REF}"', text)
        self.assertIn('"image-ref": "${IMAGE_REF}"', text)

    def test_elements_do_not_override_image_ref(self) -> None:
        for element in ELEMENTS:
            with self.subTest(element=element.name):
                text = element.read_text()
                self.assertIn("include/os-release.yml", text)
                self.assertNotIn("IMAGE_REF", text)
                self.assertNotIn("ostree-image-signed", text)


if __name__ == "__main__":
    unittest.main()
