# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ultra Sun visual assets. Keep game-specific indexing separate from GFL2 parsing."""

from dataclasses import dataclass, field, replace
from struct import pack, unpack_from

import numpy as np

from . import companions, read_assets, read_pica, ultra_model as gf, ultra_motion as motion


MODEL = b'\x17\x21\x12\x15'
PACK = b'\x00\x00\x01\x00'
TEXTURE = b'\x13\x12\x04\x15'
ANIMATION = b'\x00\x00\x06\x00'
ARCHIVES = {'POKEMON': 94, 'BACKGROUND': 81, 'MAP': 82, 'OBJECT': 86, 'CUTSCENE': 87,
            'EFFECT': 98, 'ROOM': 166, 'PICTURE': 244, 'ICON': 257, 'PORTRAIT': 273}
CHARACTERS = {'HUMAN': ('p1_', 'p2_', 'tr'), 'CAMEO': ('pm',), 'PROP': ('ob', 'pb', 'it')}


@dataclass
class Asset:
    model: read_assets.Model
    textures: dict
    clips: list = field(default_factory=list)
    layers: dict = field(default_factory=dict)
    origins: list = field(default_factory=list)
    is_plane: bool = False


def blocks(data):
    offsets = companions.table(data)
    return [data[a:b] for a, b in zip(offsets, offsets[1:])]


def roster(read, archive, prefixes):
    """The CM groups are followed by non-model tables. Only read their name records."""
    for index in range(read(archive, None)):
        header = read(archive, index, 1024)
        if header[:2] != b'CM':
            continue
        start = gf._uint(header, 4)
        if header[start:start + 4] != PACK or not gf._uint(header, start + 4):
            continue
        name, _ = gf.string(header, start + gf._uint(header, start + 24))
        if name.startswith(prefixes):
            yield index, name


def selection(value, available):
    """Single IDs, inclusive ranges, name fragments and an explicit whole category."""
    value = value.strip().lower()
    if not available:
        raise ValueError("No matching models in this archive")
    if not value:
        return [next(iter(available))]
    if value == 'all':
        return list(available)
    chosen = {}
    for item in value.split(','):
        item = item.strip()
        left, dash, right = item.partition('-')
        if left.isdecimal() and (not dash or right.isdecimal()):
            a, b = int(left), int(right or left)
            hits = [i for i in available if a <= i <= b]
        else:
            hits = [i for i, name in available.items() if item and item in name.lower()]
        if not hits:
            raise ValueError(f"No entry for '{item}' in this category")
        chosen.update(dict.fromkeys(hits))
    return list(chosen)


def form_index(table, species, form):
    # The final record following National Dex 807 is the egg.
    if not 1 <= species <= 808:
        raise ValueError("Choose National Dex 1–807 or 808 for the egg")
    first, count = unpack_from('<HB', table, (species - 1) * 4)
    if not 0 <= form < count:
        raise ValueError(f"Entry {species} has {count} form slots, starting at 0")
    return first + form


def motion_bank(entries):
    """Normalize PC lists to the same sparse v6 directory used in CM files."""
    if not 1 <= len(entries) <= 1024:
        raise ValueError("Invalid animation group size")
    offsets, data = [], bytearray()
    for block in entries:
        offsets.append(len(entries) * 4 + len(data) if block.startswith(ANIMATION) else 0)
        if offsets[-1]:
            data.extend(block)
    return pack(f'<{len(entries) + 1}I', len(entries), *offsets) + data


def actions(asset, bank, op, label):
    if op.motion == 'NONE' or not asset.model.bones:
        return
    present = list(motion.slots(bank)) if bank and gf._uint(bank, 0) else []
    slot = op.slot if op.motion == 'SLOT' else 0
    if not present:
        if slot:
            raise ValueError(f"No skeletal motion in slot {slot}")
        return
    idle = next((n for n, _, loop, *_ in present if loop), present[0][0])
    if op.motion == 'IDLE':
        slot = idle
    targets = {b.name for b in asset.model.bones}
    for clip in motion.clips(bank, label, slot, op.root_motion, allow_empty=True):
        # Some banks also drive detached props and authoring constraints.
        tracks = {name: transform for name, transform in clip.tracks.items() if name in targets}
        if tracks:
            asset.clips.append(replace(clip, tracks=tracks))
    if not asset.clips and op.motion == 'SLOT':
        raise ValueError(f"Slot {slot} has no tracks for this rig")
    asset.clips.sort(key=lambda a: a.slot != idle)


def separate_clips(data, op, bones, label):
    """Loose v6 motion or a group containing only animations and blank slots."""
    if data.startswith(ANIMATION):
        entries = [data]
    elif data.startswith(b'PC'):
        entries = blocks(data)
        if not any(b.startswith(ANIMATION) for b in entries) or any(
                b.startswith((TEXTURE, MODEL)) for b in entries):
            return None
    else:
        return None
    if op.motion == 'NONE':
        raise ValueError("This entry contains only motions. Enable motion import first")
    if not bones:
        raise ValueError("Select the matching armature before importing a motion bank")
    bank = motion_bank(entries)
    slot = op.slot if op.motion == 'SLOT' else 0
    clips = []
    for clip in motion.clips(bank, label, slot, op.root_motion, allow_empty=True):
        # Standalone banks have no explicit rig ID. Only accept complete matches
        # for deform tracks and ignore the game's auxiliary constraint channels.
        required = {n for n in clip.tracks if 'Constraint' not in n}
        if required and required.issubset(bones):
            clips.append(replace(clip, tracks={n: v for n, v in clip.tracks.items() if n in bones}))
            if op.motion == 'IDLE' and clip.loop:
                return [clips[-1]]
    if not clips:
        raise ValueError("No compatible skeletal tracks in this bank or selected slot")
    return clips[:1] if op.motion == 'IDLE' else clips


def texture_name(data):
    return data[40:104].split(b'\0')[0].decode('cp932').removesuffix('.tga')


def material(name, image, wrap, uv, loaded):
    cutout = False
    if image in loaded:
        alpha = loaded[image][0][:, :, 3]
        cutout = bool(alpha.min() < 128 and alpha.max() > 0)
    return read_assets.Material(name, (image, '', ''), '0@BattleChar', wrap * 3, uv * 3, cutout)


def decode(data, offset, name, sources, cache, *, effects=False):
    bones, sections = gf.model(data, offset, effects=effects)
    model = read_assets.Model(name or (bones[0].name if bones else 'GFL2'), bones, [], [])
    indices, loaded = {}, {}
    for tag, section in sections:
        if tag != b'material':
            continue
        mat, image, wrap, uv = gf.sampler(section)
        if image in sources:
            if image not in cache:
                cache[image] = gf.texture(*sources[image])
            loaded[image] = cache[image]
        indices[mat] = len(model.materials)
        model.materials.append(material(mat, image, wrap, uv, loaded))
    for tag, section in sections:
        if tag == b'mesh':
            model.meshes.extend(gf.batches(section, indices, len(bones)))
    return Asset(model, loaded)


def _extra(asset, sources, op):
    if getattr(op, 'extra_textures', False):
        for key, src in sources.items():
            if key not in asset.textures:
                asset.textures[key] = gf.texture(*src)


def character(data, op):
    parts = gf.members(data)
    name, pos, textures = gf.package(parts[0])
    sources = {key: (parts[0], off) for key, off in textures.items()}
    asset = decode(parts[0], pos, name, sources, {})
    if getattr(op, 'extra_textures', False):
        sources.update({texture_name(t): (t, 0) for t in parts[1:] if t.startswith(TEXTURE)})
        _extra(asset, sources, op)
    if len(parts) > 1 and name.startswith(('tr', 'pm', 'ob', 'it', 'pb')):
        actions(asset, parts[1], op, name)
    return asset


def pokemon(read, species, form, op):
    first = form_index(read(94, 0), species, form) * 9 + 1

    def pc(index):
        data = read_assets.decompress(read(94, first + index))
        if data[:2] != b'PC':
            raise ValueError("Expected Ultra Sun Pokémon model archive")
        return blocks(data)

    model = pc(0)[0]  # The second model is a separate projected shadow.
    if not model:
        raise ValueError(f"Entry {species} form {form} is an empty model slot")
    textures = pc(2 if op.shiny else 1)
    sources = {texture_name(t): (t, 0) for t in textures if t.startswith(TEXTURE)}
    asset = decode(model, 0, '', sources, {})
    _extra(asset, sources, op)
    if op.motion != 'NONE':
        bank = int(op.bank)
        actions(asset, motion_bank(pc(bank)), op, f'{asset.model.name} B{bank - 3}')
    return asset


def plane(name, decoded):
    h, w = decoded[0].shape[:2]
    x = w / 2
    attrs = {0: np.array([(-x, 0, 0), (x, 0, 0), (x, h, 0), (-x, h, 0)], np.float32),
             4: np.array([(0, 1), (1, 1), (1, 0), (0, 0)], np.float32)}
    faces = np.array([(0, 1, 2), (0, 2, 3)], np.uint16)
    mesh = read_assets.Mesh(name, 0, attrs, [(faces, (), 1)])
    loaded = {name: decoded}
    mat = material(name, name, (0, 0), (0, 1, 1, 0, 0, 0), loaded)
    return Asset(read_assets.Model(name, [], [mat], [mesh]), loaded, is_plane=True)


def flim(data):
    """Decode a little-endian CTR FLIM image, including the padded tile area."""
    if len(data) < 40 or data[-40:-34] != b'FLIM\xff\xfe' or data[-20:-16] != b'imag':
        raise ValueError("Invalid FLIM image header")
    w, h, _, code, flags, size = unpack_from('<HHHBBI', data, len(data) - 12)
    if not 0 < w <= 1024 or not 0 < h <= 1024 or code > 13 or size + 40 != len(data):
        raise ValueError("Invalid FLIM image size or format")
    fmt = (7, 8, 9, 5, 6, 3, 1, 2, 4, 0, 12, 13, 10, 11)[code]
    width, height = (max(8, 1 << (dim - 1).bit_length()) for dim in (w, h))
    tilted = flags in (4, 8)
    if tilted:
        width, height = height, width
    length = width * height * gf.BITS[fmt] // 8
    if size < length:
        raise ValueError("Truncated FLIM texture")
    pixels = read_pica.decode(data[:length], fmt, width, height)
    if flags == 8:
        pixels = np.rot90(pixels, -1)
    elif flags == 4:
        pixels = np.rot90(pixels, 1)
    return pixels[:h, :w].copy(), fmt


def layout_images(data):
    """Read named FLIM textures in an ALYT file's embedded SARC, ignoring layout scripts."""
    start = data.find(b'SARC', gf._uint(data, 32)) if data.startswith(b'ALYT') else 0
    if start < 0 or data[start:start + 8] != b'SARC\x14\x00\xff\xfe':
        raise ValueError("Missing little-endian SARC")
    size, base = unpack_from('<II', data, start + 8)
    archive = gf._slice(data, start, size)
    if archive[20:26] != b'SFAT\x0c\x00':
        raise ValueError("Missing SARC file table")
    count = unpack_from('<H', archive, 26)[0]
    names = 32 + 16 * count
    if not names + 8 <= base <= size or archive[names:names + 4] != b'SFNT':
        raise ValueError("Invalid SARC file directory")
    for i in range(count):
        _, flags, begin, end = unpack_from('<4I', archive, 32 + i * 16)
        if end < begin or base + end > size:
            raise ValueError("Invalid SARC member range")
        if end - begin < 40 or archive[base + end - 40:base + end - 36] != b'FLIM':
            continue
        pos = names + 8 + 4 * (flags & 0xffffff)
        name = archive[pos:base].split(b'\0', 1)[0].decode('utf-8')
        yield name.rsplit('/', 1)[-1].removesuffix('.bflim') or f'Image {i}', archive[base + begin:base + end]



def tile_ids(data):
    if data[:2] != b'TR':
        raise ValueError("Missing map terrain table")
    table = blocks(data)[0]
    width, height = unpack_from('<2I', table)
    if width * height > 4096 or len(table) < 20 + width * height * 12:
        raise ValueError("Invalid terrain dimensions")
    ids = (unpack_from('<H', table, 20 + n * 12)[0] for n in range(width * height))
    return [i for i in ids if i != 0xffff]


def map_assets(read, map_id, terrain=True):
    entry = 1 + map_id * 11
    background = read_assets.decompress(read(82, entry))
    chunks = ()
    if terrain:
        ids = tile_ids(read_assets.decompress(read(82, entry + 1)))
        chunks = (read_assets.decompress(read(86, i)) for i in dict.fromkeys(ids))
    yield from resources(background, f'Map {map_id}', extra=chunks)


def resources(data, label, texture_pack=None, extra=()):
    """Follow known container directories. Share map textures between geometry layers."""
    models, sources, cache = [], {}, {}

    def visit(d, depth):
        if not d or depth > 5:
            return
        if d.startswith(PACK) and len(d) >= 24 and 0 < gf._uint(d, 4) <= 1024:
            records, textures = gf.directory(d)
            models.extend((d, off, name) for name, off in records)
            sources.update({key: (d, off) for key, off in textures.items()})
        elif d.startswith(MODEL):
            models.append((d, 0, ''))
        elif d.startswith(TEXTURE) and d[8:15] == b'texture':
            sources[texture_name(d)] = (d, 0)
        elif d[:2] == b'CM':
            visit(gf.members(d)[0], depth + 1)
        elif d[:2] in (b'BG', b'AC', b'CP', b'PC'):
            for part in blocks(d):
                visit(part, depth + 1)

    if data[:4] in (b'ALYT', b'SARC'):
        for name, image in layout_images(data):
            yield plane(name, flim(image))
        return
    if data[-40:-36] == b'FLIM':
        yield plane(label, flim(data))
        return
    if texture_pack:
        visit(texture_pack, 0)
    visit(data, 0)
    for child in extra:
        visit(child, 0)
    if texture_pack and not models:
        return
    if not models:
        for key, src in sources.items():
            yield plane(key, gf.texture(*src))
    for number, (d, off, name) in enumerate(models):
        asset = decode(d, off, name, sources, cache, effects=True)
        if asset.model.name == 'GFL2':
            asset.model.name = f'{label} • {number:03d}'
        if asset.model.meshes or asset.model.bones:
            yield asset
