# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""PICA200 commands for a single diffuse sampler and smooth-skinned geometry.

Register numbers and uniform conventions follow the H3D command streams in
gdkchan/SPICA. All addresses supplied here are offsets in the BCH raw section.
The caller adds raw-buffer relocations, including the attribute base address.
"""

from math import cos, sin
from struct import pack, unpack


def floats(*values):
    return unpack('<%dI' % len(values), pack('<%df' % len(values), *values))


class Commands(list):
    def set(self, reg, *values, mask=15, increment=False):
        header = reg | (mask << 16) | ((len(values) - 1) << 20) | (int(increment) << 31)
        self.extend((values[0], header, *values[1:]))
        if len(self) % 2:
            self.append(0)

    def end(self):
        if len(self) % 4 == 0:
            self.extend((0, 0))
        self.set(0x23D, 1)
        return pack('<%dI' % len(self), *self)


def texture(unit, width, height, fmt, offset, levels):
    c = Commands()
    dim, kind = ((0x82, 0x8E), (0x92, 0x96), (0x9A, 0x9E))[unit]
    c.set(dim, width << 16 | height)
    c.set(dim + 2, levels)
    c.set(dim + 3, offset)
    c.set(kind, fmt)
    return c.end()


def sampler(wrap, nearest, enabled=1, wraps=()):
    c = Commands()
    c.set(0x80, 0, 0, 0, mask=0)
    c.set(0x80, 0x11000 | enabled)
    for i, (dim, kind) in enumerate(((0x82, 0x8E), (0x92, 0x96), (0x9A, 0x9E))):
        c.set(dim - 1, 0)
        c.set(dim, 0)
        u, v = wraps[i * 2:i * 2 + 2] if wraps else (wrap, wrap) if i == 0 else (2, 2)
        c.set(dim + 1, u << 12 | v << 8 | ((0 if nearest else 0x22) if i == 0 else 0x20))
        c.set(dim + 2, 0)
        c.set(dim + 3, 0)
        c.set(kind, 12)
    return c.end()


def uv_offset(mode, sx, sy, angle, tx, ty):
    c, s = cos(angle), sin(angle)
    if mode == 2:
        return 0.5 - sx * (c * (tx + 0.5) + s * (ty - 0.5)), 0.5 + sy * (-s * (tx + 0.5) + c * (ty - 0.5))
    if mode == 1:
        return -sx * (c * tx + s * ty), sy * (s * tx - c * ty)
    return sx * (0.5 * (s - c + 1) - tx), sy * (0.5 * (1 - s - c) - ty)


def _uv_matrix(values):
    mode, sx, sy, angle, tx, ty = values
    if not sx and not sy:
        return (0,) * 12
    u, v = uv_offset(*values)
    c, s = cos(angle), sin(angle)
    return u, 0, -sx * s, sx * c, v, 0, sy * c, sy * s, 0, 1, 0, 0


def fragment(cutout, uv=(), tev=None):
    c = Commands()
    # Preserve the six imported combiner stages. New models use one sampler.
    tev = tev or {}
    for i, reg in enumerate((0xC0, 0xC8, 0xD0, 0xD8, 0xF0, 0xF8)):
        stage = tev['stages'][i] if tev else (0x30003 if i == 0 else 0xF000F, 0, 0, 0, 0)
        c.set(reg, *stage, increment=True)
    c.set(0xE0, tev.get('update', 0), mask=2)
    c.set(0xFD, tev.get('buffer', 0xFFFFFFFF))
    c.set(0x100, 0xE40100, mask=3)
    c.set(0x101, 0x1010000)
    c.set(0x104, tev.get('alpha', 0x7F61 if cutout else 0), mask=3)
    c.set(0x105, 0)
    c.set(0x106, 0)
    c.set(0x107, 0x1F51)
    c.set(0x40, 0)
    c.set(0x111, 1)
    c.set(0x110, 1)
    access_offset = len(c)
    for reg, value in enumerate((0, 15, 2, 2), 0x112):
        c.set(reg, value, mask=1)
    # Float uniforms use WZYX ordering. UV2 only needs the first two rows.
    uv = uv or (0, 1, 1, 0, 0, 0) + (0,) * 12
    matrices = [v for i in (0, 6, 12) for v in _uv_matrix(uv[i:i + 6])]
    c.set(0x2C0, 0x8000000B)
    c.set(0x2C1, *floats(*matrices[:32]))
    for index, values in ((19, (uv[11], uv[10], uv[5], uv[4])), (10, (0, 0, 0, 0)),
                          (20, (1, 1, 1, 1)), (21, (1, 1, 1, 1)), (85, (1, 8, 1, 8))):
        c.set(0x2C0, 0x80000000 | index, *floats(*values), increment=True)
    return c.end(), access_offset


def enable(offset):
    c = Commands()
    # Position, normal, RGBA, UV0, UV1, four local bone IDs and four weights.
    c.set(0x2B9, 0xA0000006, mask=11)
    c.set(0x242, 6, mask=1)
    c.set(0x2BB, 0x08754310)
    c.set(0x2BC, 0)
    c.set(0x200, 0, 0x0DD77DBB, 0x60000000, offset, 0x06543210, 0x70340000, increment=True)
    c.set(0x2C0, 0x80000006, 0, 0, 0, 0, increment=True)
    c.set(0x2C0, 0x80000007)
    c.set(0x2C1, *floats(1 / 255, 0, 1, 1, 0.01, 0, 1, 1))
    return c.end()


def disable():
    c = Commands()
    c.set(0x203, 0, 0, 0, increment=True)
    for reg in range(0x208, 0x227, 3):
        c.set(reg, 0)
    return c.end()


def draw(offset, count, uniforms):
    c = Commands()
    c.set(0x2B0, 0x7FFF0000 | uniforms)
    c.set(0x25F, 1)
    c.set(0x227, offset)
    c.set(0x228, count)
    c.set(0x245, 0, mask=1)
    c.set(0x22F, 1)
    c.set(0x245, 1, mask=1)
    c.set(0x231, 1)
    for _ in range(2):
        c.set(0x25E, 0, mask=8)
    return c.end()
