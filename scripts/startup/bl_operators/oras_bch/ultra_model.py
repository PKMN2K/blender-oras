# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decode GFL2 player model packages into the fork's editable mesh representation.

Format reference: https://github.com/gdkchan/SPICA/tree/master/SPICA/Formats/GFL2
"""

from math import isfinite
from struct import pack, unpack_from

import numpy as np

from . import bch, companions, read_assets, read_pica


def members(cm):
    if cm[:2] != b'CM':
        raise ValueError("Missing player CM package")
    offsets = companions.table(cm)
    if len(offsets) > 16:
        raise ValueError("Unexpected CM member count")
    return [cm[a:b] for a, b in zip(offsets, offsets[1:])]


def _slice(data, offset, length):
    if offset < 0 or offset + length > len(data):
        raise ValueError("Truncated GFL2 block")
    return data[offset:offset + length]


def _uint(data, pos):
    return unpack_from('<I', data, pos)[0]


def string(data, pos):
    end = pos + 1 + data[pos]
    return _slice(data, pos + 1, data[pos]).decode('ascii'), end


def package(data):
    magic, models, textures = unpack_from('<3I', data)
    if magic != 0x10000 or models != 1 or textures > 16:
        raise ValueError("Expected a single player model")
    records = []
    for i in range(1 + textures):
        name, pos = string(data, _uint(data, 24 + 4 * i))
        records.append((name, _uint(data, pos)))
    name, offset = records[0]
    if not name.startswith('p1_') or _uint(data, offset) != 0x15122117:
        raise ValueError("Expected an Ultra Sun male player model")
    return name, offset, dict(records[1:])


def model(data, offset):
    count = _uint(data, offset + 4)
    if not 1 < count <= 32 or data[offset + 16:offset + 24] != b'gfmodel\0':
        raise ValueError("Invalid player model header")
    pos = offset + 32
    stop = pos + _uint(data, offset + 24)
    # Shader, texture, material and mesh name dictionaries.
    for _ in range(4):
        pos += 4 + 68 * _uint(data, pos)
    pos += 96  # bounding vectors and transform
    pos += 16 + sum(unpack_from('<II', data, pos))
    n = _uint(data, pos)
    pos += 16
    if not 1 <= n <= 128:
        raise ValueError("Invalid player skeleton size")
    bones, indices = [], {}
    for _ in range(n):
        name, pos = string(data, pos)
        parent, pos = string(data, pos)
        srt = unpack_from('<9f', data, pos + 1)
        pos += 37
        if (not name or name in indices or (parent and parent not in indices) or
                not all(isfinite(v) for v in srt) or min(srt[:3]) <= 0 or pos > stop):
            raise ValueError("Invalid player bind pose")
        indices[name] = len(bones)
        bones.append(bch.Bone(name, indices.get(parent, -1), srt[:3], srt[3:6], srt[6:]))
    pos = stop
    sections = []
    for _ in range(count - 1):
        tag, length = unpack_from('<8sI', data, pos)
        sections.append((tag.rstrip(b'\0'), _slice(data, pos + 16, length)))
        pos += length + 16
    return bones, sections


def texture(data, pos=0):
    if _uint(data, pos) != 0x15041213:
        raise ValueError("Invalid player texture")
    w, h, fmt = unpack_from('<3H', data, pos + 104)
    # The male outfit uses RGB565, RGBA5551 and A8 masks. Also accept RGB(A)8.
    fmt = {2: 3, 3: 1, 4: 0, 0x17: 2, 0x26: 8}.get(fmt)
    if fmt is None or any(v < 8 or v > 512 or v % 8 for v in (w, h)):
        raise ValueError("Unsupported player texture layout")
    size = w * h * (4, 3, 2, 2, 0, 0, 0, 0, 1)[fmt]
    if size > _uint(data, pos + 24):
        raise ValueError("Truncated player texture")
    return read_pica.decode(_slice(data, pos + 128, size), fmt, w, h), fmt


def _commands(data):
    if len(data) % 4:
        raise ValueError("Unaligned PICA commands")
    # The ORAS command reader expects a pointer and word count.
    return pack('<II', 8, len(data) // 4) + data


def _vertices(commands, data, count):
    _, stride, fields, _ = read_pica._layout(_commands(commands), 0)
    if count * stride > len(data):
        raise ValueError("Truncated player vertices")
    attrs = {}
    for key, fixed, desc in fields:
        # GFL2 stores normalized integers directly, without BCH scale uniforms.
        if fixed is not None:
            if key not in (3, 7, 8):
                continue
            array = np.tile(np.asarray(fixed, dtype=np.float32), (count, 1))
            if key != 7:
                array /= 255
        else:
            at, dtype, width, _ = desc
            array = np.ndarray((count, width), dtype, buffer=data, offset=at,
                               strides=(stride, dtype.itemsize)).astype(np.float32)
            if key != 7 and dtype.kind in 'iu':
                array /= np.iinfo(dtype).max
        if not np.isfinite(array).all():
            raise ValueError("Invalid player vertex")
        if key in (4, 5, 6):
            # The common mesh builder flips V for H3D. GFL2 UVs already point up.
            array[:, 1] = 1 - array[:, 1]
        attrs[key] = array
    if not {0, 1, 4, 7, 8}.issubset(attrs) or attrs[0].shape[1] != 3 or attrs[1].shape[1] < 3:
        raise ValueError("Missing player position, normal, texture or skin attributes")
    return attrs


def batches(data, materials, bone_count):
    name = data[4:68].split(b'\0')[0].decode('ascii')
    count = _uint(data, 104)
    if not 1 <= count <= 16:
        raise ValueError("Invalid player draw count")
    pos = 128
    commands = []
    for i in range(count * 3):
        length, number, total = unpack_from('<3I', data, pos)
        if number != i or total != count * 3:
            raise ValueError("Unexpected player command list")
        commands.append(_slice(data, pos + 16, length))
        pos += 16 + length
    draws = []
    for _ in range(count):
        size = _uint(data, pos + 4)
        mat = _slice(data, pos + 8, size).split(b'\0')[0].decode('ascii')
        pos += 8 + size
        palette = tuple(data[pos + 1:pos + 1 + data[pos]])
        if mat not in materials or not 1 <= len(palette) <= 31 or max(palette) >= bone_count:
            raise ValueError("Unresolved player material or bone")
        draws.append((materials[mat], palette, *unpack_from('<4I', data, pos + 32)))
        pos += 48
    for i, (mat, palette, vc, ic, vb, ib) in enumerate(draws):
        regs = dict(read_pica.commands(_commands(commands[3 * i + 2]), 0))
        if (not 0 < vc <= 65536 or not 0 < ic <= 196608 or ic % 3 or regs.get(0x228) != ic or
                (regs.get(0x25e, 0) >> 8) & 3 or 0x227 not in regs):
            raise ValueError("Expected indexed player triangles")
        attrs = _vertices(commands[3 * i], _slice(data, pos, vb), vc)
        dtype = '<u2' if regs[0x227] >> 31 else 'u1'
        indices = np.frombuffer(_slice(data, pos + vb, ib), dtype, ic)
        pos += vb + ib
        if indices.max() >= vc:
            raise ValueError("Invalid player triangle index")
        yield read_assets.Mesh(name, mat, attrs, [(indices.reshape(-1, 3), palette, 1)])


def material_names(data):
    # Four hash/string pairs, material state and the first texture unit.
    pos = 0
    names = []
    for _ in range(4):
        name, pos = string(data, pos + 4)
        names.append(name)
    if not 1 <= _uint(data, pos + 168) <= 3:
        raise ValueError("Missing player sampler")
    texture_name, _ = string(data, pos + 176)
    return names[0], texture_name.removesuffix('.tga')
