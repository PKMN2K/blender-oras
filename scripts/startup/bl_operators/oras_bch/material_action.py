# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Associate material channels with rig Actions. No frame handlers or scripted file callbacks."""

import json
from hashlib import sha1

import bpy
import numpy as np

from . import material_anim as ma


def path(key):
    return '["' + bpy.utils.escape_identifier(key) + '"]'


def properties(rig):
    return json.loads(rig.get('oras_channels', '{}')) if rig else {}


def register(rig, mat, target, names=()):
    name = mat.get('oras_name', mat.name)
    label = f'ORAS {name} {ma.LABEL[target]}'
    if len(label.encode()) > 62:
        label = 'ORAS ' + sha1(name.encode()).hexdigest()[:10] + ' ' + ma.LABEL[target]
    info = properties(rig)
    if label in info:
        mapped = info[label][2]
        mapped.extend(n for n in names if n not in mapped)
    else:
        mapped = list(names)
    info[label] = [name, target, mapped]
    rig['oras_channels'] = json.dumps(info)
    if label not in rig:
        if target in ma.TEXTURES:
            default = [0.0]
        elif target in ma.COLORS:
            default = [1.0] * 4
            if mat.get('oras_colors'):
                default = json.loads(mat['oras_colors']).get(str(target), default)
        else:
            i, part = divmod(target - 19, 3)
            uv = mat.get('oras_uv', (0, 1, 1, 0, 0, 0) * 3)[i * 6:i * 6 + 6]
            default = (uv[1:3], uv[3:4], uv[4:6])[part]
        rig[label] = [float(v) for v in default]
        if target in ma.COLORS:
            rig.id_properties_ui(label).update(subtype='COLOR', min=0.0, max=1.0)
    return label, mapped


def _key(action, key, axis, values, times, hold):
    curve = action.fcurves.new(path(key), index=axis, action_group="ORAS Materials")
    points = curve.keyframe_points
    values = np.asarray(values, dtype=np.float32)
    indices = np.arange(len(values))
    if hold:
        indices = np.flatnonzero(np.r_[True, values[1:] != values[:-1]])
    points.add(len(indices))
    points.foreach_set('co', np.column_stack((times[indices], values[indices])).ravel())
    for pt in points:
        pt.interpolation = 'CONSTANT' if hold else 'LINEAR'
    curve.update()


def bind(context, rig, mats, clips, actions, fps, warnings):
    from . import shader
    lookup = {m.get("oras_name", m.name): m for m in mats}
    plan = []
    for clip in clips:
        unknown = {t.material for t in clip.tracks} - lookup.keys()
        if unknown:
            raise ValueError(f"'{clip.name}' needs material '{sorted(unknown)[0]}'. Select the matching model")
        if len(clip.textures) > 1024:
            raise ValueError("Too many texture names in one material clip")
        by_name = next((a for a in actions if a.get("oras_original_name", a.name) == clip.name), None)
        by_slot = next((a for a in actions if a.get("oras_slot") == clip.slot and
                        a.get("oras_format") == "GF1"), None)
        plan.append((clip, by_name or by_slot))
    changed = set()
    for clip, act in plan:
        times = 1.0 + np.arange(clip.samples, dtype=np.float32) * (fps / 30)
        if act is None or 'oras_material' in act:
            ad = rig.animation_data
            current = ad.action if ad else None
            if (current and current.get('oras_slot') == clip.slot and not current.get('oras_material') and
                    abs(current.frame_range[1] - times[-1]) < 0.001):
                act = current.copy()
                act.name = clip.name + ' with pose'
            else:
                act = bpy.data.actions.new(clip.name)
                if hasattr(act, 'slots'):
                    act.slots.new('OBJECT', rig.name)
                act.use_frame_range = True
                act.frame_start, act.frame_end = 1, float(times[-1])
                act.use_cyclic = clip.loop
            act.use_fake_user = True
            act['oras_slot'] = clip.slot
            actions.append(act)
        if abs(act.frame_range[1] - times[-1]) > 0.01:
            warnings.add("Some material and skeletal durations differ. The combined Action uses the bone timing")
        act['oras_material'] = clip.name
        act['oras_material_loop'] = clip.loop
        for track in clip.tracks:
            mat = lookup[track.material]
            changed.add(mat)
            swap = track.target in ma.TEXTURES
            key, names = register(rig, mat, track.target, clip.textures if swap else ())
            for j, values in enumerate(track.axes):
                if values is None:
                    continue
                if swap:
                    values = [names.index(clip.textures[int(i)]) for i in values]
                _key(act, key, j, values, times, track.step[j])
    for mat in changed:
        shader.build(mat, rig, warnings)


def _matching_curves(action, slot):
    if slot is not None and getattr(action, 'is_action_layered', False):
        handle = action.slots[slot].handle
        return [fc for l in action.layers for s in l.strips for b in getattr(s, "channelbags", ())
                if b.slot_handle == handle for fc in b.fcurves]
    return action.fcurves


def _eye_material(rig, asset, options):
    explicit = options.face_material.strip()
    if explicit:
        if asset.materials and explicit not in {m.name for m in asset.materials}:
            raise ValueError(f"Face Material '{explicit}' does not match an exported material")
        return explicit
    if rig.get('oras_face_name'):
        return rig['oras_face_name']
    candidates = [m.name for m in asset.materials if 'eye' in m.name.casefold()]
    if not candidates:
        from .export import _label
        candidates = sorted({_label(mat.name) for o in bpy.context.scene.objects
                             if o.type == 'MESH' and o.find_armature() == rig
                             for mat in o.data.materials if mat and 'eye' in mat.name.casefold()})
    if len(candidates) != 1:
        raise ValueError("Set Face Material to the exact exported material name for the Expression keys")
    return candidates[0]


def bake(rig, asset, options, action, slot, start, end, samples, name, loop):
    if action is None:
        return None
    props = properties(rig)
    curves = {(fc.data_path, fc.array_index): fc for fc in _matching_curves(action, slot) if not fc.mute}
    tracks, texture_names = [], []
    times = np.linspace(start, end, samples)
    for key, (material, target, names) in props.items():
        if asset.materials and material not in {m.name for m in asset.materials}:
            continue
        axes, step = [], []
        for axis in range(ma.shape(target)[1]):
            fc = curves.get((path(key), axis))
            values = [fc.evaluate(float(t)) for t in times] if fc else None
            if values is not None and target in ma.TEXTURES:
                if min(values) < 0 or max(values) >= len(names):
                    raise ValueError(f"Bad texture index in {key}")
                for tex in names:
                    if tex not in texture_names:
                        texture_names.append(tex)
                values = [texture_names.index(names[int(v)]) for v in values]
            axes.append(values)
            step.append(target in ma.TEXTURES or bool(fc and all(k.interpolation == 'CONSTANT'
                                                                for k in fc.keyframe_points)))
        if any(a is not None for a in axes):
            tracks.append(ma.Track(material, target, tuple(axes), tuple(step)))
    expression = curves.get((path('Expression'), 0))
    if expression and options.eye_atlas:
        material = _eye_material(rig, asset, options)
        cols = int(rig.get('oras_face_columns', options.atlas_columns))
        rows = int(rig.get('oras_face_rows', options.atlas_rows))
        cells = [round(expression.evaluate(float(t))) for t in times]
        if cols < 1 or rows < 1 or min(cells) < 0 or max(cells) >= cols * rows:
            raise ValueError("Expression cell outside the configured face atlas")
        # Maya UV translation is subtracted before scaling. The sheet is
        # numbered from the top left and Blender UVs start at the bottom.
        offsets = ([-(i % cols) / cols for i in cells], [-(i // cols) / rows for i in cells])
        tracks.append(ma.Track(material, 21, offsets, (True, True)))
    if not tracks:
        return None
    clip_name = name if options.clip_name else action.get('oras_material', name)
    return ma.Clip(clip_name, len(asset.material_clips) + 1, samples,
                   bool(action.get('oras_material_loop', loop)) if options.loop == 'AUTO' else loop,
                   tracks, tuple(texture_names))
