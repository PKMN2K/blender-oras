# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Decode H3D and GF1 skeletal motion into local S/R/T channels at 30 Hz."""

from dataclasses import dataclass
from math import pi
from struct import unpack_from

import numpy as np


@dataclass
class Motion:
    name: str
    slot: int
    samples: int
    loop: bool
    tracks: dict
    joints: tuple = ()


def _channel(frames, values, count, mode=1, incoming=None, outgoing=None):
    """Sample step, linear or cubic Hermite interpolation with slopes in units per frame."""
    t, v = np.asarray(frames, dtype=np.float64), np.asarray(values, dtype=np.float64)
    if (not len(t) or not np.isfinite(t).all() or not np.isfinite(v).all() or
            np.any(t[1:] < t[:-1]) or mode not in (0, 1, 2)):
        raise ValueError("Invalid skeletal keys")
    if len(t) == 1:
        return v
    x = np.clip(np.arange(count), t[0], t[-1])
    if mode == 1:
        return np.interp(x, t, v)
    i = np.searchsorted(t, x, side='right') - 1
    if mode == 0:
        return v[i]
    j = (i + 1).clip(max=len(t) - 1)
    span = t[j] - t[i]
    u = (x - t[i]) / np.where(span == 0, 1, span)
    a, b = np.asarray(outgoing)[i] * span, np.asarray(incoming)[j] * span
    return v[i] + (v[j] - v[i]) * u * u * (3 - 2 * u) + u * (1 - u) * ((1 - u) * a - u * b)


def _signed12(v):
    return ((v & 4095) ^ 2048) - 2048


def _curve(data, pos, count):
    mode, fmt, n, vs, base, ts, _, addr = unpack_from('<BBH4fI', data, pos + 12)
    if not 0 < n <= 16384 or fmt > 7 or not addr:
        raise ValueError("Invalid BCH keyframe group")
    step = (16, 8, 6, 12, 6, 4, 8, 4)[fmt]
    if addr + step * n > len(data):
        raise ValueError("Truncated BCH key data")
    keys = []
    for k in range(addr, addr + n * step, step):
        tin = tout = 0.0
        if fmt == 0:
            t, v, tin, tout = unpack_from('<4f', data, k)
        elif fmt in (1, 7):
            word = unpack_from('<I', data, k)[0]
            t, v = word & 4095, word >> 12
            if fmt == 1:
                a, b = unpack_from('<hh', data, k + 4)
                tin, tout = a / 256, b / 256
        elif fmt == 2:
            t, v = unpack_from('<BH', data, k)
            d = int.from_bytes(data[k + 3:k + 6], 'little')
            tin, tout = _signed12(d) / 32, _signed12(d >> 12) / 32
        elif fmt == 3:
            t, v, tin = unpack_from('<3f', data, k)
            tout = tin
        elif fmt == 4:
            t, v, slope = unpack_from('<HHh', data, k)
            t /= 32
            tin = tout = slope / 256
        elif fmt == 5:
            word = unpack_from('<I', data, k)[0]
            t, v = word & 255, (word >> 8) & 4095
            tin = tout = _signed12(word >> 20) / 32
        else:
            t, v = unpack_from('<2f', data, k)
        keys.append((t * ts, v * vs + base, tin, tout))
    t, v, a, b = zip(*keys)
    return _channel(t, v, count, mode, a, b)


def _track(h, at, kind, samples):
    flags = h.uint(at)
    if kind == 7:
        groups = []
        for i, width in enumerate((3, 4, 3)):
            if flags & (32 >> i):
                groups.append((None,) * width)
                continue
            pos, n = h.uint(at + 4 + i * 4), 1
            if not flags & (4 >> i):
                pos, n = unpack_from('<II', h.data, pos + 12)
            if not pos or not 1 <= n <= 65536 or pos + width * n * 4 > len(h.data):
                raise ValueError("Invalid H3D quaternion sample array")
            values = np.frombuffer(h.data, '<f4', width * n, pos).reshape(n, width)
            groups.append(tuple(values.T))
        return tuple(groups)
    if kind != 4:
        raise ValueError(f"Unsupported H3D skeletal track type {kind}")
    axes = []
    for i in range(9):
        offset = at + 4 + i * 4
        if flags & (1 << (16 + i)):
            axes.append(None)
        elif flags & (1 << (6 + i + (i >= 6))):
            axes.append(unpack_from('<f', h.data, offset))
        else:
            axes.append(_curve(h.data, h.uint(offset), samples))
    return axes[:3], axes[3:6], axes[6:]


def bch_clips(h, slot):
    for i, pos in enumerate(h.entries(8), 1):
        if slot and slot != i:
            continue
        flags, kind, _, duration = unpack_from('<BBHf', h.data, pos + 4)
        if kind or not 0 <= duration < 65536:
            raise ValueError("Invalid BCH skeletal clip")
        samples = round(duration) + 1
        ptrs = h.array(pos + 12, 4, 4096)
        if len(ptrs) * samples > 1800000:
            raise ValueError("Oversized BCH skeletal clip")
        tracks = {}
        for ptr in ptrs:
            p = h.uint(ptr)
            name = h.name(p)
            target, primitive = unpack_from('<HH', h.data, p + 4)
            if not name or target or name in tracks:
                raise ValueError("Invalid BCH skeletal target")
            tracks[name] = _track(h, p + 8, primitive, samples)
        if tracks:
            yield Motion(h.name(pos) or f'BCH_{i:03}', i, samples, bool(flags & 1), tracks)


def _decode(data, joints):
    n, end = unpack_from('<HH', data)
    if not 2 <= n <= 9 * len(joints) + 2 or (end + 1) * len(joints) > 1800000:
        raise ValueError("Invalid GF1 clip length or track count")
    at = 4 + 3 * ((n + 7) // 8)
    if at > len(data):
        raise ValueError("Truncated GF1 channel table")
    bits = int.from_bytes(data[4:at], 'little')
    codes = [(bits >> (3 * i)) & 7 for i in range(2, n)]
    if (bits & 7) >= 6 or ((bits >> 3) & 7) >= 6:
        raise ValueError("Unsupported GF1 prefix")
    width = 2 if end > 255 else 1
    if width == 2:
        at += at % 2
    tables = []
    for code in codes:
        if code >= 6:
            fmt = 'H' if width == 2 else 'B'
            m = unpack_from('<' + fmt, data, at)[0]
            if m > end:
                raise ValueError("Invalid GF1 key count")
            times = unpack_from(f'<{m}{fmt}', data, at + width)
            at += (m + 1) * width
            tables.append((0, *times, end))
    at = (at + 3) & ~3
    keys = iter(tables)
    constants = (0, None, pi / 2, pi, -pi / 2)
    axes = []
    for code in codes:
        if code == 1:
            if len(axes) % 3:
                raise ValueError("Invalid GF1 vector skip")
            axes.extend([None] * 3)
        elif code <= 4:
            axes.append((constants[code],))
        elif code == 5:
            axes.append(unpack_from('<f', data, at))
            at += 4
        else:
            frames = next(keys)
            stride = 2 if code == 7 else 1
            values = np.frombuffer(data, '<f4', len(frames) * stride, at)
            at += values.nbytes
            slopes = values[1::2]
            axes.append(_channel(frames, values[::stride], end + 1, stride, slopes, slopes))
    if len(axes) > 9 * len(joints):
        raise ValueError("GF1 channel references a missing bone")
    axes.extend([None] * (9 * len(joints) - len(axes)))
    tracks = {}
    for j, joint in enumerate(joints):
        k = j * 9
        tracks[joint.name] = (axes[k + 6:k + 9], axes[k + 3:k + 6], axes[k:k + 3])
    return end + 1, tracks


def gf1_clips(pack, stem, slot):
    for i, address in enumerate(pack.slots[1:], 1):
        if not address or (slot and i != slot):
            continue
        samples, tracks = _decode(pack.original(i), pack.joints)
        yield Motion(f'{stem}_{i:03}', i, samples, False, tracks, tuple(pack.joints))
