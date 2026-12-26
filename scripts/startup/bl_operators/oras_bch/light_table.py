# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""H3D reflection tables. No bundled assets or dependency on bpy."""

from math import floor
from struct import error

from .read_pica import commands


def decode(word):
    # PICA200 stores a 12-bit intercept and sign-magnitude 11-bit slope.
    return (word & 4095) / 4095, ((word >> 12) & 2047) / (-2047 if word & 0x800000 else 2047)


def sample(words, cosine):
    """Signed index, including the fractional tail of the final bin."""
    x = cosine * 128
    index = max(-128, min(127, floor(x)))
    base, slope = decode(words[index & 255])
    return base + slope * (x - index)


def _sets(h):
    result = {}
    for table in h.entries(4):
        name = h.name(table + 8)
        for entry in h.array(table, 16, 1024):
            key = (name, h.name(entry + 12))
            if key not in result:
                result[key] = entry + 4
    return result


def read(h, params):
    """Resolve by table set AND sampler. Only decode referenced tables once."""
    try:
        if not hasattr(h, '_reflection_sets'):
            h._reflection_sets = _sets(h)
            h._reflection_data = {}
        if not h._reflection_sets:
            return ()
        channels = []
        for i in range(3):
            key = (h.name(params + 0xE0 + i * 4), h.name(params + 0xF8 + i * 4))
            field = h._reflection_sets.get(key)
            if not field:
                channels.append(None)
                continue
            if field not in h._reflection_data:
                values = tuple(word & 0xffffff for reg, word in commands(h.data, field)
                               if 0x1C8 <= reg <= 0x1CF)
                h._reflection_data[field] = (key[1], values) if len(values) == 256 else None
            channels.append(h._reflection_data[field])
        return tuple(channels) if channels[0] else ()
    except (ValueError, IndexError, error):
        # A missing optional lighting resource must not prevent geometry import.
        return ()
