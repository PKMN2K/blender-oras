# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turn parsed model and texture resources into editable Blender data."""

import json
from math import cos, sin
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from zlib import compress, crc32

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

from .motion import AXIS
from .pica import uv_offset


TO_BLENDER = AXIS.transposed()


def _chunk(tag, data):
    return pack('>I', len(data)) + tag + data + pack('>I', crc32(tag + data))


def _png(rgba):
    h, w = rgba.shape[:2]
    rows = b''.join(b'\0' + row.tobytes() for row in rgba)
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', pack('>2I5B', w, h, 8, 6, 0, 0, 0)) +
            _chunk(b'IDAT', compress(rows, 3)) + _chunk(b'IEND', b''))


def images(textures):
    # Let Blender decode the lossless bytes through its normal sRGB pipeline.
    # No source paths or game-derived filenames are written to the user's disk.
    result = {}
    with TemporaryDirectory() as folder:
        for i, (name, (rgba, fmt)) in enumerate(textures.items()):
            path = Path(folder) / f'{i}.png'
            path.write_bytes(_png(rgba))
            image = bpy.data.images.load(str(path), check_existing=False)
            image.name = name
            image['oras_name'], image['oras_format'] = name, fmt
            if name.lower().endswith(('nor', '_normal', '_nrm')):
                image.colorspace_settings.name = 'Non-Color'
            image.use_fake_user = True
            image.pack()
            image.filepath_raw = '//' + bpy.path.clean_name(image.name) + '.png'
            result[name] = image
    return result


def _coordinates(tree, spec, node):
    mode, sx, sy, angle, tx, ty = spec.uv[:6]
    mirror = spec.wrap[:2] in ((3, 2), (2, 3))
    if not mirror and (sx, sy, angle, tx, ty) == (1, 1, 0, 0, 0):
        return
    if sx == 0 and sy == 0:
        return
    c, s = cos(angle), sin(angle)
    # Change from CTR texture coordinates to Blender's bottom-up UV system.
    u, v = uv_offset(mode, sx, sy, angle, tx, ty)
    coord = tree.nodes.new('ShaderNodeTexCoord')
    coord.location = (-1420, 300)
    output = coord.outputs['UV']
    if angle:
        rot = tree.nodes.new('ShaderNodeMapping')
        rot.location = (-1200, 300)
        rot.inputs['Rotation'].default_value[2] = -angle
        tree.links.new(output, rot.inputs['Vector'])
        output = rot.outputs['Vector']
    scale = tree.nodes.new('ShaderNodeMapping')
    scale.location = (-960, 300)
    scale.inputs['Scale'].default_value = (sx, sy, 1)
    scale.inputs['Location'].default_value = (u - sx * s, 1 - v - sy * c, 0)
    tree.links.new(output, scale.inputs['Vector'])
    output = scale.outputs['Vector']
    if mirror:
        # PICA can mirror U and repeat V independently. Blender's extension
        # applies to both axes, so fold the mirrored axis before sampling.
        node.extension = 'REPEAT'
        split = tree.nodes.new('ShaderNodeSeparateXYZ')
        join = tree.nodes.new('ShaderNodeCombineXYZ')
        fold = tree.nodes.new('ShaderNodeMath')
        split.location, fold.location, join.location = (-720, 300), (-520, 300), (-330, 300)
        for n in (coord, scale, split, fold, join):
            n.location.x -= 560
        if angle:
            rot.location.x -= 560
        fold.operation = 'PINGPONG'
        fold.inputs[1].default_value = 1
        ax = spec.wrap[:2].index(3)
        tree.links.new(output, split.inputs[0])
        tree.links.new(split.outputs[ax], fold.inputs[0])
        tree.links.new(fold.outputs[0], join.inputs[ax])
        tree.links.new(split.outputs[1 - ax], join.inputs[1 - ax])
        output = join.outputs[0]
    tree.links.new(output, node.inputs['Vector'])


def _link(mat, node, image):
    node.image = image
    if int(node['oras_unit']) != 0:
        return
    tree = mat.node_tree
    bsdf = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf:
        for source, target in [('Color', 'Base Color'), ('Alpha', 'Alpha')]:
            port = bsdf.inputs[target]
            if not port.is_linked and (source == 'Color' or mat.get('oras_cutout')):
                tree.links.new(node.outputs[source], port)


def attach(materials, loaded):
    """Bind a later texture pack only to explicitly tagged image nodes."""
    linked = 0
    for material in materials:
        if material and material.use_nodes:
            for node in material.node_tree.nodes:
                if node.type == 'TEX_IMAGE' and 'oras_unit' in node and node.get('oras_name') in loaded:
                    _link(material, node, loaded[node['oras_name']])
                    linked += 1
                elif node.type == 'TEX_IMAGE' and 'oras_swap' in node and node.get('oras_name') in loaded:
                    node.image = loaded[node['oras_name']]
                    linked += 1
    return linked


def _material(spec, loaded, missing):
    mat = bpy.data.materials.new(spec.name or "ORAS Material")
    mat.use_nodes = True
    mat['oras_shader'], mat['oras_cutout'] = spec.shader, spec.cutout
    mat['oras_name'], mat['oras_uv'] = spec.name, list(map(float, spec.uv))
    mat['oras_wrap'] = list(spec.wrap)
    mat['oras_colors'] = json.dumps(spec.colors)
    mat['oras_tev'] = json.dumps(spec.tev)
    if getattr(spec, 'rim', ()):
        mat['oras_rim'] = spec.rim
    if getattr(spec, 'retail_uv', False):
        mat['oras_retail_uv'] = True
    if getattr(spec, 'reflection', ()):
        from .retail import assign_table
        assign_table(mat, spec.reflection)
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.inputs['Roughness'].default_value = 0.8
    for i, name in enumerate(spec.textures):
        if not name:
            continue
        node = tree.nodes.new('ShaderNodeTexImage')
        node.name, node.label = f'ORAS Texture {i}', name
        node['oras_unit'], node['oras_name'] = i, name
        node.location = (-670, 300 - 350 * i)
        if i == 0:
            wrap = spec.wrap[0]
            node.extension = ('EXTEND', 'CLIP', 'REPEAT', 'MIRROR')[wrap & 3]
            _coordinates(tree, spec, node)
            for candidate in tree.nodes:
                if candidate.type in {'MAPPING', 'TEX_COORD', 'MATH', 'SEPARATE_XYZ', 'COMBINE_XYZ'}:
                    candidate.location.x -= 2770
        if name in loaded:
            _link(mat, node, loaded[name])
        else:
            missing.add(name)
    return mat


def rest_matrices(bones, scale):
    world = []
    for b in bones:
        if not b.name or len(b.name.encode()) > 63:
            raise ValueError("Blender requires nonempty bone names of at most 63 bytes")
        transform = Matrix.LocRotScale(Vector(b.translation) * scale, Euler(b.rotation, 'XYZ'), b.scale)
        world.append((world[b.parent] if b.parent >= 0 else TO_BLENDER) @ transform)
    return world


def armature(context, name, bones, scale, world):
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    context.collection.objects.link(rig)
    context.view_layer.objects.active = rig
    rig.select_set(True)
    rig['oras_model'], rig['oras_scale'] = name, scale
    data.display_type = 'STICK'
    lengths = [[] for _ in bones]
    for i, b in enumerate(bones):
        if b.parent >= 0:
            length = (world[b.parent].translation - world[i].translation).length
            if length > 0.00001:
                lengths[b.parent].append(length)
    lengths_all = [v for group in lengths for v in group]
    unit = float(np.median(lengths_all)) if lengths_all else scale
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        edits = []
        for i, b in enumerate(bones):
            edit = data.edit_bones.new(b.name)
            if b.parent >= 0:
                edit.parent = edits[b.parent]
            length = min(min(lengths[i], default=unit * 0.4), unit * 2)
            # Subtracting almost coincident float32 endpoints loses the
            # direction of very short facial joints. Length is display-only.
            minimum = max(map(abs, world[i].translation)) / 128
            edit.tail = (0, max(0.0001, minimum, length), 0)
            # Preserve the engine joint axes, including the roll. The direction
            # of an arbitrary child is not necessarily the local Y axis.
            matrix = world[i].to_quaternion().to_matrix().to_4x4()
            matrix.translation = world[i].translation
            edit.matrix = matrix
            edit.align_roll(matrix.col[2].xyz)
            edits.append(edit)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    if len(data.bones) != len(bones):
        raise ValueError("The rig contains a collapsed bone. Increase import scale")
    for p in rig.pose.bones:
        p.rotation_mode = 'QUATERNION'
    return rig


def _weights(attrs, index, palette):
    if not palette:
        return ()
    if len(palette) == 1:
        return ((palette[0], 1.0),)
    ids = attrs[7][index] if 7 in attrs else (0,)
    weights = attrs[8][index] if 8 in attrs else (1.0,)
    merged = {}
    for local, weight in zip(ids, weights):
        if weight <= 0:
            continue
        if not 0 <= int(local) < len(palette):
            raise ValueError("Vertex references a bone outside its local palette")
        bone = palette[int(local)]
        merged[bone] = merged.get(bone, 0.0) + float(weight)
    total = sum(merged.values())
    return tuple((k, v / total) for k, v in sorted(merged.items())) if total else ((palette[0], 1.0),)


def _mesh(context, spec, material, rig, bones, world, scale):
    attrs = spec.attributes
    points, normals, faces, originals, skin = [], [], [], [], []
    lookup = {}
    for triangles, palette, kind in spec.parts:
        for tri in triangles:
            face = []
            for idx in tri:
                i = int(idx)
                influence = _weights(attrs, i, palette)
                key = (i, influence, kind)
                if key not in lookup:
                    lookup[key] = len(points)
                    originals.append(i)
                    skin.append(influence)
                    rigid = kind == 2 and influence
                    transform = world[influence[0][0]] if rigid else TO_BLENDER
                    points.append(transform @ (Vector(attrs[0][i]) * scale))
                    if 1 in attrs:
                        normal = Vector(attrs[1][i][:3])
                        normals.append((transform.to_3x3() @ normal).normalized())
                face.append(lookup[key])
            faces.append(face)
    mesh = bpy.data.meshes.new(spec.name)
    mesh.from_pydata(points, [], faces)
    mesh.update()
    mesh.materials.append(material)
    obj = bpy.data.objects.new(spec.name, mesh)
    context.collection.objects.link(obj)
    obj['oras_node'] = spec.name
    from .preserve import topology
    ids = mesh.attributes.new(name='oras_source_vertex', type='INT', domain='POINT')
    ids.data.foreach_set('value', np.asarray(originals, dtype=np.int32))
    obj['oras_topology'] = topology(mesh)
    obj['oras_scale'] = scale
    if normals:
        mesh.polygons.foreach_set('use_smooth', np.ones(len(faces), dtype=bool))
        mesh.normals_split_custom_set_from_vertices(normals)
        if material.get('oras_shader') == '1@PokePack':
            rest = mesh.attributes.new(name='ORAS_Rest', type='FLOAT_VECTOR', domain='POINT')
            rest.data.foreach_set('vector', np.asarray(normals, dtype=np.float32).ravel())
            material['oras_rest_normal'] = True
    loops = np.asarray(originals)[np.asarray(faces).ravel()]
    for unit in range(3):
        if unit + 4 in attrs:
            uv = attrs[unit + 4][loops, :2].copy()
            uv[:, 1] = 1 - uv[:, 1]
            layer = mesh.uv_layers.new(name='UVMap' if not unit else f'UV{unit}')
            layer.data.foreach_set('uv', uv.ravel())
    if mesh.uv_layers:
        mesh.uv_layers.active_index = 0
        mesh.uv_layers[0].active_render = True
    if 3 in attrs:
        rgba = np.ones((len(points), 4), dtype=np.float32)
        rgba[:, :attrs[3].shape[1]] = attrs[3][originals]
        color = mesh.color_attributes.new(name='Color', type='FLOAT_COLOR', domain='POINT')
        color.data.foreach_set('color', rgba.ravel())
        material['oras_vertex_color'] = True
    if rig:
        obj.parent = rig
        groups = {}
        for i, weights in enumerate(skin):
            for bone, weight in weights:
                if bone not in groups:
                    groups[bone] = obj.vertex_groups.new(name=bones[bone].name)
                groups[bone].add([i], weight, 'REPLACE')
        obj.modifiers.new('ORAS Armature', 'ARMATURE').object = rig
    return obj


def build(context, model, loaded, missing, scale):
    world = rest_matrices(model.bones, scale)
    rig = armature(context, model.name, model.bones, scale, world) if model.bones else None
    materials = [_material(spec, loaded, missing) for spec in model.materials]
    objects = [_mesh(context, mesh, materials[mesh.material], rig, model.bones, world, scale)
               for mesh in model.meshes]
    for i, obj in enumerate(objects):
        obj['oras_batch'] = i
        obj['oras_address'] = model.address
        obj['oras_source_hash'] = model.digest
    if model.name.lower().endswith('_shadow'):
        for obj in objects + ([rig] if rig else []):
            obj.hide_render = True
            obj.hide_set(True)
    return rig, objects
