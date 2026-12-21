# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Skeletal tracks in sparse GFL2 v6 motion banks.

Format reference: https://github.com/gdkchan/SPICA/tree/master/SPICA/Formats/GFL2/Motion
"""

from struct import unpack_from

import numpy as np

from .read_motion import Motion, _channel
from .ultra_model import _uint, string


def _curve(data, pos, kind, last):
    if kind == 0:
        return None, pos
    if kind in (1, 2):
        return np.array([kind - 1.0]), pos
    if kind == 3:
        return np.array(unpack_from('<f', data, pos)), pos + 4
    if kind not in (4, 5):
        raise ValueError("Unknown GFL2 curve type")
    count = _uint(data, pos)
    if not 1 <= count <= last + 1:
        raise ValueError("Invalid GFL2 key count")
    frames = np.frombuffer(data, '<u2' if last > 255 else 'u1', count, pos + 4)
    pos = (pos + 4 + frames.nbytes + 3) & ~3
    if frames[-1] > last or np.any(frames[1:] <= frames[:-1]):
        raise ValueError("Unordered GFL2 keys")
    if kind == 4:
        vs, vb, ss, sb = unpack_from('<4f', data, pos)
        keys = np.frombuffer(data, '<u2', 2 * count, pos + 16).reshape(-1, 2)
        keys = keys * np.array([vs, ss]) / 65535 + np.array([vb, sb])
        pos += 16 + 4 * count
    else:
        keys = np.frombuffer(data, '<f4', 2 * count, pos).reshape(-1, 2).astype(float)
        pos += 8 * count
    values, slopes = keys.T
    return _channel(frames, values, last + 1, 2, slopes, slopes), pos


def _track(data, pos, last):
    flags, size = unpack_from('<II', data, pos)
    pos += 8
    stop = pos + size
    channels = []
    for axis in range(9):
        curve, pos = _curve(data, pos, (flags >> (axis * 3)) & 7, last)
        if curve is not None and not np.isfinite(curve).all():
            raise ValueError("Non-finite GFL2 channel")
        channels.append(curve)
    if pos != stop:
        raise ValueError("Incorrect GFL2 channel length")
    rotation = channels[3:6]
    if not flags & 0x80000000 and any(c is not None for c in rotation):
        # Exponential coordinates encode the axis times half of the angle.
        xyz = np.stack(np.broadcast_arrays(*(c if c is not None else [0.] for c in rotation)))
        half = np.linalg.norm(xyz, axis=0)
        rotation = (*tuple(xyz * np.sinc(half / np.pi)), np.cos(half))
    return (channels[:3], rotation, channels[6:]), pos


def slots(data):
    """Map occupied one-based slots to the header and optional skeletal payload."""
    count = _uint(data, 0)
    if not 1 <= count <= 1024 or 4 + count * 4 > len(data):
        raise ValueError("Invalid character motion table")
    for number, offset in enumerate(unpack_from(f'<{count}I', data, 4), 1):
        if not offset:
            continue
        base = 4 + offset
        magic, n = unpack_from('<II', data, base)
        if offset < count * 4 or magic != 0x60000 or not 1 <= n <= 32:
            raise ValueError(f"Unsupported character motion at slot {number}")
        sections = {}
        for index in range(n):
            tag, length, relative = unpack_from('<3I', data, base + 8 + 12 * index)
            start = base + relative
            if start + length > len(data) or relative < 8 + n * 12:
                raise ValueError("Invalid character motion section")
            sections[tag] = start, length
        if 0 not in sections or sections[0][1] < 6:
            raise ValueError("Missing character motion header")
        last, loop = unpack_from('<IH', data, sections[0][0])
        if 1 in sections:
            yield number, last, bool(loop & 1), *sections[1]


def _field_scale(tracks):
    """Keep the repeated field model scale at the offset node only."""
    def uniform(name):
        if name not in tracks:
            return None
        axes = tracks[name][0]
        if any(x is None or len(x) != 1 for x in axes):
            return None
        value = float(axes[0][0])
        return value if all(abs(float(x[0]) - value) < 1e-6 for x in axes) else None

    factor = uniform('Offset_Node')
    if factor is None or factor <= 0 or factor == 1 or uniform('Waist') != factor:
        return
    # In ride clips the same uniform size is repeated down the chain.
    # Blender already inherits this value from Offset_Node. Only remove
    # repeated constants, preserving animated or independently sized parts.
    for name, (_, rotation, position) in tracks.items():
        if name not in {'Offset_Node', 'Origin', 'Loc_Attach'} and uniform(name) == factor:
            tracks[name] = ([None, None, None], rotation, position)


def clips(data, label, slot, root_motion=False, *, allow_empty=False):
    samples = 0
    found = False
    for number, last, loop, start, length in slots(data):
        if slot and slot != number:
            continue
        stop = start + length
        n, name_bytes = unpack_from('<II', data, start)
        samples += (last + 1) * n
        if (stop > len(data) or not 1 <= n <= 256 or last > 4096 or
                samples > 1000000):
            raise ValueError("Invalid GFL2 skeleton track table")
        names = start + 8
        pos = names + name_bytes
        tracks = {}
        for _ in range(n):
            name, names = string(data, names)
            transform, pos = _track(data, pos, last)
            if name == '_':
                if not root_motion:
                    continue
                name = 'Origin'
            if name in tracks:
                raise ValueError("Duplicate GFL2 track")
            tracks[name] = transform
        if names > start + 8 + name_bytes or pos != stop:
            raise ValueError("Truncated GFL2 motion")
        if not tracks:
            continue
        _field_scale(tracks)
        found = True
        yield Motion(f'{label} {number:03d}', number, last + 1, bool(loop & 1), tracks)
    if not found and not allow_empty:
        raise ValueError(f"No GFL2 motion in slot {slot}")
