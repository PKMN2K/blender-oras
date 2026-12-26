# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read decompressed ORAS BCH v33 and BinLinker assets by content, including multi-file imports."""

from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from struct import unpack_from, pack_into, iter_unpack, error

from . import bch, gf1, read_pica


LIMIT = 128 * 1024 * 1024
CONTAINERS = (b'PC', b'PT', b'MM', b'BS', b'PB', b'PK', b'CM', b'AD', b'GR', b'BG')


@dataclass
class Material:
    name: str
    textures: tuple
    shader: str
    wrap: tuple
    uv: tuple
    cutout: bool
    colors: dict = field(default_factory=dict)
    tev: dict = field(default_factory=dict)
    reflection: tuple = ()
    retail_uv: bool = False
    rim: tuple = ()


@dataclass
class Mesh:
    name: str
    material: int
    attributes: dict
    parts: list
    stream: int = 0


@dataclass
class Model:
    name: str
    bones: list
    materials: list
    meshes: list
    digest: str = ''
    address: int = 0


@dataclass
class Assets:
    models: list = field(default_factory=list)
    images: dict = field(default_factory=dict)
    clips: list = field(default_factory=list)
    material_clips: list = field(default_factory=list)
    warnings: set = field(default_factory=set)
    pixels: int = 0
    samples: int = 0

    def add_clip(self, clip, material=False):
        self.samples += clip.samples * len(clip.tracks)
        if self.samples > 4000000:
            raise ValueError("Too much animation in one import. Choose a single motion slot")
        (self.material_clips if material else self.clips).append(clip)


def decompress(data):
    """Decode Nintendo LZ10/11. A raw motion count of 16 or 17 can share the first byte."""
    if len(data) < 4 or data[0] not in (16, 17):
        return data
    n = int.from_bytes(data[1:4], 'little')
    at = 4
    if n == 0:
        if len(data) < 8:
            raise ValueError("Truncated LZ header")
        n, at = gf1._uint(data, 4), 8
        if n == 8 + 4 * data[0]:
            return data
    if not 4 <= n <= LIMIT:
        raise ValueError("Invalid compressed asset size")
    out = bytearray()
    try:
        while len(out) < n:
            flags = data[at]
            at += 1
            for i in range(7, -1, -1):
                if len(out) >= n:
                    break
                if not (flags >> i) & 1:
                    out.append(data[at])
                    at += 1
                    continue
                tag = data[at] >> 4
                width = 2 if data[0] == 16 or tag > 1 else 3 + tag
                if at + width > len(data):
                    raise ValueError("Truncated LZ reference")
                ref = int.from_bytes(data[at:at + width], 'big')
                at += width
                back = (ref & 4095) + 1
                if back > len(out):
                    raise ValueError("Invalid LZ reference")
                length = (tag + 3 if data[0] == 16 else tag + 1 if width == 2 else
                          17 + (ref >> 12) if width == 3 else 273 + ((ref >> 12) & 65535))
                length = min(length, n - len(out))
                start = len(out) - back
                run = out[start:start + length]
                out.extend((run * ((length + len(run) - 1) // len(run)))[:length])
    except IndexError as exc:
        raise ValueError("Truncated LZ stream") from exc
    return bytes(out)


def parts(data):
    for block, _ in sections(data):
        yield block


def sections(data):
    from . import companions
    if data[:2] not in CONTAINERS:
        yield data, 1
        return
    offsets = companions.table(data)
    for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
        if start == end:
            continue
        if (i >= 1 and data[:2] in (b'BS', b'PB', b'PK')) or (i >= 2 and data[:2] == b'MM'):
            continue
        blob = data[start:end]
        motion = (i == 0 and data[:2] in (b'BS', b'PB', b'PK')) or (i == 1 and data[:2] == b'MM')
        if motion or blob[:4] == b'BCH\0' or blob[:1] in (b'\x10', b'\x11'):
            yield decompress(blob), 1
    for _, begin, block in companions.banks(data):
        yield block, begin


class H3D:
    def __init__(self, data):
        if len(data) < 68 or data[:5] != b'BCH\0\x21' or data[64] & 2:
            raise ValueError("Expected an uninitialized ORAS BCH v33 file")
        starts = unpack_from('<6I', data, 8)
        sizes = unpack_from('<6I', data, 32)
        if sizes[0] < 180 or sizes[5] % 4:
            raise ValueError("Invalid BCH header")
        if any(n and (at < 68 or at + n > len(data)) for at, n in zip(starts, sizes)):
            raise ValueError("Truncated BCH section")
        c, s, p, r, x, reloc = starts
        self.root = c
        self.digest = sha256(data).hexdigest()
        self.string_range = s, s + sizes[1]
        self.data = bytearray(data)
        sections = (c, s, p, p, r, r, r, r, r, x, x, x, x, x, 0, 0)
        lengths = (sizes[0], sizes[1], sizes[2], sizes[2], sizes[3], sizes[3], sizes[3], sizes[3])
        for (word,) in iter_unpack('<I', memoryview(data)[reloc:reloc + sizes[5]]):
            source, dest, offset = word >> 29, (word >> 25) & 15, word & 0x1FFFFFF
            if dest != 1:
                offset *= 4
            if offset + 4 > lengths[source]:
                raise ValueError("Invalid BCH relocation address")
            field = sections[source] + offset
            absolute = self.uint(field) + sections[dest]
            if dest in (7, 12):
                absolute |= 0x80000000
            pack_into('<I', self.data, field, absolute & 0xFFFFFFFF)

    def uint(self, pos):
        return gf1._uint(self.data, pos)

    def name(self, pos):
        addr = self.uint(pos)
        if not addr:
            return ''
        low, high = self.string_range
        end = self.data.find(b'\0', addr, min(high, addr + 1024))
        if not low <= addr <= end:
            raise ValueError("Invalid BCH name pointer")
        return self.data[addr:end].decode('ascii')

    def array(self, pos, stride, limit=65535):
        at, n = unpack_from('<II', self.data, pos)
        if not n:
            return ()
        if n > limit or at < self.root or at + n * stride > len(self.data):
            raise ValueError("Invalid BCH table")
        return range(at, at + n * stride, stride)

    def entries(self, index):
        for at in self.array(self.root + 12 * index, 4):
            yield self.uint(at)

    def material(self, at):
        params = self.uint(at)
        textures = tuple(self.name(at + off) for off in (28, 32, 36))
        maps = self.uint(at + 24)
        wrap = tuple(self.data[maps + off] for off in (1, 2, 17, 18, 33, 34)) if maps else (2, 2) * 3
        uv = tuple(v for i in range(3) for v in unpack_from('<B2x5f', self.data, params + 13 + 24 * i))
        if not all(map(isfinite, uv)) or max(wrap) > 3:
            raise ValueError("Invalid texture mapping")
        frag, uniforms = {}, {}
        if self.uint(params + 0xC8):
            frag, uniforms, _ = read_pica.registers(self.data, params + 0xC8)
        rim = tuple(uniforms.get(22, ())[:2])
        if rim and not (0 < rim[0] <= 128 and 0 <= rim[1] <= 16):
            rim = ()
        order = (7, 8, 9, 10, 11, 1, 2, 3, 4, 5, 6, 18)
        colors = {key: [v / 255 for v in unpack_from('<4B', self.data, params + 0x58 + 4 * i)]
                  for i, key in enumerate(order)}
        tev = {}
        if 0xC0 in frag:
            tev = dict(stages=[[frag.get(base + j, 0) for j in range(5)]
                               for base in (0xC0, 0xC8, 0xD0, 0xD8, 0xF0, 0xF8)],
                       constants=self.uint(params + 0xC0), update=frag.get(0xE0, 0),
                       buffer=frag.get(0xFD, 0), alpha=frag.get(0x104, 0))
        from . import light_table
        return Material(self.name(at + 40), textures, self.name(params + 0x104), wrap, uv,
                        bool(frag.get(0x104, 0) & 1), colors, tev, light_table.read(self, params),
                        bool(self.uint(params + 4) & 0xFFFFFF or self.uint(params + 0xB0)), rim)

    def model(self, pos):
        name = self.name(pos + 0x84) or 'Model'
        bones = []
        for i, at in enumerate(self.array(pos + 0x70, 100, 4096)):
            values = unpack_from('<h2x9f', self.data, at + 4)
            if not -1 <= values[0] < i or not all(map(isfinite, values)):
                raise ValueError(f"Invalid joint {i} in {name}")
            bones.append(bch.Bone(self.name(at + 92), values[0], values[1:4], values[4:7], values[7:10]))
        if len(set(b.name for b in bones)) != len(bones):
            raise ValueError("Duplicate bone names in BCH")
        materials = [self.material(at) for at in self.array(pos + 0x34, 44, 4096)]
        tree, count = self.uint(pos + 0x8C), self.uint(pos + 0x88)
        meshes = []
        for index, at in enumerate(self.array(pos + 0x40, 56, 4096)):
            mat, _, node = unpack_from('<3H', self.data, at)
            if mat >= len(materials):
                raise ValueError(f"Invalid material in {name}")
            label = self.name(tree + 20 + node * 12) if node < count and tree else ''
            parts = []
            high = -1
            for sub in self.array(at + 16, 52, 4096):
                skin, n = unpack_from('<HH', self.data, sub)
                if n > 20:
                    raise ValueError("Invalid bone palette")
                palette = unpack_from(f'<{n}H', self.data, sub + 4)
                if any(j >= len(bones) for j in palette):
                    raise ValueError("Invalid skeleton index")
                indices = read_pica.triangles(self.data, sub + 44)
                if len(indices):
                    parts.append((indices, palette, skin & 3))
                    high = max(high, int(indices.max()))
            if parts:
                attributes = read_pica.vertices(self.data, at + 8, high + 1)
                meshes.append(Mesh(label or f'{name}_{index}', mat, attributes, parts, at + 8))
        return Model(name, bones, materials, meshes, self.digest, pos)


def read_files(paths, *, models=True, textures=True, animations=True, shadows=False, slot=0, materials=True):
    from . import read_motion, material_anim
    assets = Assets()
    total = 0
    for path in paths:
        try:
            if path.stat().st_size > LIMIT:
                raise ValueError("Use extracted model, texture or motion files under 128 MiB")
            data = decompress(path.read_bytes())
            accepted = False
            has_motion = False
            previous_clips = len(assets.clips) + len(assets.material_clips)
            for block, first in sections(data):
                total += len(block)
                if total > 2 * LIMIT:
                    raise ValueError("Import a smaller group of assets")
                if block[:4] != b'BCH\0':
                    pack = gf1.Template(block)
                    accepted = True
                    has_motion |= animations
                    if animations:
                        for clip in read_motion.gf1_clips(pack, path.stem, slot):
                            assets.add_clip(clip)
                    continue
                h = H3D(block)
                accepted = True
                if models:
                    for p in h.entries(0):
                        if not shadows and h.name(p + 0x84).lower().endswith('_shadow'):
                            continue
                        assets.models.append(h.model(p))
                if textures:
                    for at in h.entries(3):
                        name = h.name(at + 28)
                        if name in assets.images:
                            assets.warnings.add(f"Multiple versions of '{name}'. Using the first")
                            continue
                        image = read_pica.read_texture(h.data, at, name)
                        assets.pixels += image[0].size // 4
                        if assets.pixels > 32000000:
                            raise ValueError("Too many texture pixels in one import")
                        assets.images[name] = image
                if animations:
                    has_motion |= bool(h.uint(h.root + 8 * 12 + 4))
                    for clip in read_motion.bch_clips(h, slot):
                        assets.add_clip(clip)
                    if h.uint(h.root + 10 * 12 + 4):
                        assets.warnings.add("Visibility animation present. Visibility tracks were skipped")
                if materials:
                    has_motion |= bool(h.uint(h.root + 9 * 12 + 4))
                    local = slot - first + 1 if slot else 0
                    if not slot or local > 0:
                        for clip in material_anim.clips(h, local):
                            clip.slot += first - 1
                            assets.add_clip(clip, material=True)
            if not accepted:
                raise ValueError("No ORAS BCH or GF1 section in the chosen file")
            if slot and has_motion and len(assets.clips) + len(assets.material_clips) == previous_clips:
                raise ValueError(f"Motion slot {slot} is empty or outside this pack")
        except (error, IndexError, OverflowError, ValueError) as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    if not (assets.models or assets.images or assets.clips or assets.material_clips):
        raise ValueError("No supported assets selected. Check the file types and motion slot")
    return assets
