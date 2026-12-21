# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small sfnt writer for monochrome, unhinted, simple quadratic-font glyphs.

No external Python modules or system font installation are required.
"""

import re
import struct

from .font_outline import UPM, BOTTOM, TOP

ASCENT = round(TOP * UPM)
DESCENT = round(BOTTOM * UPM)


def _pack(fmt, *fields):
    return struct.pack(">" + fmt, *fields)


def _pad(data):
    return data + bytes(-len(data) % 4)


def _checksum(data):
    return sum(n for n, in struct.iter_unpack(">I", _pad(data))) & 0xffffffff


def _search(count, unit):
    power = count.bit_length() - 1
    size = unit << power
    return size, power, count * unit - size


def _sfnt(tables):
    offset = 12 + 16 * len(tables)
    directory = bytearray(_pack("I4H", 0x10000, len(tables), *_search(len(tables), 16)))
    payload = bytearray()
    for tag, data in sorted(tables.items()):
        if tag == "head":
            adjustment = offset + 8
        directory.extend(_pack("4sIII", tag.encode("ascii"), _checksum(data), offset, len(data)))
        payload.extend(_pad(data))
        offset += len(_pad(data))
    output = directory + payload
    struct.pack_into(">I", output, adjustment, (0xB1B0AFBA - _checksum(output)) & 0xffffffff)
    return bytes(output)


def _names(family):
    ps = re.sub("[^a-zA-Z0-9-]", "", family.replace(" ", "-"))[:48] or "Pencil"
    names = {1: family, 2: "Regular", 3: "1.000;GPEN;" + ps + "-Regular", 4: family,
             5: "Version 1.000", 6: ps + "-Regular", 16: family, 17: "Regular"}
    directory = bytearray(_pack("3H", 0, len(names), 6 + 12 * len(names)))
    strings = bytearray()
    for key, string in names.items():
        data = string.encode("utf-16-be")
        directory.extend(_pack("6H", 3, 1, 0x0409, key, len(data), len(strings)))
        strings.extend(data)
    return directory + strings


def _mapping(cmap):
    # BMP format 4. Coalesce runs of adjacent codepoints with equal deltas.
    runs = []
    for cp, gid in sorted(cmap.items()):
        delta = (gid - cp) & 0xffff
        if runs and cp == runs[-1][1]+1 and delta == runs[-1][2]:
            runs[-1][1] = cp
        else:
            runs.append([cp, cp, delta])
    runs.append([65535, 65535, 1])
    n = len(runs)
    table = _pack("7H", 4, 16+8*n, 0, 2*n, *_search(n, 2))
    starts, ends, deltas = zip(*runs)
    table += _pack(f"{n}HH{n}H{n}H", *ends, 0, *starts, *deltas) + bytes(2*n)
    return _pack("2H2HI2HI", 0, 2, 0, 3, 20, 3, 1, 20) + table


def _glyph(rings):
    if not rings:
        return b"", (0, 0, 0, 0)
    pts = []
    ends = []
    for ring in rings:
        pts.extend(ring)
        ends.append(len(pts) - 1)
    xs, ys = zip(*pts)
    box = (min(xs), min(ys), max(xs), max(ys))
    data = _pack("5h", len(rings), *box) + _pack(f"{len(ends)}HH", *ends, 0)
    data += b"\x01" * len(pts)  # all on-curve, signed 16-bit deltas
    for values in (xs, ys):
        data += _pack(f"{len(pts)}h", *(b-a for a, b in zip((0,) + values, values)))
    return _pad(data), box


def _os2(cmap, average, box):
    ranges = [0] * 4
    for cp in cmap:
        for lo, hi, bit in ((0, 127, 0), (128, 255, 1), (256, 383, 2), (384, 591, 3),
                            (880, 1023, 7), (1024, 1279, 9), (8192, 8303, 31),
                            (8352, 8399, 33), (8592, 8703, 37), (9632, 9727, 45),
                            (9728, 9983, 46), (9984, 10175, 47), (12352, 12447, 49),
                            (12448, 12543, 50), (19968, 40959, 59)):
            if lo <= cp <= hi:
                ranges[bit//32] |= 1 << (bit%32)
                break
    return (_pack("Hh3H", 4, average, 400, 5, 0)
            + _pack("11h", 650, 600, 0, 75, 650, 600, 0, 350, 55, 260, 0)
            + bytes(10) + _pack("4I4s3H", *ranges, b"GPEN", 0xC0, min(cmap), max(cmap))
            + _pack("3h2H", ASCENT, DESCENT, 0, max(box[3], ASCENT), -min(box[1], DESCENT))
            + _pack("II2h3H", int(all(cp in cmap for cp in range(32, 127))), 0, 480, 700, 0, 32, 1))


def encode(family, shapes, spacing=55, space=350, aliases=False):
    family = " ".join(family.split())
    if not family or len(family) > 48 or not family.isprintable():
        raise ValueError("Enter a font family of 1 to 48 printable characters")
    if not shapes:
        raise ValueError("Draw a letter inside a labelled box first")
    if any(not 32 < ord(ch) < 0xffff or not ch.isprintable() for ch in shapes):
        raise ValueError("Use printable single characters in the Basic Multilingual Plane")
    missing = [[(60, 0), (60, 700), (510, 700), (510, 0)],
               [(125, 65), (445, 65), (445, 635), (125, 635)]]
    glyphs, cmap = [(missing, 570), ([], space)], {32: 1}
    for char, rings in sorted(shapes.items()):
        xs = [x for ring in rings for x, y in ring]
        left = min(xs)
        moved = [[(x-left+spacing, y) for x, y in ring] for ring in rings]
        cmap[ord(char)] = len(glyphs)
        glyphs.append((moved, max(xs)-left+2*spacing))
    if aliases:
        for cp in range(65, 91):
            if cp in cmap:
                cmap.setdefault(cp+32, cmap[cp])
    glyf, hmtx, offsets, boxes = bytearray(), bytearray(), [0], []
    for rings, advance in glyphs:
        record, bbox = _glyph(rings)
        glyf.extend(record)
        hmtx.extend(_pack("Hh", advance, bbox[0]))
        boxes.append(bbox)
        offsets.append(len(glyf))
    box = tuple(f(cols) for f, cols in zip((min, min, max, max), zip(*boxes)))
    count = len(glyphs)
    advances = [a for _, a in glyphs]
    right = min(a-b[2] for a, b in zip(advances, boxes))
    # Use a fixed revision timestamp so repeated exports are byte-identical.
    stamp = 3850070400
    head = _pack("4I2H2Q4h2H3h", 65536, 65536, 0, 0x5f0f3cf5, 3, UPM, stamp, stamp,
                 *box, 0, 8, 2, 1, 0)
    hhea = _pack("I3hH11hH", 65536, ASCENT, DESCENT, 0, max(advances), box[0], right,
                 box[2], 1, 0, 0, 0, 0, 0, 0, 0, count)
    maxp = _pack("I14H", 65536, count, max(sum(map(len, r)) for r, _ in glyphs),
                 max(len(r) for r, _ in glyphs), 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0)
    return _sfnt({"head": head, "hhea": hhea, "maxp": maxp, "loca": _pack(f"{count+1}I", *offsets),
                  "hmtx": hmtx, "glyf": glyf, "cmap": _mapping(cmap), "name": _names(family),
                  "OS/2": _os2(cmap, round(sum(advances)/count), box),
                  "post": _pack("IIhh5I", 0x30000, 0, -125, 55, 0, 0, 0, 0, 0)})
