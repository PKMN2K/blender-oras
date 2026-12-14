# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a Blender rig to parent-local transforms at the Gen 6 animation rate."""

from contextlib import contextmanager
from math import floor, isfinite

import bpy
from mathutils import Matrix

from .bch import Bone, Clip


AXIS = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
FPS = 30


def _world(matrix, scale):
    result = AXIS @ matrix
    result.translation *= scale
    return result


def _decompose(matrix, name):
    t, q, s = matrix.decompose()
    if not all(isfinite(x) for x in (*t, *q, *s)):
        raise ValueError(f"Non-finite transform on '{name}'")
    reconstructed = Matrix.LocRotScale(t, q, s)
    if any(abs(a - b) > 0.0002 * max(1, abs(a)) for va, vb in zip(matrix, reconstructed)
           for a, b in zip(va, vb)):
        raise ValueError(f"Shear on '{name}' cannot be exported. Apply non-uniform object scale first")
    return t, q.normalized(), s


def skeleton(rig, scale):
    if not rig:
        return [Bone('Root')]
    result, world, ids = [], [], {}
    if not rig.data.bones or len(rig.data.bones) > 4096:
        raise ValueError("Choose a rig with 1 to 4096 bones")
    for bone in rig.data.bones:
        if not bone.name.isascii():
            raise ValueError(f"Rename bone '{bone.name}' using ASCII to preserve the in-game binding")
        parent = ids[bone.parent.name] if bone.parent else -1
        mat = _world(rig.matrix_world @ bone.matrix_local, scale)
        local = world[parent].inverted() @ mat if parent >= 0 else mat
        translation, rotation, size = _decompose(local, bone.name)
        inverse = mat.inverted()
        result.append(Bone(bone.name, parent, tuple(size), tuple(rotation.to_euler('XYZ')),
                           tuple(translation), tuple(v for row in list(inverse)[:3] for v in row)))
        ids[bone.name] = len(world)
        world.append(mat)
    return result


def _slots(action):
    # In 4.4+ each Action can contain several IDs' curves.
    if getattr(action, 'is_action_layered', False) and action.slots:
        for i, slot in enumerate(action.slots):
            paths = {fc.data_path for layer in action.layers for strip in layer.strips
                     for bag in getattr(strip, 'channelbags', ()) if bag.slot_handle == slot.handle
                     for fc in bag.fcurves}
            yield i, paths
    else:
        yield None, {fc.data_path for fc in action.fcurves}


def actions(context, rig, mode, match):
    current = rig.animation_data
    active = current.action if current else None
    if mode == 'SCENE':
        return [(None, None)]
    if mode == 'ACTIVE':
        if not active:
            return []
        slot = getattr(current, 'action_slot', None)
        return [(active, list(active.slots).index(slot) if slot else None)]
    if mode != 'ALL':
        return []
    from .material_action import path, properties
    channels = {path(key) for key in properties(rig)}
    if 'Expression' in rig:
        channels.add(path('Expression'))
    prefixes = {bone.path_from_id() for bone in rig.pose.bones}
    result = []
    for action in sorted(bpy.data.actions, key=lambda a: a.name.casefold()):
        if match.casefold() not in action.name.casefold():
            continue
        candidates = []
        for index, paths in _slots(action):
            names = {p.rsplit('"]', 1)[0] + '"]' for p in paths if p.startswith('pose.bones["')}
            if (names and names <= prefixes) or (not names and channels.intersection(paths)):
                candidates.append(index)
        if len(candidates) > 1:
            raise ValueError(f"Multiple rig slots in '{action.name}'. Choose Active Action with the intended slot")
        if candidates:
            result.append((action, candidates[0]))
    if not result:
        raise ValueError("No Actions matched this rig and name filter")
    return result


@contextmanager
def _sample_rig(context, rig, action, slot_index):
    # Keep the original Action, slot, NLA stack and unkeyed properties intact.
    if action is None:
        if rig.data.pose_position == 'REST':
            raise ValueError("Enable Pose Position before sampling the scene timeline")
        yield rig
        return
    proxy = rig.copy()
    clip_copy = None
    rest_copy = None
    try:
        if rig.data.pose_position == 'REST':
            rest_copy = rig.data.copy()
            rest_copy.pose_position = 'POSE'
            proxy.data = rest_copy
        context.scene.collection.objects.link(proxy)
        proxy.hide_viewport = False
        proxy.hide_set(False)
        for bone in proxy.pose.bones:
            for constraint in bone.constraints:
                if getattr(constraint, 'target', None) == rig:
                    constraint.target = proxy
                if getattr(constraint, 'pole_target', None) == rig:
                    constraint.pole_target = proxy
        ad = proxy.animation_data_create()
        ad.use_nla = False
        ad.action = None
        ad.action_blend_type = 'REPLACE'
        ad.action_influence = 1.0
        if rig.animation_data is None or action != rig.animation_data.action:
            for bone in proxy.pose.bones:
                bone.matrix_basis = Matrix.Identity(4)
        # Binding an unassigned legacy slot in Blender 4.5 can change its ID type.
        clip_copy = action.copy()
        ad.action = clip_copy
        if slot_index is not None:
            ad.action_slot = clip_copy.slots[slot_index]
        yield proxy
    finally:
        bpy.data.objects.remove(proxy, do_unlink=True)
        if clip_copy is not None:
            bpy.data.actions.remove(clip_copy)
        if rest_copy is not None:
            bpy.data.armatures.remove(rest_copy)


def _compress(channel):
    first = channel[0]
    if all(all(abs(v - ref) <= 0.000001 for v, ref in zip(value, first)) for value in channel[1:]):
        return [first]
    return channel


def _bake(context, target, bones, scale, start, end, name, loop):
    scene = context.scene
    fps = scene.render.fps / scene.render.fps_base
    intervals = max(1, round((end - start) * FPS / fps))
    if intervals >= 16384 or (intervals + 1) * len(bones) > 1800000:
        raise ValueError(f"'{name}' is too large. Shorten the frame range or split it into Actions")
    tracks = {b.name: ([], [], []) for b in bones}
    depsgraph = context.evaluated_depsgraph_get()
    for i in range(intervals + 1):
        at = start + (end - start) * i / intervals
        scene.frame_set(floor(at), subframe=at - floor(at))
        evaluated = target.evaluated_get(depsgraph)
        root = evaluated.matrix_world
        world = []
        for bone in bones:
            mat = _world(root @ evaluated.pose.bones[bone.name].matrix, scale)
            if bone.parent >= 0:
                try:
                    local = world[bone.parent].inverted() @ mat
                except ValueError as exc:
                    raise ValueError(f"Zero parent scale above '{bone.name}' at frame {at:g}") from exc
            else:
                local = mat
            world.append(mat)
            t, q, s = _decompose(local, bone.name)
            sizes, rotations, translations = tracks[bone.name]
            quat = (q.x, q.y, q.z, q.w)
            if rotations and sum(x * y for x, y in zip(quat, rotations[-1])) < 0:
                quat = tuple(-v for v in quat)
            sizes.append(tuple(s))
            rotations.append(quat)
            translations.append(tuple(t))
    return Clip(name, intervals + 1, loop,
                {k: tuple(_compress(channel) for channel in v) for k, v in tracks.items()})


def bake(context, rig, asset, options, make_name):
    if not rig:
        raise ValueError("Select an armature or one of its skinned meshes")
    choices = actions(context, rig, options.animation_source, options.action_filter)
    scene = context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    if not choices:
        raise ValueError("Select a rig with an active Action, or choose All Matching Actions or Scene Timeline")
    try:
        for action, slot in choices:
            if action:
                start, end = action.frame_range
                name = action.name
            else:
                start, end = scene.frame_start, scene.frame_end
                name = scene.name
            if options.clip_name and len(choices) == 1:
                name = options.clip_name
            loop = bool(action and action.use_cyclic) if options.loop == 'AUTO' else options.loop == 'LOOP'
            label = make_name(name)
            only = options.output in {'MATERIAL', 'MAT_REPLACE'}
            samples = max(1, round((end - start) * FPS * scene.render.fps_base / scene.render.fps)) + 1
            if samples > 16384:
                raise ValueError("Shorten the Action or split it into multiple clips")
            if not only:
                with _sample_rig(context, rig, action, slot) as target:
                    clip = _bake(context, target, asset.bones, options.global_scale, start, end, label, loop)
                asset.clips.append(clip)
            if only or (options.include_materials and options.output in {'COMBINED', 'ANIMATIONS', 'MM'}):
                from .material_action import bake as bake_material
                face = bake_material(rig, asset, options, action, slot, start, end, samples, label, loop)
                if face:
                    asset.material_clips.append(face)
                elif options.output == 'MAT_REPLACE':
                    raise ValueError(f"'{name}' has no material keys. Select only matching Actions")
        if only and not asset.material_clips:
            raise ValueError("Choose Active or All Matching Actions with ORAS material or Expression keys")
    finally:
        scene.frame_set(frame, subframe=subframe)
