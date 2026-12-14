# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gen 6 Game Freak motion packs, including lossless handling of adjacent slots.

The motion pack count includes the skeleton. Slot 1 is the first motion.
A second size field follows the offsets. Retain all opaque skeleton, bounds,
material, visibility and other companion data when editing an original pack.
"""

from dataclasses import dataclass
from math import isfinite, pi
from struct import pack, pack_into, unpack_from


@dataclass
class Joint:
    name: str
    parent: int
    flags: int
    t: tuple
    q: tuple  # XYZW


def _align(buf, size=4):
    buf.extend(bytes(-len(buf) % size))


def _uint(data, at):
    if at < 0 or at + 4 > len(data):
        raise ValueError("Truncated ORAS motion pack")
    return unpack_from('<I', data, at)[0]


def _read_skeleton(data, at):
    if at + 2 > len(data):
        raise ValueError("No motion skeleton")
    n = data[at]
    if not n or at + 2 + (n - 1) * 3 > len(data):
        raise ValueError("Truncated GF1 skeleton table")
    records = [(-1, 0)]
    at += 2
    for i in range(1, n):
        parent, flags = data[at:at + 2]
        if parent >= i:
            raise ValueError("Expected a parent-first GF1 skeleton")
        records.append((parent, flags))
        at += 3
    names = ['Origin']
    for i in range(1, n):
        end = data.find(b'\0', at)
        if end <= at:
            raise ValueError("Corrupt GF1 bone name")
        names.append(data[at:end].decode('ascii'))
        at = end + 1
    at = (at + 3) & ~3
    if at + n * 28 > len(data) or len(set(names)) != n:
        raise ValueError("Invalid GF1 name table or rest transforms")
    joints = []
    for i, (parent, flags) in enumerate(records):
        pose = unpack_from('<7f', data, at + 28 * i)
        if not all(map(isfinite, pose)) or sum(v * v for v in pose[3:]) < 0.00001:
            raise ValueError(f"Invalid GF1 rest transform for '{names[i]}'")
        joints.append(Joint(names[i], parent, flags, pose[:3], pose[3:]))
    return joints


def skeleton_bytes(joints, first):
    if not 1 <= len(joints) <= 255 or joints[0].name != "Origin" or first > 255:
        raise ValueError("GF1 requires an Origin and up to 254 descendants")
    sizes = [1] * len(joints)
    for i in reversed(range(1, len(joints))):
        sizes[joints[i].parent] += sizes[i]
    out = bytearray((len(joints), first))
    for i, bone in enumerate(joints[1:], 1):
        out.extend((bone.parent, bone.flags, sizes[i]))
    for bone in joints[1:]:
        out.extend(bone.name.encode('ascii') + b'\0')
    _align(out)
    for bone in joints:
        out.extend(pack('<7f', *bone.t, *bone.q))
    return out


def _channel(values, frames, indices, floats):
    # Store a complete sample at every integer frame. Linear (6) has no
    # tangent unit ambiguity. Keep genuinely constant channels compact.
    if max(values) - min(values) <= 0.000001:
        value = values[0]
        for code, special in ((0, 0), (2, pi / 2), (3, pi), (4, -pi / 2)):
            if abs(value - special) < 0.0000005:
                return code
        floats.extend(pack('<f', value))
        return 5
    kind = 'B' if frames <= 255 else 'H'
    indices.extend(pack('<%d%s' % (frames, kind), frames - 1, *range(1, frames)))
    floats.extend(pack('<%df' % len(values), *values))
    return 6


def encode_clip(frames, channels, prefix=0):
    """channels is an ordered iterable of nine local TRS scalar sequences per bone."""
    if not 1 <= frames <= 65535:
        raise ValueError("GF1 clips need 1 to 65535 frame intervals")
    codes = [prefix & 7, (prefix >> 3) & 7]
    if max(codes) > 5:
        raise ValueError("Unsupported keyed GF1 prefix")
    indices, floats = bytearray(), bytearray()
    for bone in channels:
        for group in range(3):
            axes = bone[group * 3:group * 3 + 3]
            if axes == (None, None, None):
                codes.append(1)
                continue
            for values in axes:
                if len(values) != frames + 1 or not all(map(isfinite, values)):
                    raise ValueError("Invalid GF1 sample sequence")
                codes.append(_channel(values, frames, indices, floats))
    out = bytearray(pack('<HH', len(codes), frames))
    for i in range(0, len(codes), 8):
        value = sum(code << (3 * j) for j, code in enumerate(codes[i:i + 8]))
        out.extend(value.to_bytes(3, 'little'))
    if frames > 255:
        _align(out, 2)
    out.extend(indices)
    _align(out)
    out.extend(floats)
    return bytes(out)


def new_pack(joints, first, clips):
    skeleton = skeleton_bytes(joints, first)
    count = 1 + len(clips)
    offset = 8 + count * 4
    addresses = [offset]
    offset += len(skeleton)
    for clip in clips:
        addresses.append(offset if clip else 0)
        offset += len(clip)
    return pack('<%dI' % (count + 2), count, *addresses, offset) + skeleton + b''.join(clips)


def container(magic, entries, alignment=128):
    out = bytearray(pack('<2sH', magic, len(entries)) + bytes(4 * (len(entries) + 1)))
    _align(out, alignment)
    for i, data in enumerate(entries):
        pack_into('<I', out, 4 + 4 * i, len(out))
        out.extend(data)
        _align(out, alignment)
    pack_into('<I', out, 4 + 4 * len(entries), len(out))
    return bytes(out)


class Template:
    """Read a raw pack or the GF1 section of a decompressed BinLinker file."""

    def __init__(self, data):
        self.data = data
        self.kind = data[:2]
        self.offsets = None
        self.section = 1 if self.kind == b'MM' else 0
        self.start, self.end = 0, len(data)
        if self.kind in (b'BS', b'PK', b'PB', b'MM'):
            count = _uint(data, 0) >> 16
            if count <= self.section or len(data) < 8 + count * 4:
                raise ValueError("No GF1 section in this file")
            self.offsets = unpack_from('<%dI' % (count + 1), data, 4)
            if (self.offsets[0] < 8 + count * 4 or self.offsets[-1] > len(data) or
                    list(self.offsets) != sorted(self.offsets)):
                raise ValueError("Invalid ORAS container offsets")
            if self.kind == b'MM' and data[self.offsets[0]:self.offsets[0] + 4] != b'BCH\0':
                raise ValueError("This MM is not an overworld character model")
            self.start, self.end = self.offsets[self.section:self.section + 2]
        elif data[:4] == b'BCH\0':
            raise ValueError("Use BCH animation output for a BCH. Choose a BS, PB, PK, MM or raw GF1 template here")
        block = data[self.start:self.end]
        count = _uint(block, 0)
        if not 2 <= count <= 65535 or len(block) < 8 + count * 4:
            raise ValueError("Expected an extracted, decompressed Gen 6 GF1 motion pack")
        self.slots = unpack_from('<%dI' % count, block, 4)
        self.size_at = 4 + 4 * count
        length = _uint(block, self.size_at)
        if not self.size_at + 4 <= self.slots[0] < length <= len(block):
            raise ValueError("Invalid GF1 pack size or skeleton offset")
        if any(addr and (addr < self.slots[0] or addr + 4 > length or addr % 4) for addr in self.slots):
            raise ValueError("Unaligned or invalid GF1 slot address")
        ends = sorted(set(addr for addr in self.slots if addr)) + [length]
        if len(ends) < 3 or self.slots[0] in self.slots[1:]:
            raise ValueError("No populated motion slots")
        self.block = block[:length]
        self.tail = block[length:]
        self.ends = dict(zip(ends, ends[1:]))
        self.joints = _read_skeleton(block[:ends[1]], self.slots[0])

    def original(self, slot):
        if slot < 1 or slot >= len(self.slots) or not self.slots[slot]:
            raise ValueError(f"Motion slot {slot} is empty or outside this pack. Slot 1 is the first animation")
        pos = self.slots[slot]
        return self.block[pos:self.ends[pos]]

    def replace(self, replacements):
        # Work in physical order, so repeated offsets remain shared unless
        # specifically replaced. Never renumber empty slots.
        for slot in replacements:
            self.original(slot)
        out = bytearray(self.block[:self.ends[self.slots[0]]])
        by_offset = {}
        for slot, offset in enumerate(self.slots[1:], 1):
            if offset:
                by_offset.setdefault(offset, []).append(slot)
        for offset in sorted(by_offset):
            old = self.block[offset:self.ends[offset]]
            seen = {}
            for slot in by_offset[offset]:
                clip = replacements.get(slot, old)
                if clip not in seen:
                    seen[clip] = len(out)
                    out.extend(clip)
                pack_into('<I', out, 4 + 4 * slot, seen[clip])
        pack_into('<I', out, self.size_at, len(out))
        if (self.offsets and self.start % 128 == self.end % 128 == 0 and
                len(self.tail) < 128 and not any(self.tail)):
            _align(out, 128)
        else:
            out.extend(self.tail)
        result = bytearray(self.data[:self.start]) + out + self.data[self.end:]
        if self.offsets:
            delta = len(result) - len(self.data)
            for i in range(self.section + 1, len(self.offsets)):
                pack_into('<I', result, 4 + 4 * i, self.offsets[i] + delta)
        return bytes(result)
