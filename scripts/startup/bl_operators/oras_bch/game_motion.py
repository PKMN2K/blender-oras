# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bind Blender samples to a native Gen 6 motion skeleton."""

from math import floor
from struct import unpack_from

from mathutils import Euler, Matrix, Quaternion, Vector

from . import gf1


def _quat(v):
    return Quaternion((v[3], v[0], v[1], v[2])).normalized()


def _sample(values, time, rotation=False):
    i = min(floor(time), len(values) - 1)
    j = min(i + 1, len(values) - 1)
    if i == j or time == i:
        return _quat(values[i]) if rotation else Vector(values[i])
    if rotation:
        return _quat(values[i]).slerp(_quat(values[j]), time - i)
    return Vector(values[i]).lerp(Vector(values[j]), time - i)


def _rest(bones):
    index = {b.name: i for i, b in enumerate(bones)}
    first = index.get('Origin', 0)
    joints = []
    remap = {}
    if 'Origin' not in index:
        joints.append(gf1.Joint('Origin', -1, 0, (0, 0, 0), (0, 0, 0, 1)))
    for i, b in enumerate(bones):
        if 'Origin' in index and i != first and b.parent not in remap:
            continue
        parent = -1 if b.name == 'Origin' else remap.get(b.parent, 0)
        remap[i] = len(joints)
        q = Euler(b.rotation, 'XYZ').to_quaternion()
        joints.append(gf1.Joint(b.name, parent, 0, b.translation, (q.x, q.y, q.z, q.w)))
    return joints, first


def _bind(joints, source):
    by_name = {b.name: b for b in source}
    binding = []
    for i, b in enumerate(joints):
        src = by_name.get(b.name)
        if not src:
            raise ValueError(f"GF1 template bone '{b.name}' is missing from the rig")
        if i and (src.parent < 0 or source[src.parent].name != joints[b.parent].name):
            raise ValueError(f"Hierarchy mismatch at '{b.name}', expected parent '{joints[b.parent].name}'")
        # Map the source rest frame to the target rest frame at each joint.
        parent = binding[b.parent][2] if i else Quaternion()
        adjust = (_quat(b.q).inverted() @ parent @ _quat(src.q)).normalized()
        binding.append((src, parent, adjust))
    return binding


def _channels(clip, joints, binding, end, warnings):
    # Work one bone at a time. Keep a parent's world matrices only when
    # required by a world-space target (for instance, a foot IK channel).
    world = {}
    ancestors = set()
    for b in joints:
        if b.flags & 8:
            p = b.parent
            while p >= 0:
                ancestors.add(p)
                p = joints[p].parent
    if ancestors:
        warnings.add("World-space GF1 targets present. Verify the game's IK against the original")
    for i, (joint, bind) in enumerate(zip(joints, binding)):
        source, parent, adjust = bind
        channels = clip.tracks.get(joint.name)
        if channels is None:
            # Synthetic implicit Origin for rigs that use a differently named root.
            channels = ([(1, 1, 1)], [(0, 0, 0, 1)], [(0, 0, 0)])
        if i in ancestors:
            world[i] = []
        previous = None
        values = [[] for _ in range(9)]
        for f in range(end + 1):
            at = (clip.samples - 1) * f / end
            s = _sample(channels[0], at)
            q = (parent @ _sample(channels[1], at, True) @ adjust.inverted()).normalized()
            t = Vector(joint.t) + parent @ (_sample(channels[2], at) - Vector(source.t))
            if i in ancestors or joint.flags & 8:
                mat = Matrix.LocRotScale(t, q, s)
                if joint.parent >= 0:
                    mat = world[joint.parent][f] @ mat
                if i in ancestors:
                    world[i].append(mat)
                if joint.flags & 8:
                    t = mat.translation
            euler = q.to_euler('XYZ', previous) if previous else q.to_euler('XYZ')
            previous = euler
            for col, v in zip(values, (*t, *euler, *s)):
                col.append(v)
        # Omit full rest-pose groups. The runtime then uses the skeleton.
        # Scale has no GF1 bind field, so leave non-unit samples explicit.
        if not joint.flags & 8 and all(max(abs(x - joint.t[j]) for x in values[j]) < 1e-6 for j in range(3)):
            values[:3] = [None] * 3
        if all(max(abs(x - 1) for x in a) < 1e-6 for a in values[6:]):
            values[6:] = [None] * 3
        yield tuple(values)


def export(asset, warnings, template=None, slot=1, fit=True):
    if not asset.clips:
        raise ValueError("A Gen 6 motion pack needs a skeletal Action")
    source, first = _rest(asset.bones)
    target = gf1.Template(template) if template is not None else None
    joints = target.joints if target else source
    binding = _bind(joints, source)
    used = {j.name for j in joints}
    result = {}
    for i, clip in enumerate(asset.clips, slot):
        for name, channels in clip.tracks.items():
            if name not in used and any(len(c) > 1 for c in channels):
                raise ValueError(f"Animated bone '{name}' is outside the GF1 motion skeleton")
        end = clip.samples - 1
        prefix = 0
        if target:
            old = target.original(i)
            if len(old) < 7:
                raise ValueError(f"Truncated GF1 motion in slot {i}")
            prefix = old[4] & 63
            old_end = unpack_from('<H', old, 2)[0]
            if fit and old_end:
                end = old_end
            elif old_end != end:
                warnings.add("Changed motion length. Companion events retain their original timing")
        if end * len(joints) > 1800000:
            raise ValueError("Motion is too long for a single export")
        result[i] = gf1.encode_clip(end, _channels(clip, joints, binding, end, warnings), prefix)
    if target:
        return target.replace(result)
    return gf1.new_pack(joints, first, list(result.values()))
