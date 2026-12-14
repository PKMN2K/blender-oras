# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build editable StudioMDL references and name-matched Actions in Blender."""

from collections import defaultdict
from pathlib import Path
import re

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

from . import bch, import_model, import_motion, import_scene, smd, smd_material


def _axis(doc, rig, setting):
    if setting != 'AUTO':
        return setting
    if rig and rig.get('oras_model'):
        return rig.get('oras_smd_up', 'Y')
    names = {n.name for n in doc.nodes.values()}
    if 'blender_implicit' in names or any(n.startswith('ValveBiped.') for n in names):
        return 'Z'
    # The text format has no axis declaration. Recognize common Gen 6 identifiers.
    if ('Origin' in names or re.match(r'pm\d{4}', doc.path.stem, re.I) or
            any(re.search(r'\bpm\d{4}_', label, re.I) for label, _ in doc.triangles)):
        return 'Y'
    return 'Z'


def _local(values, scale):
    return Matrix.LocRotScale(Vector(values[:3]) * scale, Euler(values[3:], 'XYZ'), None)


def _reference(doc, basis, scale, warnings):
    bones, world, indices = [], [], {}
    for index, node in doc.nodes.items():
        parent = indices[node.parent] if node.parent != -1 else -1
        indices[index] = len(bones)
        bones.append(bch.Bone(node.name, parent))
        if index not in doc.first_pose and len(doc.nodes) > 1:
            warnings.add(f"{doc.path.name} has incomplete rest transforms. Missing joints use identity")
        local = _local(doc.first_pose.get(index, (0,) * 6), scale)
        world.append((world[parent] if parent >= 0 else basis) @ local)
    return bones, world


def _validate(doc, skeleton, basis, scale, warnings):
    for node in doc.nodes.values():
        if node.name not in skeleton:
            raise ValueError(f"{doc.path.name} needs bone '{node.name}'. Select the matching rig")
        parent = doc.nodes[node.parent].name if node.parent != -1 else None
        if parent != skeleton[node.name][0]:
            raise ValueError(f"{doc.path.name} has a different parent for '{node.name}'")
    if doc.triangles:
        bones, world = _reference(doc, basis, scale, warnings)
        for bone, matrix in zip(bones, world):
            if not np.allclose(matrix, skeleton[bone.name][1], rtol=1e-5, atol=1e-4):
                raise ValueError(f"{doc.path.name} has a different bind pose at '{bone.name}'. Import separately")


def _geometry(context, doc, rig, basis, scale, flip, materials, warnings):
    points, weights, faces, labels, normals, coords = [], [], [], [], [], []
    slots, lookup, seen = {}, {}, set()
    matrix = basis.to_3x3()
    for label, triangle in doc.triangles:
        if len({c.position for c in triangle}) < 3:
            warnings.add(f"Skipped collapsed triangles in {doc.path.name}")
            continue
        face = []
        for c in triangle:
            key = c.position, c.weights
            if key not in lookup:
                lookup[key] = len(points)
                points.append(matrix @ Vector(c.position) * scale)
                weights.append(c.weights)
            face.append(lookup[key])
            normals.append((matrix @ Vector(c.normal)).normalized())
            coords.append(c.uvs)
        # Blender stores UVs and split normals on corners. Duplicate faces still
        # need separate vertices, as do coincident points with different skinning.
        geometry = tuple(sorted(face))
        if geometry in seen:
            for i, vertex in enumerate(face):
                face[i] = len(points)
                points.append(points[vertex])
                weights.append(weights[vertex])
        seen.add(geometry)
        faces.append(face)
        labels.append(slots.setdefault(label, len(slots)))
    if not faces:
        raise ValueError(f"{doc.path.name} has no usable triangles")
    mesh = bpy.data.meshes.new(doc.path.stem)
    mesh.from_pydata(points, [], faces)
    mesh.update()
    for label in slots:
        mesh.materials.append(materials.get(label, doc.path.parent))
    mesh.polygons.foreach_set('material_index', np.asarray(labels, dtype=np.int32))
    mesh.polygons.foreach_set('use_smooth', np.ones(len(faces), dtype=bool))
    layers = max(map(len, coords))
    if layers > 8:
        warnings.add("Blender supports eight UV maps. The ninth map was skipped")
    for index in range(min(8, layers)):
        layer = mesh.uv_layers.new(name=f'UV{index}' if index else 'UVMap')
        uv = np.asarray([v[index] if index < len(v) else (0, 0) for v in coords], dtype=np.float32)
        if flip:
            uv[:, 1] = 1 - uv[:, 1]
        layer.data.foreach_set('uv', uv.ravel())
    mesh.uv_layers.active_index = 0
    mesh.uv_layers[0].active_render = True
    mesh.normals_split_custom_set(normals)
    obj = bpy.data.objects.new(doc.path.stem, mesh)
    context.collection.objects.link(obj)
    obj.parent = rig
    obj['oras_smd_source'] = doc.path.name
    grouped = defaultdict(list)
    for vertex, influences in enumerate(weights):
        for bone, weight in influences:
            grouped[bone, weight].append(vertex)
    groups = {}
    for (bone, weight), vertices in grouped.items():
        if bone not in groups:
            groups[bone] = obj.vertex_groups.new(name=doc.nodes[bone].name)
        groups[bone].add(vertices, weight, 'REPLACE')
    obj.modifiers.new('SMD Armature', 'ARMATURE').object = rig
    return obj


def _tracks(doc):
    """Hold missing bones in a sparse pose, interpolating between explicit time markers."""
    by_bone = defaultdict(list)
    for i, pose in enumerate(doc.frames.values()):
        for index, values in pose.items():
            keys = by_bone[index]
            if keys and keys[-1][0] < i - 1:
                keys.append((i - 1, keys[-1][1]))
            keys.append((i, values))
    return by_bone


def _action(doc, rig, basis, scale, fps, source_fps, loop):
    start = next(iter(doc.frames))
    times = [1 + (t - start) * fps / source_fps for t in doc.frames]
    if times[-1] > 1048574:
        raise ValueError(f"{doc.path.name} exceeds Blender's frame limit")
    clip = bpy.data.actions.new(doc.path.stem)
    clip.use_fake_user = True
    clip.use_cyclic = loop
    clip.use_frame_range = True
    clip.frame_start, clip.frame_end = 1, times[-1]
    clip['oras_format'], clip['oras_original_name'] = 'SMD', doc.path.stem
    clip['smd_source_fps'] = source_fps
    if hasattr(clip, 'slots'):
        clip.slots.new('OBJECT', rig.name)
    for index, keys in _tracks(doc).items():
        name = doc.nodes[index].name
        bone = rig.data.bones[name]
        pb = rig.pose.bones[name]
        parent = bone.parent.matrix_local if bone.parent else basis
        # SMD stores parent-local absolute transforms. Blender keys are deltas
        # from the actual edit-bone matrices, including the parent and roll.
        to_pose = bone.matrix_local.inverted() @ parent
        if keys[0][0]:
            keys.insert(0, (keys[0][0] - 1, None))
        values = np.empty((len(keys), 10), dtype=np.float32)
        frames = np.empty(len(keys), dtype=np.float32)
        previous = None
        for k, (i, data) in enumerate(keys):
            matrix = to_pose @ _local(data, scale) if data is not None else Matrix.Identity(4)
            loc, rotation, size = matrix.decompose()
            if previous and previous.dot(rotation) < 0:
                rotation.negate()
            previous = rotation
            frames[k] = times[i]
            values[k] = (*loc, *rotation, *size)
        import_motion._curves(clip, pb, frames, values, respect_mode=True)
    return clip


def load(context, op):
    paths = [Path(bpy.path.abspath(op.directory)) / file.name for file in op.files if file.name]
    if not paths and op.filepath:
        paths = [Path(bpy.path.abspath(op.filepath))]
    if not paths:
        raise ValueError("Select an SMD reference model or skeletal animation")
    docs = smd.read_files(sorted(paths, key=lambda path: path.name.casefold()))
    models = [d for d in docs if d.triangles]
    clips = [d for d in docs if not d.triangles or len(d.frames) > 1] if op.import_animations else []
    if not (models or clips):
        raise ValueError("Enable Skeletal Actions to open animation-only SMD files")
    rig = None
    if op.target == 'SELECTED' or (op.target == 'AUTO' and not models):
        rig = import_scene._target(context)
    if op.target == 'SELECTED' and not rig:
        raise ValueError("Select an armature or one of its skinned meshes")
    warnings = set()
    new_rig = rig is None
    ref = max(models or clips, key=lambda d: len(d.nodes))
    up = _axis(ref, rig, op.up_axis)
    basis = import_model.TO_BLENDER if up == 'Y' else Matrix.Identity(4)
    flip = up == 'Y' if op.uv_origin == 'AUTO' else op.uv_origin == 'TOP'
    scale = op.global_scale if new_rig else rig.get('oras_scale', op.global_scale)
    if not 0 < scale <= 10000:
        raise ValueError("Invalid scale on the selected armature")
    if new_rig:
        if not models:
            warnings.add("No model selected. Used the first pose as the new rig's rest pose")
        bones, world = _reference(ref, basis, scale, warnings)
        skeleton = {b.name: (bones[b.parent].name if b.parent >= 0 else None, mat)
                    for b, mat in zip(bones, world)}
    else:
        skeleton = {b.name: (b.parent.name if b.parent else None, b.matrix_local) for b in rig.data.bones}
    for doc in docs:
        if (doc.triangles or op.import_animations) and (doc is not ref or not new_rig):
            _validate(doc, skeleton, basis, scale, warnings)
    if any(not name.isascii() for name in skeleton):
        warnings.add("For ORAS export, rename non-ASCII bones using ASCII")
    scene = context.scene
    active_action = not new_rig and rig.animation_data and rig.animation_data.action
    change_fps = bool(clips and op.set_fps and not active_action)
    fps = op.source_fps if change_fps else scene.render.fps / scene.render.fps_base
    materials = smd_material.Materials(op.texture_directory, op.import_textures, op.pack_textures)
    selected, active = list(context.selected_objects), context.view_layer.objects.active
    before = set(import_scene._ids())
    try:
        if new_rig:
            for obj in selected:
                obj.select_set(False)
            rig = import_model.armature(context, ref.path.stem, bones, scale, world)
            rig['oras_smd_up'] = up
        meshes = [_geometry(context, model, rig, basis, scale, flip, materials, warnings) for model in models]
        actions = [_action(d, rig, basis, scale, fps, op.source_fps, op.loop) for d in clips]
        if meshes or new_rig:
            for obj in list(context.selected_objects):
                obj.select_set(False)
            for obj in meshes + [rig]:
                obj.select_set(True)
            context.view_layer.objects.active = rig
        if actions:
            if change_fps:
                scene.render.fps, scene.render.fps_base = op.source_fps, 1
            if not import_motion.activate(context, rig, actions[0], preserve_mode=True):
                warnings.add("Kept the active Action. Choose the new clips in the Action Editor")
    except Exception:
        if context.mode == 'EDIT_ARMATURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        created = set(import_scene._ids()) - before
        if created:
            bpy.data.batch_remove(ids=list(created))
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active
        raise
    if materials.missing:
        sample = sorted(materials.missing)[0]
        warnings.add(f"{len(materials.missing)} missing images including '{sample}'. Check the texture folder")
    for message in sorted(warnings):
        op.report({'WARNING'}, message)
    op.report({'INFO'}, f"SMD • {up} up • {len(meshes)} meshes • {len(rig.data.bones)} bones • "
              f"{len(materials.images)} images • {len(actions)} Actions")
