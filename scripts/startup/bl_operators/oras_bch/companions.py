# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Map material animation slots to direct and nested BinLinker members."""

from struct import unpack_from, pack_into
from . import gf1


PACKS = {b'BS', b'PB', b'PK', b'MM'}


def table(data):
    n = gf1._uint(data, 0) >> 16
    if not n or len(data) < 8 + n * 4:
        raise ValueError("Invalid companion directory")
    offsets = unpack_from(f'<{n + 1}I', data, 4)
    if offsets[0] < 8 + n * 4 or offsets[-1] > len(data) or tuple(sorted(offsets)) != offsets:
        raise ValueError("Invalid companion offsets")
    return offsets


def nested(data):
    return len(data) >= 8 and all(65 <= b <= 90 for b in data[:2]) and data[:4] != b'BCH\0'


def banks(data):
    """Yield (path of section indices, first one-based slot, bytes) without closing holes."""
    from .read_assets import decompress, H3D
    kind = data[:2]
    if kind not in PACKS:
        return
    offsets = table(data)
    cursor = 1
    first = 2 if kind == b'MM' else 1
    for i in range(first, len(offsets) - 1):
        block = data[offsets[i]:offsets[i + 1]]
        if kind == b'BS' and i == 1 and nested(block):
            inner = table(block)
            entries = (((i, j), block[a:b]) for j, (a, b) in enumerate(zip(inner, inner[1:])))
        else:
            entries = [((i,), block)]
        for path, raw in entries:
            bch = decompress(raw) if raw[:1] in (b'\x10', b'\x11') else raw
            if bch[:4] == b'BCH\0':
                h = H3D(bch)
                count = h.uint(h.root + 9 * 12 + 4)
                yield path, cursor, bch
                cursor += max(count, 1)
            else:
                cursor += 1
        if kind in {b'MM', b'BS'}:
            break


def _rewrite(data, changes):
    offsets = table(data)
    out = bytearray(data[:offsets[0]])
    for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
        pack_into('<I', out, (i + 1) * 4, len(out))
        block = data[start:end]
        group = {key[1:]: value for key, value in changes.items() if key[0] == i}
        if group:
            if () in group:
                if block[:4] != b'BCH\0':
                    raise ValueError("Decompress the material member before replacing it")
                block = group[()]
            else:
                block = _rewrite(block, group)
            if start % 128 == end % 128 == 0:
                block += bytes(-len(block) % 128)
        out.extend(block)
    pack_into('<I', out, 4 * len(offsets), len(out))
    out.extend(data[offsets[-1]:])
    return bytes(out)


def replace(data, clips, first, fit):
    from . import material_anim, read_assets
    if data[:4] == b'BCH\0':
        return material_anim.replace(data, clips, first, fit)
    wanted = {i: clip for i, clip in enumerate(clips, first)}
    changes = {}
    for path, begin, block in banks(data):
        h = read_assets.H3D(block)
        count = h.uint(h.root + 9 * 12 + 4)
        keys = sorted(i for i in wanted if begin <= i < begin + count)
        if keys:
            changes[path] = material_anim.replace(block, [wanted.pop(k) for k in keys], keys[0] - begin + 1, fit)
    if wanted:
        raise ValueError(f"No material animation in original slot {min(wanted)}")
    return _rewrite(data, changes)
