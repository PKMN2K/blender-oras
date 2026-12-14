# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Create editable Blender Actions from decoded ORAS skeletal channels."""

from math import isfinite

import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector

from . import bch, import_model
from .motion import AXIS


def bones_from_pack(joints):
    result = []
    for joint in joints:
        x, y, z, w = joint.q
        rot = Quaternion((w, x, y, z)).normalized().to_euler('XYZ')
        result.append(bch.Bone(joint.name, joint.parent, rotation=tuple(rot), translation=joint.t))
    return result


def _validate(clip, rig):
    bones = rig.data.bones
    missing = set(clip.tracks) - set(bones.keys())
    # The GF1 encoder supplies an implicit Origin to rigs which have no Origin.
    if clip.joints and 'Origin' not in bones:
        missing.discard('Origin')
    if missing or not any(name in bones for name in clip.tracks):
        name = sorted(missing or clip.tracks)[0]
        raise ValueError(f"'{clip.name}' requires bone '{name}'. Select the matching rig")
    for j in clip.joints[1:]:
        b = bones[j.name]
        name = clip.joints[j.parent].name
        if not b.parent and name == 'Origin' and name not in bones:
            continue
        if not b.parent or b.parent.name != name:
            raise ValueError(f"'{clip.name}' expects '{name}' to be the parent of '{j.name}'")


def _values(channels, default, frame):
    result = tuple(default[i] if a is None else float(a[min(frame, len(a) - 1)]) for i, a in enumerate(channels))
    if not all(map(isfinite, result)):
        raise ValueError("An animation channel contains a non-finite value")
    return result


def _curves(action, pbone, times, samples, respect_mode=False):
    # Match a pre-existing rig without changing how its other Actions rotate.
    rotation, width = 'rotation_quaternion', 4
    if respect_mode and pbone.rotation_mode != 'QUATERNION':
        if pbone.rotation_mode == 'AXIS_ANGLE':
            rotation = 'rotation_axis_angle'
            for row in samples:
                axis, angle = Quaternion(row[3:7]).to_axis_angle()
                row[3:7] = (angle, *axis)
        else:
            rotation, width = 'rotation_euler', 3
            prev, mode = None, pbone.rotation_mode
            for row in samples:
                q = Quaternion(row[3:7])
                prev = q.to_euler(mode, prev) if prev else q.to_euler(mode)
                row[3:6] = prev
    # Bulk insertion avoids rebuilding all of the F-Curves at each key.
    path = pbone.path_from_id()
    for prop, start, n in (('location', 0, 3), (rotation, 3, width), ('scale', 7, 3)):
        for axis in range(n):
            y = samples[:, start + axis]
            if np.max(y) - np.min(y) < 1e-7:
                y = y[:1]
            curve = action.fcurves.new(f'{path}.{prop}', index=axis, action_group=pbone.name)
            points = curve.keyframe_points
            points.add(len(y))
            points.foreach_set('co', np.column_stack((times[:len(y)], y)).ravel())
            for key in points:
                key.interpolation = 'LINEAR'
            curve.update()


def action(clip, rig, scale, fps):
    _validate(clip, rig)
    action = bpy.data.actions.new(clip.name)
    action.use_fake_user = True
    action.use_cyclic = clip.loop
    action['oras_slot'] = clip.slot
    action['oras_original_name'] = clip.name
    action['oras_format'] = 'GF1' if clip.joints else 'BCH'
    if hasattr(action, 'slots'):
        action.slots.new('OBJECT', rig.name)
    times = 1.0 + np.arange(clip.samples, dtype=np.float32) * (fps / 30)
    action.use_frame_range = True
    action.frame_start, action.frame_end = 1, float(times[-1])
    # Emit transforms relative to Blender's actual edit-bone rest matrices.
    # This also corrects small roll differences introduced by edit mode.
    targets = {j.name for j in clip.joints if j.flags & 8}
    ancestors = set()
    for name in targets:
        ancestors.update(b.name for b in rig.data.bones[name].parent_recursive)
    world = {}
    for bone in rig.data.bones:
        track = clip.tracks.get(bone.name)
        if not track and bone.name not in ancestors:
            continue
        parent = bone.parent
        local = parent.matrix_local.inverted() @ bone.matrix_local if parent else AXIS @ bone.matrix_local
        inverse = local.inverted()
        translation, rotation, size = local.decompose()
        translation /= scale
        if bone.name in ancestors:
            world[bone.name] = []
        if track:
            sizes, rotations, positions = track
            default_rotation = ((rotation.x, rotation.y, rotation.z, rotation.w) if len(rotations) == 4
                                else rotation.to_euler('XYZ'))
            values = np.empty((clip.samples, 10), dtype=np.float32)
        previous = None
        for frame in range(clip.samples):
            relative = local
            if track:
                s = _values(sizes, size, frame)
                t = Vector(_values(positions, translation, frame)) * scale
                r = _values(rotations, default_rotation, frame)
                if len(r) == 4:
                    q = Quaternion((r[3], *r[:3]))
                    if q.magnitude < 1e-8:
                        raise ValueError(f"Invalid rotation on '{bone.name}'")
                    q.normalize()
                else:
                    q = Euler(r, 'XYZ').to_quaternion()
                if parent and bone.name in targets and positions[0] is not None:
                    t = world[parent.name][frame].inverted() @ t
                relative = Matrix.LocRotScale(t, q, s)
                loc, quat, scl = (inverse @ relative).decompose()
                if previous and previous.dot(quat) < 0:
                    quat.negate()
                previous = quat
                values[frame] = (*loc, *quat, *scl)
            if bone.name in ancestors:
                world[bone.name].append(world[parent.name][frame] @ relative if parent else relative)
        if track:
            _curves(action, rig.pose.bones[bone.name], times, values)
    return action


def activate(context, rig, first, preserve_mode=False):
    ad = rig.animation_data_create()
    if ad.action:
        return False
    if not preserve_mode:
        for bone in rig.pose.bones:
            bone.rotation_mode = 'QUATERNION'
    ad.action = first
    if getattr(first, 'slots', None):
        ad.action_slot = first.slots[0]
    context.scene.frame_start = 1
    context.scene.frame_end = max(2, round(first.frame_range[1]))
    context.scene.frame_set(1)
    return True
