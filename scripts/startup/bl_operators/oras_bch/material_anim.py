# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""H3D v33 material dictionaries, curve streams and append-only slot replacement."""

from dataclasses import dataclass
from math import isfinite
from struct import unpack_from

import numpy as np

from . import read_motion


# H3DTargetType numbers. Units 0, 1 and 2 have distinct texture/UV targets.
COLORS = {1: "Constant 0", 2: "Constant 1", 3: "Constant 2", 4: "Constant 3",
          5: "Constant 4", 6: "Constant 5", 7: "Emission", 8: "Ambient", 9: "Diffuse",
          10: "Specular 0", 11: "Specular 1", 12: "Border 0", 14: "Border 1", 16: "Border 2", 18: "Blend"}
TEXTURES = {13, 15, 17}
LABEL = {**COLORS, **{13 + i * 2: f"Texture {i}" for i in range(3)},
         **{19 + i: f"UV{i // 3} {('scale', 'rotation', 'offset')[i % 3]}" for i in range(9)}}


def shape(target):
    if target in COLORS:
        return 5, 4
    if target in TEXTURES:
        return 6, 1
    if 19 <= target <= 27:
        return (0, 1) if target in (20, 23, 26) else (2, 2)
    raise ValueError(f"Unsupported H3D material target {target}")


@dataclass
class Track:
    material: str
    target: int
    axes: tuple
    step: tuple


@dataclass
class Clip:
    name: str
    slot: int
    samples: int
    loop: bool
    tracks: list
    textures: tuple = ()


def clips(h, slot=0):
    for i, pos in enumerate(h.entries(9), 1):
        if slot and i != slot:
            continue
        flags, kind, _, end = unpack_from('<BBHf', h.data, pos + 4)
        if kind != 1 or not 0 <= end < 65535:
            raise ValueError("Invalid H3D material animation")
        names = tuple(h.name(at) for at in h.array(pos + 24, 4, 4096))
        count = round(end) + 1
        elements = h.array(pos + 12, 4, 4096)
        if count * len(elements) > 1800000:
            raise ValueError("Material clip exceeds the sample budget")
        result, seen = [], set()
        for ref in elements:
            p = h.uint(ref)
            name = h.name(p)
            target, primitive, bits = unpack_from('<HHI', h.data, p + 4)
            expected, width = shape(target)
            if not name or primitive != expected or (name, target) in seen:
                raise ValueError(f"Invalid material track on '{name}'")
            seen.add((name, target))
            axes, step = [], []
            for j in range(width):
                field = p + 12 + 4 * j
                held = target in TEXTURES
                if bits & (256 << j):
                    values = None
                elif bits & (1 << j):
                    values = unpack_from('<f', h.data, field)
                else:
                    where = h.uint(field)
                    held |= h.data[where + 12] == 0
                    values = read_motion._curve(h.data, where, count)
                if values is not None and not np.isfinite(values).all():
                    raise ValueError(f"Non-finite material key on '{name}'")
                if target in TEXTURES and values is not None:
                    if min(values) < 0 or max(values) >= len(names):
                        raise ValueError(f"Texture index outside '{name}' animation table")
                axes.append(values)
                step.append(held)
            result.append(Track(name, target, tuple(axes), tuple(step)))
        if result:
            yield Clip(h.name(pos) or f'Material_{i:03}', i, count, bool(flags & 1), result, names)


def _write_axis(w, field, values, step, count, index):
    if len(values) not in (1, count) or not all(map(isfinite, values)):
        raise ValueError("Invalid material samples")
    if max(values) - min(values) < 1e-7:
        w.put(field, 'f', values[0])
        return False
    keys = [(i, float(v)) for i, v in enumerate(values) if not step or not i or v != values[i - 1]]
    if keys[-1][0] != count - 1:
        keys.append((count - 1, float(values[-1])))
    header = w.reserve(36)
    w.ptr(field, header)
    # StepLinear64 keeps both frame and value as float32. Eye cells are stepped.
    w.put(header, 'ffBBHBBH4f', 0, count - 1, 0, 0, index, 0 if step else 1, 6,
          len(keys), 1, 0, 1, 1 / (count - 1))
    start = w.reserve(8 * len(keys))
    w.ptr(header + 32, start)
    for j, pair in enumerate(keys):
        w.put(start + j * 8, 'ff', *pair)
    return True


def write(w, ref, clip, existing=False):
    if not 1 <= clip.samples <= 65535 or not clip.tracks:
        raise ValueError("A material clip needs at least one track")
    pos = w.reserve(32)
    if existing:
        w.put(ref, 'I', pos)  # The original table already has a relocation here.
    else:
        w.ptr(ref, pos)
    w.string(pos, clip.name)
    table = w.reserve(4 * len(clip.tracks))
    w.ptr(pos + 12, table)
    w.put(pos + 16, 'I', len(clip.tracks))
    if clip.textures:
        names = w.reserve(4 * len(clip.textures))
        w.ptr(pos + 24, names)
        w.put(pos + 28, 'I', len(clip.textures))
        for i, name in enumerate(clip.textures):
            w.string(names + i * 4, name)
    dynamic, seen = 0, set()
    for i, track in enumerate(clip.tracks):
        key = track.material, track.target
        primitive, width = shape(track.target)
        if key in seen or len(track.axes) != width:
            raise ValueError(f"Duplicate or invalid track on '{track.material}'")
        seen.add(key)
        elem = w.reserve(12 + 4 * width)
        w.ptr(table + 4 * i, elem)
        w.string(elem, track.material)
        flags = 0
        for j, values in enumerate(track.axes):
            if values is None:
                flags |= 256 << j
                continue
            if primitive == 6 and (min(values) < 0 or max(values) >= len(clip.textures)):
                raise ValueError("A texture selection key references a missing image")
            if _write_axis(w, elem + 12 + j * 4, values, track.step[j], clip.samples, dynamic):
                dynamic += 1
            else:
                flags |= 1 << j
        w.put(elem + 4, 'HHI', track.target, primitive, flags)
    w.put(pos + 4, 'BBHf', int(clip.loop) | (2 if not dynamic else 0), 1, dynamic, clip.samples - 1)


def replace(blob, replacements, first, fit):
    """Retain unrelated curves and all original PICA command, LUT and shader resources."""
    from . import bch, read_assets, slots
    src = slots.BCHSlots(blob, table=9)
    original = {c.slot: c for c in clips(read_assets.H3D(blob))}
    w = bch.Writer()
    w.content = bytearray(src.content)
    w.content.extend(bytes(-len(src.content) % 4))
    w.commands, w.raw, w.relocs = src.commands, src.raw, src.relocs.copy()
    for i, new in enumerate(replacements, first):
        old = original.get(i)
        if old is None:
            raise ValueError(f"No original material animation in slot {i}")
        ref = src.entries + (i - 1) * 4
        if ref // 4 not in w.relocs:
            raise ValueError("Missing BCH material relocation")
        count = old.samples if fit else new.samples
        names = list(old.textures)
        for name in new.textures:
            if name not in names:
                names.append(name)
        combined = {}
        for clip in (old, new):
            time = np.linspace(0, clip.samples - 1, count)
            for track in clip.tracks:
                axes = []
                for step, vals in zip(track.step, track.axes):
                    if vals is None:
                        axes.append(None)
                        continue
                    a = np.asarray(vals)
                    if len(a) > 1 and len(a) != count:
                        a = a[time.astype(int)] if step else np.interp(time, np.arange(len(a)), a)
                    if track.target in TEXTURES:
                        a = [names.index(clip.textures[int(v)]) for v in a]
                    axes.append(a)
                combined[track.material, track.target] = Track(track.material, track.target, tuple(axes), track.step)
        write(w, ref, Clip(old.name, i, count, old.loop, list(combined.values()), tuple(names)), True)
    return w.finish(src.strings, src.ext, src.header)
