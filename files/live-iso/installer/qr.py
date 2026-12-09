"""A QR code of a short text, as pixels the application can show.

libqrencode does the encoding. The library is on the ISO next to the
installer, not in the image, so it is loaded by path.
"""
from __future__ import annotations

import ctypes
import os

LIBRARY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "libqrencode.so")
# QRecLevel and QRencodeMode in qrencode.h.
LEVEL_M = 1
MODE_8 = 2
# The empty border the standard asks for, in modules.
QUIET_ZONE = 4


class Unavailable(Exception):
    """No QR code can be made here. The text it would carry is shown anyway."""


class _QRcode(ctypes.Structure):
    _fields_ = [("version", ctypes.c_int), ("width", ctypes.c_int),
                ("data", ctypes.POINTER(ctypes.c_ubyte))]


def modules(text: str, library: str = LIBRARY) -> list[list[bool]]:
    """The code for `text`, one row per list, True for a dark module."""
    try:
        lib = ctypes.CDLL(library)
    except OSError as error:
        raise Unavailable(str(error)) from error
    lib.QRcode_encodeString.restype = ctypes.POINTER(_QRcode)
    lib.QRcode_encodeString.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int]
    lib.QRcode_free.restype = None
    lib.QRcode_free.argtypes = [ctypes.POINTER(_QRcode)]
    # Version 0 lets the library pick the smallest code that fits; the last
    # argument keeps upper and lower case apart.
    code = lib.QRcode_encodeString(text.encode(), 0, LEVEL_M, MODE_8, 1)
    if not code:
        raise Unavailable("the text does not fit a QR code")
    try:
        width = code.contents.width
        data = code.contents.data
        # Bit 0 of each byte is the module's colour; the rest describes it.
        return [[bool(data[y * width + x] & 1) for x in range(width)] for y in range(width)]
    finally:
        lib.QRcode_free(code)


def pixels(rows: list[list[bool]], scale: int = 6) -> tuple[int, bytes]:
    """The code as an RGB image: its side in pixels, and the pixel data.

    Dark on white with the quiet zone around it, whatever the theme: a
    scanner needs that contrast.
    """
    side = (len(rows) + 2 * QUIET_ZONE) * scale
    white, black = b"\xff\xff\xff", b"\x00\x00\x00"
    border = white * side * QUIET_ZONE * scale
    margin = white * QUIET_ZONE * scale
    body = b"".join(
        (margin + b"".join((black if dark else white) * scale for dark in row) + margin) * scale
        for row in rows)
    return side, border + body + border
