#!/usr/bin/python3
"""Pick the installer's icon for this boot: one of Bluefin's dinosaurs.

dakota-installer-icon.service runs this before the display manager starts,
so the desktop finds the icon the first time it draws the installer. The
choice lasts for the boot: the live session and the new account's session
show the same one.
"""
from __future__ import annotations

import glob
import os
import random
import sys

LOGOS = "/usr/share/ublue-os/bluefin-logos"
FALLBACK = "chicken.png"
# Named by the desktop entry (data/org.projectbluefin.Installer.desktop).
ICON = "/run/dakota-installer/icon.png"
SIZE = 256


def candidates(logos: str = LOGOS, choose=random.choice) -> list[str]:
    """The images to try, in order: a random one, then the fallback."""
    found = sorted(glob.glob(os.path.join(logos, "*.png")))
    order = [choose(found)] if found else []
    fallback = os.path.join(logos, FALLBACK)
    if fallback in found and fallback not in order:
        order.append(fallback)
    return order


def write_square(source: str, target: str) -> None:
    """Save `source` centred on a transparent square, so it is not stretched."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    image = GdkPixbuf.Pixbuf.new_from_file(source)
    if not image.get_has_alpha():
        image = image.add_alpha(False, 0, 0, 0)
    width, height = image.get_width(), image.get_height()
    side = max(width, height)
    square = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, side, side)
    square.fill(0)
    image.copy_area(0, 0, width, height, square, (side - width) // 2, (side - height) // 2)
    square = square.scale_simple(SIZE, SIZE, GdkPixbuf.InterpType.BILINEAR)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    square.savev(f"{target}.new", "png", [], [])
    os.replace(f"{target}.new", target)


def main() -> int:
    if os.path.exists(ICON):
        return 0
    for source in candidates():
        try:
            write_square(source, ICON)
        except Exception as error:  # an unreadable image: try the next one
            print(f"{source}: {error}", file=sys.stderr)
            continue
        print(f"installer icon: {os.path.basename(source)}", file=sys.stderr)
        return 0
    # Without an icon the desktop shows its generic one.
    print(f"no usable image in {LOGOS}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
