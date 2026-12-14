# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Serialize H3D v33 scenes as relocatable BCH. No ROM or original BCH required."""

from dataclasses import dataclass, field
from struct import pack, pack_into

from . import pica


IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
CONTENTS, STRINGS, COMMANDS = 0, 1, 2
TEXELS, VERTICES, INDEX16, INDEX8, BASE = 5, 6, 7, 8, 14


@dataclass
class Texture:
    name: str
    width: int
    height: int
    fmt: int
    data: bytes
    levels: int = 1


@dataclass
class Material:
    name: str
    texture: str
    wrap: int = 2
    nearest: bool = False
    cutout: bool = False
    shader: str = ''
    extra: tuple = ()
    uv: tuple = ()
    wraps: tuple = ()
    colors: tuple = ()
    tev: dict = field(default_factory=dict)


@dataclass
class Bone:
    name: str
    parent: int = -1
    scale: tuple = (1, 1, 1)
    rotation: tuple = (0, 0, 0)
    translation: tuple = (0, 0, 0)
    inverse: tuple = IDENTITY


@dataclass
class Mesh:
    node: str
    material: int
    palette: list
    vertices: bytes
    indices: list
    minimum: tuple
    maximum: tuple


@dataclass
class Clip:
    name: str
    samples: int
    loop: bool
    tracks: dict


@dataclass
class Scene:
    name: str
    shader: str = "0@PokePack"
    bones: list = field(default_factory=list)
    materials: list = field(default_factory=list)
    meshes: list = field(default_factory=list)
    textures: list = field(default_factory=list)
    clips: list = field(default_factory=list)
    material_clips: list = field(default_factory=list)


def _pad(data, alignment):
    data.extend(bytes(-len(data) % alignment))


def _tree(names):
    """Build the H3D Patricia dictionary, with values in insertion order."""
    if len(names) > 65535:
        raise ValueError("Too many entries in a BCH dictionary")
    nodes = [[0xFFFFFFFF if names else 0, 0, 0]]
    keys = [0]

    def branch(key, bit):
        return 1 + ((key >> bit) & 1)

    def find(key, stop=-1):
        parent = 0
        index = nodes[0][1]
        while nodes[parent][0] > nodes[index][0] > stop:
            parent = index
            index = nodes[parent][branch(key, nodes[parent][0])]
        return parent, index

    for name in names:
        key = int.from_bytes(name.encode('ascii'), 'little')
        _, old = find(key)
        bit = (keys[old] ^ key).bit_length() - 1
        if bit < 0:
            raise ValueError(f"Empty or duplicate BCH name '{name}'")
        parent, old = find(key, bit)
        index = len(nodes)
        node = [bit, old, old]
        node[branch(key, bit)] = index
        nodes[parent][branch(key, nodes[parent][0])] = index
        keys.append(key)
        nodes.append(node)
    return nodes


def _fnv1a(data):
    value = 0x811C9DC5
    for byte in data:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


class Writer:
    """Pointers are section-relative until the loader applies the relocation table."""

    def __init__(self):
        self.content = bytearray(15 * 12)
        self.strings = {""}
        self.fixups = {}
        self.commands = bytearray()
        self.raw = bytearray()
        self.relocs = []
        self.addresses = 0

    def reserve(self, size):
        pos = len(self.content)
        self.content.extend(bytes(size))
        return pos

    def put(self, pos, fmt, *args):
        pack_into('<' + fmt, self.content, pos, *args)

    def ptr(self, pos, value, kind=CONTENTS):
        self.put(pos, 'I', value)
        self.relocs.append((kind << 25) | (pos if kind == STRINGS else pos // 4))

    def string(self, pos, name):
        self.strings.add(name)
        self.fixups[pos] = name

    def tree(self, names):
        pos = self.reserve((len(names) + 1) * 12)
        for i, node in enumerate(_tree(names)):
            self.put(pos + 12 * i, 'IHH', *node)
            if i:
                self.string(pos + 12 * i + 8, names[i - 1])
        return pos

    def dictionary(self, pos, names, stride):
        entries = self.reserve(len(names) * stride)
        if names:
            self.ptr(pos, entries)
        self.put(pos + 4, 'I', len(names))
        self.ptr(pos + 8, self.tree(names))
        return entries

    def stream(self, field_pos, data, relocations=()):
        base = len(self.commands)
        self.ptr(field_pos, base, COMMANDS)
        self.put(field_pos + 4, 'I', len(data) // 4)
        for word, target in relocations:
            if target != BASE:
                self.addresses += 1
            self.relocs.append((COMMANDS << 29) | (target << 25) | (base // 4 + word))
        self.commands.extend(data)
        return base

    def buffer(self, data, alignment):
        _pad(self.raw, alignment)
        start = len(self.raw)
        self.raw.extend(data)
        return start

    def texture(self, ref, tex):
        pos = self.reserve(0x20)
        self.ptr(ref, pos)
        base = self.buffer(tex.data, 128)
        _pad(self.raw, 128)
        for unit in range(3):
            code = pica.texture(unit, tex.width, tex.height, tex.fmt, base, tex.levels)
            self.stream(pos + unit * 8, code, [(4, TEXELS)])
        self.put(pos + 0x18, 'BB', tex.fmt, tex.levels)
        self.string(pos + 0x1C, tex.name)

    def material(self, pos, ref, mat, scene):
        params = self.reserve(0x110)
        self.ptr(ref, params)
        self.ptr(pos, params)
        names = (mat.texture, *mat.extra)
        enabled = sum(1 << i for i, name in enumerate(names) if name)
        self.stream(pos + 0x10, pica.sampler(mat.wrap, mat.nearest, enabled, mat.wraps))
        # BCH 0x21 moved all three samplers out of the inline material.
        mapper = self.reserve(48)
        self.ptr(pos + 0x18, mapper)
        for i, texture in enumerate(names):
            if texture:
                u, v = mat.wraps[2 * i:2 * i + 2] if mat.wraps else (mat.wrap, mat.wrap)
                self.put(mapper + i * 16, '5B7xI', 0, u, v, int(not mat.nearest),
                         0 if mat.nearest else 3, 0xFFFFFFFF)
                self.string(pos + 0x1C + 4 * i, texture)
        self.string(pos + 0x28, mat.name)
        self.strings.add(mat.name + '-silhouette')
        code, access = pica.fragment(mat.cutout, mat.uv, mat.tev)
        self.put(params + 7, 'B', access)
        self.put(params + 12, 'Iff', 0xFF000001, 1, 1)
        if mat.uv:
            for i in range(3):
                mode, *values = mat.uv[6 * i:6 * i + 6]
                if any(values):
                    self.put(params + 12 + 24 * i, '4B5f', 1, int(mode), 0, 255, *values)
        self.put(params + 0x58, '12If', *(mat.colors or [0xFFFFFFFF] * 12), 1)
        if mat.tev:
            self.put(params + 0xC0, 'I', mat.tev['constants'])
        self.put(params + 0xA8, '6I', 0x02222222, 0xF01D0, 0, 0xF01D1, 0, 0xF01D2)
        commands = self.stream(params + 0xC8, code)
        self.ptr(params + 0xD0, commands, COMMANDS)
        shader = mat.shader or scene.shader
        self.string(params + 0x104, shader)
        self.string(params + 0x108, mat.name + '@' + scene.name)
        # Match the parameter cache key including IsParamCommandSourceAccessible.
        key = (b'\x40\x00\x00' + self.content[params + 12:params + 0x8C] +
               self.content[params + 0xA4:params + 0xC8] + code + shader.encode('ascii'))
        self.put(params, 'I', _fnv1a(key))

    def bone(self, pos, bone):
        flags = 0
        if bone.scale[0] == bone.scale[1] == bone.scale[2]:
            flags |= 1 << 23
        if bone.scale == (1, 1, 1):
            flags |= 1 << 25
        if not any(bone.rotation):
            flags |= 1 << 26
        if not any(bone.translation):
            flags |= 1 << 27
        self.put(pos, 'Ih2x21f', flags, bone.parent, *bone.scale, *bone.rotation,
                 *bone.translation, *bone.inverse)
        self.string(pos + 0x5C, bone.name)

    def bounds(self, pos, mesh, center):
        meta = self.reserve(12)
        self.ptr(pos, meta)
        values = self.dictionary(meta, ['$BBoxMinMax', 'OBBox'], 12)
        for i, (name, kind, data) in enumerate((
                ('$BBoxMinMax', 1, mesh.minimum + mesh.maximum),
                ('OBBox', 4, center + (1, 0, 0, 0, 1, 0, 0, 0, 1) +
                 tuple((b - a) / 2 for a, b in zip(mesh.minimum, mesh.maximum))))):
            at = values + i * 12
            self.string(at, name)
            self.put(at + 4, 'HH', kind, 6 if kind == 1 else 1)
            start = self.reserve(len(data) * 4)
            self.ptr(at + 8, start)
            self.put(start, '%df' % len(data), *data)

    def mesh(self, pos, model, mesh, node, uniforms):
        self.put(pos, 'HHH', mesh.material, 8, node)
        vb = self.buffer(mesh.vertices, 16)
        self.stream(pos + 8, pica.enable(vb), [(8, BASE), (12, VERTICES)])
        sub = self.reserve(52)
        self.ptr(pos + 0x10, sub)
        self.put(pos + 0x14, 'I', 1)
        self.stream(pos + 0x18, pica.disable())
        center = tuple((a + b) / 2 for a, b in zip(mesh.minimum, mesh.maximum))
        self.put(pos + 0x20, '3f', *center)
        self.ptr(pos + 0x2C, model)
        self.bounds(pos + 0x34, mesh, center)
        self.put(sub, 'HH%dH' % len(mesh.palette), 1, len(mesh.palette), *mesh.palette)
        wide = max(mesh.indices) > 255
        indices = pack('<%dH' % len(mesh.indices), *mesh.indices) if wide else bytes(mesh.indices)
        ib = self.buffer(indices, 4)
        code = pica.draw(ib, len(mesh.indices), uniforms)
        self.stream(sub + 44, code, [(4, INDEX16 if wide else INDEX8)])

    def geometry(self, pos, meshes, nodes, uniforms):
        if len(meshes) > 65535:
            raise ValueError("Too many mesh batches for a BCH")
        first = self.reserve(56 * len(meshes))
        end = first + 56 * len(meshes)
        self.ptr(pos + 0x40, first)
        self.put(pos + 0x44, 'I', len(meshes))
        # Four layer ranges, all opaque or alpha-tested draws on layer 0.
        for i in range(8):
            self.ptr(pos + 0x48 + 4 * i, first if i == 0 else end)
        for i, mesh in enumerate(meshes):
            self.mesh(first + 56 * i, pos, mesh, nodes[mesh.node], uniforms[mesh.material])

    def model(self, ref, params, scene):
        pos = self.reserve(0x98)
        self.ptr(ref, pos)
        self.put(pos, 'I12f', 3, *IDENTITY)
        mats = self.dictionary(pos + 0x34, [m.name for m in scene.materials], 0x2C)
        for i, mat in enumerate(scene.materials):
            self.material(mats + i * 0x2C, params + i * 4, mat, scene)
        bones = self.dictionary(pos + 0x70, [b.name for b in scene.bones], 100)
        for i, bone in enumerate(scene.bones):
            self.bone(bones + 100 * i, bone)
        nodes = list(dict.fromkeys(m.node for m in scene.meshes))
        visibility = self.reserve(4 * ((len(nodes) + 31) // 32))
        for i in range(len(nodes)):
            self.content[visibility + i // 8] |= 1 << (i % 8)
        self.ptr(pos + 0x7C, visibility)
        self.put(pos + 0x80, 'I', len(nodes))
        self.string(pos + 0x84, scene.name)
        self.put(pos + 0x88, 'I', len(nodes))
        self.ptr(pos + 0x8C, self.tree(nodes))
        # Four influences, color, UV0, smooth skinning. ORAS normals use bit 15.
        flags = 0x0382 | (0x0008 if scene.shader.endswith('@DefaultShader') else 0x8000)
        self.geometry(pos, scene.meshes, {n: i for i, n in enumerate(nodes)}, [flags] * len(scene.materials))

    def clip(self, ref, clip, existing=None):
        # H3D QuatTransform stores local S/R/T, with constant channels pointing
        # straight to a vector and sampled ones pointing to a range descriptor.
        if existing is None:
            pos = self.reserve(24)
            self.ptr(ref, pos)
            self.string(pos, clip.name)
        else:
            pos = existing
        elements = self.reserve(4 * len(clip.tracks))
        if existing is None:
            self.ptr(pos + 12, elements)
        else:
            self.put(pos + 12, 'I', elements)  # Keep the original relocation.
        self.put(pos + 16, 'I', len(clip.tracks))
        dynamic = 0
        for i, (name, channels) in enumerate(clip.tracks.items()):
            elem = self.reserve(24)
            self.ptr(elements + i * 4, elem)
            self.string(elem, name)
            self.put(elem + 4, 'HH', 0, 7)  # Bone, QuatTransform.
            flags = 0
            for slot, samples in enumerate(channels):
                n = len(samples)
                width = 4 if slot == 1 else 3
                if n not in (1, clip.samples):
                    raise ValueError(f"Bad sample count for '{name}' in '{clip.name}'")
                pointer = elem + 12 + 4 * slot
                if n == 1:
                    flags |= 4 >> slot
                else:
                    dynamic += 1
                    header = self.reserve(20)
                    self.ptr(pointer, header)
                    self.put(header, 'ffIII', 0, n, 0, 0, n)
                    pointer = header + 12
                start = self.reserve(width * 4 * n)
                self.ptr(pointer, start)
                for frame, sample in enumerate(samples):
                    self.put(start + frame * width * 4, '%df' % width, *sample)
            self.put(elem + 8, 'I', flags)
        self.put(pos + 4, 'BBHf', int(clip.loop) | (2 if dynamic == 0 else 0), 0, dynamic, clip.samples - 1)

    def finish(self, original_strings=b'', raw_ext=b'', header=None):
        strings = bytearray(original_strings)
        offsets = {}
        for name in sorted(self.strings):
            offsets[name] = len(strings)
            strings.extend(name.encode('ascii') + b'\x00')
        for at, name in self.fixups.items():
            self.ptr(at, offsets[name], STRINGS)
        if (len(self.content) >= 1 << 25 or len(self.commands) >= 1 << 27 or
                self.addresses > 65535 or len(self.raw) >= 1 << 30):
            raise ValueError("Scene exceeds the BCH address range. Export smaller selections")
        data = bytearray(68)
        positions, sizes = [], []
        reloc = pack('<%dI' % len(self.relocs), *sorted(self.relocs, key=lambda r: -(r >> 29)))
        for block, align in ((self.content, 4), (strings, 4), (self.commands, 16),
                             (self.raw, 128), (raw_ext, 128), (reloc, 128)):
            _pad(data, align)
            positions.append(len(data))
            sizes.append(len(block))
            data.extend(block)
        if header is None:
            pack_into('<4sBBH14IBxH', data, 0, b'BCH\x00', 0x21, 0x21, 42607,
                      *positions, *sizes, self.addresses * 4, 0, 1, self.addresses)
        else:
            data[:68] = header
            pack_into('<12I', data, 8, *positions, *sizes)
        return data


def encode(scene, mode='COMBINED'):
    from . import material_anim
    if mode not in {'COMBINED', 'MODEL', 'TEXTURES', 'ANIMATIONS', 'MATERIAL'}:
        raise ValueError("Unknown BCH export mode")
    model = mode in {'COMBINED', 'MODEL'}
    if model and not (scene.meshes and scene.materials and scene.bones):
        raise ValueError("The scene has no exportable geometry")
    textures = scene.textures if mode in {'COMBINED', 'TEXTURES'} else []
    clips = scene.clips if mode in {'COMBINED', 'ANIMATIONS'} else []
    materials = scene.material_clips if mode in {'COMBINED', 'ANIMATIONS', 'MATERIAL'} else []
    if mode in {'ANIMATIONS', 'MATERIAL'} and not (clips or materials):
        raise ValueError("No animation to export. Assign an Action or select the scene timeline")
    if mode in {'COMBINED', 'TEXTURES'} and not textures:
        raise ValueError("No textures found")
    w = Writer()
    # Top-level dictionaries contain pointers. Inside the model, arrays are inline.
    names = {0: [scene.name] if model else [],
             1: [m.name + '@' + scene.name for m in scene.materials] if model else [],
             3: [t.name for t in textures], 8: [c.name for c in clips], 9: [c.name for c in materials]}
    sections = [w.dictionary(i * 12, names.get(i, []), 4) for i in range(15)]
    for i, tex in enumerate(textures):
        w.texture(sections[3] + 4 * i, tex)
    if model:
        w.model(sections[0], sections[1], scene)
    for i, clip in enumerate(clips):
        w.clip(sections[8] + 4 * i, clip)
    for i, clip in enumerate(materials):
        material_anim.write(w, sections[9] + 4 * i, clip)
    return w.finish()
