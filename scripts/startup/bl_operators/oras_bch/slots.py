# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Slot replacement in a v33 BCH or a Game Freak Gen 6 motion pack."""

from math import isfinite
from struct import unpack_from, iter_unpack

from . import bch, game_motion, gf1


def _fit(samples, end, rotation):
    if len(samples) == 1 or len(samples) == end + 1:
        return samples
    result = []
    for i in range(end + 1):
        sample = game_motion._sample(samples, i * (len(samples) - 1) / end, rotation)
        result.append((sample.x, sample.y, sample.z, sample.w) if rotation else tuple(sample))
    return result


class BCHSlots:
    def __init__(self, src, table=8):
        if len(src) < 68 or src[:5] != b'BCH\0\x21' or src[64] & 2:
            raise ValueError("Choose an uninitialized ORAS BCH v33")
        self.header = src[:68]
        addresses = unpack_from('<6I', src, 8)
        sizes = unpack_from('<6I', src, 32)
        if addresses[0] != 68 or sizes[0] < 180 or sizes[5] % 4:
            raise ValueError("Invalid ORAS BCH header")
        blocks = []
        for start, size in zip(addresses, sizes):
            if size and (start < 68 or start + size > len(src)):
                raise ValueError("Truncated BCH section")
            blocks.append(src[start:start + size])
        self.content, self.strings, self.commands, self.raw, self.ext, relocs = blocks
        self.relocs = [r[0] for r in iter_unpack('<I', relocs)]
        self.entries, self.count = unpack_from('<II', self.content, table * 12)
        if not 1 <= self.count <= 65535 or self.entries + self.count * 4 > len(self.content):
            raise ValueError("No valid animation table of this kind in the BCH")

    def _name(self, at):
        end = self.strings.find(b'\0', at)
        if end <= at:
            raise ValueError("Invalid BCH animation name")
        return self.strings[at:end].decode('ascii')

    def read(self, slot):
        if not 1 <= slot <= self.count:
            raise ValueError(f"Choose a BCH animation slot from 1 to {self.count}")
        at = gf1._uint(self.content, self.entries + (slot - 1) * 4)
        if at + 24 > len(self.content) or (at + 12) // 4 not in self.relocs:
            raise ValueError(f"Missing animation in BCH slot {slot}")
        name, flags, kind, _, duration, targets, n = unpack_from('<IBBHfII', self.content, at)
        if (kind or not isfinite(duration) or not 0 <= duration <= 65535 or
                not 1 <= n <= 4096 or targets + n * 4 > len(self.content)):
            raise ValueError(f"Invalid skeletal clip in BCH slot {slot}")
        names = []
        for i in range(n):
            target = gf1._uint(self.content, targets + 4 * i)
            if target + 8 > len(self.content):
                raise ValueError("Truncated animation element")
            ptr, bone, primitive = unpack_from('<IHH', self.content, target)
            if bone != 0 or primitive not in (4, 7):
                raise ValueError("Only H3D bone transform and quaternion tracks are supported")
            names.append(self._name(ptr))
        if len(set(names)) != len(names):
            raise ValueError("Duplicate target bone in the original clip")
        return at, self._name(name), bool(flags & 1), duration, names

    def patch(self, clips, slot, fit, warnings):
        # Preserve the original dictionaries, all section-relative pointers and
        # clip metadata. Only the replacement track arrays need new addresses.
        writer = bch.Writer()
        writer.content = bytearray(self.content)
        writer.content.extend(bytes(-len(self.content) % 4))
        writer.commands, writer.raw = self.commands, self.raw
        writer.relocs = self.relocs.copy()
        for index, source in enumerate(clips, slot):
            at, name, loop, duration, targets = self.read(index)
            if fit and duration != int(duration):
                raise ValueError("Original BCH duration is fractional. Disable Match Original Duration")
            end = int(duration) if fit and duration else source.samples - 1
            if end * len(targets) > 1800000:
                raise ValueError("BCH motion exceeds the sampling budget")
            tracks = {}
            for bone in targets:
                if bone not in source.tracks:
                    raise ValueError(f"Original BCH bone '{bone}' is missing from the rig")
                tracks[bone] = tuple(_fit(samples, end, j == 1)
                                     for j, samples in enumerate(source.tracks[bone]))
            if any(k not in tracks and any(len(c) > 1 for c in v) for k, v in source.tracks.items()):
                warnings.add(f"'{name}' keeps the original set of animated bones only")
            writer.clip(None, bch.Clip(name, end + 1, loop, tracks), existing=at)
        return writer.finish(self.strings, self.ext, self.header)


def inspect(data, slot):
    if data[:4] == b'BCH\0':
        src = BCHSlots(data)
        _, name, _, frames, bones = src.read(slot)
        return f"{name} • {len(bones)} bones", f"Slot {slot} of {src.count} • {frames:g} frames"
    src = gf1.Template(data)
    frames = unpack_from('<H', src.original(slot), 2)[0]
    kind = src.kind.decode('ascii') if src.offsets else 'Raw'
    return f"{kind} • GF1 • {len(src.joints)} bones", f"Slot {slot} of {len(src.slots) - 1} • {frames} frames"
