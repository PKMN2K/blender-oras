# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Conversion shared by the built-in operator and the portable extension."""

from math import floor, isfinite
from struct import Struct

from .bch import Mesh


# Layout must match the PICA permutation and attribute formats in pica.enable.
VERTEX = Struct('<6f4B4f8B')
MAX_BONES = 20
MAX_VERTICES = 65535


def quantize(pairs):
    """Keep the four strongest influences and apportion exactly 100 units."""
    pairs = sorted(((i, w) for i, w in pairs if w > 0), key=lambda p: (-p[1], p[0]))[:4]
    if not pairs:
        return ((0, 100),)
    total = sum(w for _, w in pairs)
    scaled = [w * 100 / total for _, w in pairs]
    values = [floor(v) for v in scaled]
    order = sorted(range(len(values)), key=lambda i: values[i] - scaled[i])
    for i in order[:100 - sum(values)]:
        values[i] += 1
    return tuple((pair[0], weight) for pair, weight in zip(pairs, values) if weight)


class Batch:
    """A draw has a local palette. Remap bone IDs again at every draw boundary."""

    def __init__(self, node, material):
        self.node = node
        self.material = material
        self.palette = {}
        self.unique = {}
        self.data = bytearray()
        self.indices = []
        self.minimum = [float('inf')] * 3
        self.maximum = [-float('inf')] * 3

    def add(self, corners):
        bones = dict.fromkeys(bone for _, skin in corners for bone, _ in skin)
        if (len(self.palette.keys() | bones.keys()) > MAX_BONES or
                len(self.unique) + 3 > MAX_VERTICES):
            return False
        for bone in bones:
            self.palette.setdefault(bone, len(self.palette))
        for attributes, skin in corners:
            ids = [self.palette[bone] for bone, _ in skin]
            weights = [weight for _, weight in skin]
            padding = [0] * (4 - len(ids))
            vertex = VERTEX.pack(*attributes, *ids, *padding, *weights, *padding)
            index = self.unique.get(vertex)
            if index is None:
                if not all(map(isfinite, attributes)):
                    raise ValueError(f"Invalid vertex or UV in '{self.node}'")
                index = len(self.unique)
                self.unique[vertex] = index
                self.data.extend(vertex)
                for axis, v in enumerate(attributes[:3]):
                    self.minimum[axis] = min(v, self.minimum[axis])
                    self.maximum[axis] = max(v, self.maximum[axis])
            self.indices.append(index)
        return True

    def finish(self):
        return Mesh(self.node, self.material, list(self.palette), bytes(self.data),
                    self.indices, tuple(self.minimum), tuple(self.maximum))


def batches(node, material, triangles):
    batch = Batch(node, material)
    for triangle in triangles:
        if not batch.add(triangle):
            yield batch.finish()
            batch = Batch(node, material)
            if not batch.add(triangle):
                raise ValueError(f"Triangle exceeds 3DS palette in '{node}'")
    if batch.indices:
        yield batch.finish()
