# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PICA200 command streams, attributes, indices and base-mip texture decoding."""

from struct import unpack_from

import numpy as np

from .texture import MODIFIERS


def _float24(words):
    # Four s1e7m16 values are stored across three registers, W first.
    bits = (words[0] << 64) | (words[1] << 32) | words[2]
    values = []
    for i in range(4):
        v = (bits >> (24 * i)) & 0xFFFFFF
        mantissa = 1 + (v & 65535) / 65536
        f = mantissa * 2.0 ** (((v >> 16) & 127) - 63) if v & 0x7FFFFF else 0
        values.append(-f if v & 0x800000 else f)
    return tuple(values)


def commands(data, field):
    at, count = unpack_from('<II', data, field)
    if not 0 < count <= 65536 or not at or at + 4 * count > len(data):
        raise ValueError("Invalid PICA command pointer or size")
    end = at + 4 * count
    while at < end:
        first, head = unpack_from('<II', data, at)
        extra = (head >> 20) & 2047
        if at + 8 + 4 * extra > end:
            raise ValueError("Truncated PICA command")
        register = head & 0xFFFF
        yield register, first
        for i in range(extra):
            if head >> 31:
                register += 1
            yield register, unpack_from('<I', data, at + 8 + 4 * i)[0]
        at += 8 + 4 * (extra + (extra & 1))


def registers(data, field):
    """Read shader constants from both mesh and material command streams."""
    regs, uniforms, fixed = {}, {}, {}
    uid, fid, size, values = 0, 0, 4, []
    for reg, value in commands(data, field):
        regs[reg] = value
        if reg == 0x2C0:
            uid, size, values = value & 255, 4 if value >> 31 else 3, []
        elif 0x2C1 <= reg <= 0x2C8:
            values.append(value)
            if len(values) == size:
                if size == 4:
                    uniforms[uid] = np.array(values[::-1], dtype='<u4').view('<f4').tolist()
                else:
                    uniforms[uid] = _float24(values)
                uid += 1
                values = []
        elif reg == 0x232:
            fid = value
        elif reg == 0x235:
            fixed[fid] = _float24([regs.get(j, 0) for j in range(0x233, 0x236)])
    return regs, uniforms, fixed


def _layout(data, field):
    regs, uniforms, fixed = registers(data, field)
    formats = regs.get(0x201, 0) | (regs.get(0x202, 0) << 32)
    perm = regs.get(0x2BB, 0) | (regs.get(0x2BC, 0) << 32)
    layout = regs.get(0x204, 0) | (regs.get(0x205, 0) << 32)
    stride = (layout >> 48) & 255
    total = regs.get(0x242, formats >> 60) + 1
    if not stride or total > 12 or not regs.get(0x203):
        raise ValueError("Unsupported PICA vertex layout")
    scales = (*uniforms.get(7, (1, 1, 1, 1)), *uniforms.get(8, (1, 1, 1, 0.01)))
    fields = []
    offset = 0
    for i in range(total):
        const = formats & (1 << (48 + i))
        j = i if const else (layout >> (4 * i)) & 15
        key = (perm >> (j * 4)) & 15
        if const:
            fields.append((key, fixed.get(i, (0, 0, 0, 0)), None))
            continue
        bits = (formats >> (j * 4)) & 15
        width = 1 + (bits >> 2)
        dtype = np.dtype(('i1', 'u1', '<i2', '<f4')[bits & 3])
        if dtype.itemsize > 1:
            offset += offset & 1
        factor = scales[key] if key <= 6 else scales[7] if key == 8 else 1.0
        fields.append((key, None, (offset, dtype, width, factor)))
        offset += width * dtype.itemsize
    if offset > stride:
        raise ValueError("Vertex attributes exceed the PICA stride")
    return regs[0x203], stride, fields, uniforms.get(6, (0, 0, 0, 0))


def vertices(data, field, count):
    start, stride, fields, shift = _layout(data, field)
    if not 1 <= count <= 65536 or start + stride * count > len(data):
        raise ValueError("Invalid vertex buffer range")
    result = {}
    for name, constant, desc in fields:
        if constant is not None:
            a = np.broadcast_to(np.asarray(constant, dtype=np.float32), (count, 4))
        else:
            offset, dtype, width, factor = desc
            a = np.ndarray((count, width), dtype=dtype, buffer=data, offset=start + offset,
                           strides=(stride, dtype.itemsize)).astype(np.float32)
            a *= factor
        if not np.isfinite(a).all():
            raise ValueError("Non-finite PICA vertex attribute")
        result[name] = a
    if 0 not in result or result[0].shape[1] < 3:
        raise ValueError("Missing vertex positions")
    result[0] = result[0][:, :3] + np.asarray(shift[:3], dtype=np.float32)
    return result


def triangles(data, field):
    regs = dict(commands(data, field))
    value, count = regs.get(0x227, 0), regs.get(0x228, 0)
    at, wide = value & 0x7FFFFFFF, bool(value >> 31)
    if not at or count > 3000000 or at + count * (2 if wide else 1) > len(data):
        raise ValueError("Invalid index buffer")
    v = np.frombuffer(data, '<u2' if wide else 'u1', count, at)
    primitive = (regs.get(0x25E, 0) >> 8) & 3
    if primitive == 1:
        result = np.stack((v[:-2], v[1:-1], v[2:]), axis=1)
        result[1::2] = result[1::2, [1, 0, 2]]
    elif primitive == 2:
        result = np.stack((np.full_like(v[2:], v[0]), v[1:-1], v[2:]), axis=1)
    elif count % 3 == 0:
        result = v.reshape(-1, 3)
    else:
        raise ValueError("Incomplete triangle list")
    return result[(result[:, 0] != result[:, 1]) & (result[:, 1] != result[:, 2]) &
                  (result[:, 0] != result[:, 2])]


def _etc(buf, alpha):
    # CTR ETC1 stores each block as a little-endian uint64. Alpha, if
    # present, comes first. Pixel selectors are indexed in column order.
    raw = np.frombuffer(buf, '<u4').reshape(-1, 4 if alpha else 2)
    result = np.empty((len(raw), 16, 4), dtype=np.uint8)
    index = np.arange(16, dtype=np.uint32)
    for start in range(0, len(raw), 4096):
        part, pixels = raw[start:start + 4096], result[start:start + 4096]
        sel, h = part[:, -2], part[:, -1]
        packed = ((h[:, None] >> np.array([24, 16, 8], np.uint32)) & 255).astype(np.int32)
        diff = (h & 2)[:, None] != 0
        a = packed >> 3
        b = np.clip(a + ((packed + 4) & 7) - 4, 0, 31)
        first = np.where(diff, (a << 3) | (a >> 2), (packed >> 4) * 17)
        last = np.where(diff, (b << 3) | (b >> 2), (packed & 15) * 17)
        right = np.where((h & 1)[:, None] != 0, (index % 4) >= 2, index >= 8)
        code = ((sel[:, None] >> index) & 1) | ((sel[:, None] >> (index + 15)) & 2)
        table = np.where(right, ((h >> 2) & 7)[:, None], ((h >> 5) & 7)[:, None])
        rgb = np.where(right[:, :, None], last[:, None], first[:, None])
        pixels[:, :, :3] = np.clip(rgb + MODIFIERS[table, code, None], 0, 255)
        if alpha:
            pixels[:, :, 3] = ((part[:, index // 8] >> ((index % 8) * 4)) & 15) * 17
        else:
            pixels[:, :, 3] = 255
    return result.reshape(-1, 2, 2, 4, 4, 4).transpose(0, 1, 4, 2, 3, 5).reshape(-1, 8, 8, 4)


def decode(buf, fmt, w, h):
    """Return top-down RGBA8 without applying Blender's colour management."""
    if fmt in (12, 13):
        tiles = _etc(buf, fmt == 13)
    else:
        rgba = np.full((w * h, 4), 255, dtype=np.uint8)
        p = np.frombuffer(buf, np.uint8)
        if fmt in (0, 1):
            rgba[:, :4 - fmt] = p.reshape(-1, 4 - fmt)[:, ::-1]
        elif fmt in (2, 3, 4):
            word = np.frombuffer(buf, '<u2')
            sizes = ((5, 5, 5, 1), (5, 6, 5, 0), (4, 4, 4, 4))[fmt - 2]
            bit = 16
            for j, width in enumerate(sizes):
                bit -= width
                if width:
                    mask = (1 << width) - 1
                    rgba[:, j] = (((word >> bit) & mask) * 255 + mask // 2) // mask
        elif fmt == 6:
            rgba[:, :2] = p.reshape(-1, 2)[:, ::-1]
            rgba[:, 2] = 0
        else:
            if fmt >= 10:
                p = np.stack((p & 15, p >> 4), axis=1).ravel() * 17
            if fmt in (5, 7, 9, 10):
                lum = p[1::2] if fmt == 5 else (p >> 4) * 17 if fmt == 9 else p
                rgba[:, :3] = lum[:, None]
            if fmt in (5, 8, 9, 11):
                rgba[:, 3] = p[0::2] if fmt == 5 else (p & 15) * 17 if fmt == 9 else p
        i = np.arange(64)
        x = (i & 1) | ((i >> 1) & 2) | ((i >> 2) & 4)
        y = ((i >> 1) & 1) | ((i >> 2) & 2) | ((i >> 3) & 4)
        tiles = np.empty((len(rgba) // 64, 8, 8, 4), dtype=np.uint8)
        tiles[:, y, x, :] = rgba.reshape(-1, 64, 4)
    return tiles.reshape(h // 8, w // 8, 8, 8, 4).transpose(0, 2, 1, 3, 4).reshape(h, w, 4)


def read_texture(data, at, name):
    regs = dict(commands(data, at))
    dim, offset, fmt = regs.get(0x82, 0), regs.get(0x85, 0), data[at + 24]
    w, h = (dim >> 16) & 0x7ff, dim & 0x7ff
    if fmt >= 14 or any(n < 8 or n > 1024 or n % 8 for n in (w, h)):
        raise ValueError(f"Unsupported PICA texture '{name}' ({w}×{h}, format {fmt})")
    size = w * h * (32, 24, 16, 16, 16, 16, 16, 8, 8, 8, 4, 4, 4, 8)[fmt] // 8
    if not offset or offset + size > len(data):
        raise ValueError(f"Truncated texture '{name}'")
    return decode(memoryview(data)[offset:offset + size], fmt, w, h), fmt
