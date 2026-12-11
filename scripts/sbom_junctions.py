#!/usr/bin/env python3
"""Record the freedesktop-sdk junction in a buildstream-sbom SPDX document.

buildstream-sbom walks `bst show --deps all`, which lists the elements inside
freedesktop-sdk.bst but not the junction element itself. Without this, the
SBOM never says which Freedesktop SDK release an image is built on.

The entry follows buildstream-sbom's own layout: an element package
(`SPDXRef-freedesktop-sdk.bst`, the image's root DEPENDS_ON it) GENERATED_FROM
a source package (`SPDXRef-freedesktop-sdk.bst-0`) that carries the release
in versionInfo.

Usage: python3 scripts/sbom_junctions.py dakota.spdx.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
JUNCTION = "elements/freedesktop-sdk.bst"
ALIASES = "include/aliases.yml"
ELEMENT_NAME = "freedesktop-sdk.bst"
PACKAGE_NAME = "freedesktop-sdk"

RELEASE_REF = re.compile(r"freedesktop-sdk-([0-9]+\.[0-9]+(?:\.[0-9]+)*)-[0-9]+-g[0-9a-f]{40}")
GIT_SOURCE = re.compile(
    r"^- kind: git_repo\n(?:  .*\n)*?  url: (?P<url>\S+)\n(?:  .*\n)*?  ref: (?P<ref>\S+)$",
    re.MULTILINE,
)


class SbomError(Exception):
    pass


def junction_source(repo: Path = REPO) -> tuple[str, str]:
    """Return (download URL, ref) of the junction's git_repo source."""
    element = (repo / JUNCTION).read_text()
    match = GIT_SOURCE.search(element)
    if not match:
        raise SbomError(f"{JUNCTION}: no git_repo source with url and ref")
    url, ref = match["url"], match["ref"]
    alias, sep, rest = url.partition(":")
    if sep and not rest.startswith("//"):
        aliases = (repo / ALIASES).read_text()
        base = re.search(rf"^  {re.escape(alias)}: (\S+)$", aliases, re.MULTILINE)
        if not base:
            raise SbomError(f"{ALIASES}: no alias {alias!r} for {url}")
        url = base[1] + rest
    return url, ref


def release(ref: str) -> str | None:
    match = RELEASE_REF.fullmatch(ref)
    return match[1] if match else None


def root_id(doc: dict) -> str:
    roots = [
        rel["relatedSpdxElement"]
        for rel in doc.get("relationships", [])
        if rel.get("spdxElementId") == "SPDXRef-DOCUMENT" and rel.get("relationshipType") == "DESCRIBES"
    ]
    if len(roots) != 1:
        raise SbomError(f"expected one package DESCRIBED by the document, found {len(roots)}")
    return roots[0]


def add_junction(doc: dict, url: str, version: str) -> bool:
    """Add the junction packages and relationships. Return False if already there."""
    element_id = f"SPDXRef-{ELEMENT_NAME}"
    source_id = f"{element_id}-0"
    existing = {pkg.get("SPDXID") for pkg in doc.get("packages", [])}
    if element_id in existing or source_id in existing:
        return False
    ref = [{"referenceCategory": "OTHER", "referenceType": "bst-element", "referenceLocator": ELEMENT_NAME}]
    doc.setdefault("packages", []).extend([
        {
            "name": PACKAGE_NAME,
            "SPDXID": element_id,
            "filesAnalyzed": False,
            "downloadLocation": "NOASSERTION",
            "externalRefs": ref,
        },
        {
            "SPDXID": source_id,
            "filesAnalyzed": False,
            "name": PACKAGE_NAME,
            "downloadLocation": url,
            "versionInfo": version,
            "sourceInfo": "git_repo",
            "externalRefs": [dict(r) for r in ref],
        },
    ])
    doc.setdefault("relationships", []).extend([
        {"spdxElementId": root_id(doc), "relationshipType": "DEPENDS_ON", "relatedSpdxElement": element_id},
        {"spdxElementId": element_id, "relationshipType": "GENERATED_FROM", "relatedSpdxElement": source_id},
    ])
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sbom", type=Path, help="SPDX JSON written by buildstream-sbom; rewritten in place")
    args = parser.parse_args(argv)

    try:
        url, ref = junction_source()
        version = release(ref)
        if version is None:
            # Keep publishing the SBOM; consumers that need a release reject a raw ref.
            print(f"warning: {JUNCTION} ref {ref} is not a release tag; recording the ref", file=sys.stderr)
            version = ref
        doc = json.loads(args.sbom.read_text())
        added = add_junction(doc, url, version)
    except (SbomError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if added:
        args.sbom.write_text(json.dumps(doc, indent=2))
        print(f"==> Added {PACKAGE_NAME} {version} to {args.sbom}")
    else:
        print(f"==> {args.sbom} already lists {ELEMENT_NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
