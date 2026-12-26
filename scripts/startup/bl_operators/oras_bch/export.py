# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene, material and per-corner mesh extraction. No source mesh edits."""

from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
import json
import os
import re

import bpy
from mathutils import Matrix

from . import bch, game_motion, geometry, gf1, motion, slots, texture


MESH_MODES = {'COMBINED', 'MODEL', 'PC', 'MM'}
TEX_MODES = {'COMBINED', 'TEXTURES', 'PT', 'MM'}
MOTION_MODES = {'MATERIAL', 'MAT_REPLACE', 'ANIMATIONS', 'TEMPLATE', 'GF1', 'MM'}


def _label(text):
    return re.sub(r'[^a-zA-Z0-9_.-]+', '_', text).strip('_') or 'unnamed'


class Names:
    def __init__(self):
        self.issued = set()

    def __call__(self, text):
        base = name = _label(text)
        number = 1
        while name in self.issued:
            number += 1
            name = f'{base}_{number}'
        self.issued.add(name)
        return name


def _material_source(mat):
    fallback = tuple(mat.diffuse_color) if mat else (1, 1, 1, 1)
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None, fallback
    nodes = mat.node_tree.nodes
    if mat.get('oras_preview') or (mat.get('oras_retail') and 'oras_shader' in mat):
        node = next((n for n in nodes if n.type == 'TEX_IMAGE' and n.get('oras_unit') == 0), None)
        return node if node and node.image else None, fallback
    bsdf = next((node for node in nodes if node.type == 'BSDF_PRINCIPLED' and
                 any(link.to_node.type == 'OUTPUT_MATERIAL' and (link.to_node.is_active_output or link.to_node.get('oras_previous_output'))
                     for link in node.outputs[0].links)), None)
    if bsdf:
        base = bsdf.inputs['Base Color']
        fallback = (*base.default_value[:3], bsdf.inputs['Alpha'].default_value)
        if not base.is_linked:
            return None, fallback
        node = base.links[0].from_node
        if node.type == 'TEX_IMAGE' and node.image:
            return node, fallback
        raise ValueError(f"'{mat.name}' needs a baked image connected directly to Base Color")
    images = [n for n in nodes if n.type == 'TEX_IMAGE' and n.image]
    if len(images) == 1:
        return images[0], fallback
    raise ValueError(f"'{mat.name}' needs a Principled BSDF or a single image texture")


class Materials:
    def __init__(self, scene, op, warnings):
        self.scene = scene
        self.op = op
        self.warnings = warnings
        self.indices = {}
        self.textures = {}
        self.mat_name, self.tex_name = Names(), Names()
        self.textured = set()

    def _texture(self, image, color, name, external=''):
        key = image if image else ('external', external) if external else ('solid', color)
        if key not in self.textures:
            if image:
                stem = image.get('oras_name') or re.sub(
                    r'\.(png|tga|jpg|jpeg|bmp|dds|tif|tiff|exr)$', '', image.name, flags=re.I)
            elif external:
                if self.op.output in TEX_MODES:
                    raise ValueError(f"Missing '{external}'. Import its texture pack or export Model Only")
                stem = external
            else:
                stem = name + '_color'
            tex = self.textures[key] = self.tex_name(stem)
            if self.op.output in TEX_MODES:
                self.scene.textures.append(texture.from_image(
                    tex, image, color, texture.FORMATS[self.op.texture_format], self.op.resize, self.warnings))
        return self.textures[key]

    def add(self, mat):
        if mat in self.indices:
            return self.indices[mat]
        source = bool(mat and self.op.shader == 'SOURCE' and mat.use_nodes and 'oras_shader' in mat)
        is_smd = mat and 'oras_smd_material' in mat
        name = self.mat_name(mat['oras_name'] if source or is_smd else mat.name if mat else 'Default')
        node, color = _material_source(mat)
        image = node.image if node else None
        tagged = {n['oras_unit']: n for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE' and
                  'oras_unit' in n and 'oras_name' in n} if source else {}
        external = tagged[0]['oras_name'] if 0 in tagged else ''
        if is_smd and not image and self.op.output in {'MODEL', 'PC'} and mat.use_nodes:
            external = next((n['oras_name'] for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE'
                             and n.get('oras_unit') == 0 and 'oras_name' in n), '')
        base = self._texture(image, color, name, external)
        wrap = {'EXTEND': 0, 'CLIP': 1, 'REPEAT': 2, 'MIRROR': 3}.get(node.extension, 2) if node else 2
        idx = self.indices[mat] = len(self.scene.materials)
        if node:
            self.textured.add(idx)
            if node.inputs['Vector'].is_linked and node != tagged.get(0):
                self.warnings.add("Using the active UV set. Bake shader UV transformations before export")
        material = bch.Material(name, base, wrap, bool(node and node.interpolation == 'Closest'), self.op.cutout)
        if source:
            material.shader = mat['oras_shader']
            material.tev = json.loads(mat.get('oras_tev', '{}'))
            colors = json.loads(mat.get('oras_colors', '{}'))
            if material.tev:
                stages = material.tev.get('stages', ())
                words = [material.tev.get(k) for k in ('update', 'constants', 'buffer', 'alpha')]
                if (len(stages) != 6 or any(len(row) != 5 for row in stages) or
                        any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF
                            for v in words + [x for row in stages for x in row])):
                    raise ValueError(f"Invalid PICA material settings on '{name}'")
            if colors:
                material.colors = tuple(sum(round(v * 255) << (8 * i) for i, v in enumerate(colors[str(k)]))
                                        for k in (7, 8, 9, 10, 11, 1, 2, 3, 4, 5, 6, 18))
            material.uv = tuple(mat['oras_uv'])
            material.wraps = tuple(mat['oras_wrap'])
            material.cutout = bool(mat.get('oras_cutout'))
            if len(material.uv) != 18 or len(material.wraps) != 6 or not material.shader.isascii():
                raise ValueError(f"Invalid imported settings on '{name}'")
            extra = ['', '']
            for i in (1, 2):
                tex = tagged.get(i)
                if tex:
                    extra[i - 1] = self._texture(tex.image, color, name, tex['oras_name'])
            material.extra = tuple(extra)
        if mat and (mat.get('oras_preview') or mat.get('oras_retail')):
            for swap in mat.node_tree.nodes:
                if swap.type == 'TEX_IMAGE' and 'oras_swap' in swap:
                    image = swap.image
                    if image and image.get('oras_raw_source'):
                        image = image['oras_raw_source']
                    texname = self._texture(image, color, name, swap['oras_name'])
                    if texname != swap['oras_name']:
                        raise ValueError("Choose unique ASCII texture names for animated swaps")
        self.scene.materials.append(material)
        return idx


def _weights(obj, mesh, rig, ids, warnings):
    default = ids.get(obj.parent_bone, 0) if obj.parent_type == 'BONE' else 0
    attached = rig and obj.find_armature() == rig
    groups = {g.index: ids[g.name] for g in obj.vertex_groups if g.name in ids} if attached else {}
    weights = []
    for v in mesh.vertices:
        pairs = [(groups[g.group], g.weight) for g in v.groups if g.group in groups and g.weight > 0]
        if len(pairs) > 4:
            warnings.add(f"'{obj.name}' uses more than four weights. Kept the strongest four")
        if not pairs and attached and obj.parent_type != 'BONE':
            warnings.add(f"Unweighted vertices on '{obj.name}' bound to the root")
        weights.append(geometry.quantize(pairs) if pairs else ((default, 100),))
    return weights


def _triangles(mesh, triangles, world, weights):
    normal_matrix = world.to_3x3().inverted().transposed()
    flip = world.to_3x3().determinant() < 0
    uv0 = next((u for u in mesh.uv_layers if u.active_render), mesh.uv_layers.active)
    uv1 = next((u for u in mesh.uv_layers if u != uv0), None)
    color = mesh.color_attributes.active_color
    for tri in triangles:
        corners = []
        for li in reversed(tri.loops) if flip else tri.loops:
            vi = mesh.loops[li].vertex_index
            position = world @ mesh.vertices[vi].co
            normal = (normal_matrix @ mesh.corner_normals[li].vector).normalized()
            first = uv0.data[li].uv if uv0 else (0, 0)
            second = uv1.data[li].uv if uv1 else first
            rgba = (255, 255, 255, 255)
            if color and color.domain in {'POINT', 'CORNER'}:
                values = color.data[vi if color.domain == 'POINT' else li].color
                rgba = tuple(max(0, min(255, round(x * 255))) for x in values)
            fields = (*position, *normal, *rgba, first[0], 1 - first[1], second[0], 1 - second[1])
            corners.append((fields, weights[vi]))
        yield corners


def _object(context, obj, node, rig, scene, materials, op, warnings):
    evaluated = None
    # Read skinned objects from bind geometry to avoid baking a posed mesh
    # and deforming it a second time when the exported skeleton plays.
    attached = rig and obj.find_armature() == rig
    if not attached and op.apply_modifiers and op.output in MESH_MODES:
        evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
    elif attached and op.output in MESH_MODES and any(
            m.type != 'ARMATURE' and m.show_viewport for m in obj.modifiers):
        warnings.add(f"'{obj.name}' uses bind geometry. Non-armature modifiers were skipped")
    try:
        mesh = evaluated.to_mesh() if evaluated else obj.data
        slots = (evaluated or obj).material_slots
        mesh.calc_loop_triangles()
        grouped = defaultdict(list)
        for triangle in mesh.loop_triangles:
            grouped[triangle.material_index].append(triangle)
        if not grouped and op.output not in MESH_MODES:
            grouped.update({i: [] for i in range(len(slots))})
        if op.output in MESH_MODES:
            world = Matrix.Scale(op.global_scale, 4) @ motion.AXIS @ (evaluated or obj).matrix_world
            if abs(world.to_3x3().determinant()) < 1e-18:
                raise ValueError(f"'{obj.name}' has zero scale")
            weights = _weights(obj, mesh, rig, {b.name: i for i, b in enumerate(scene.bones)}, warnings)
        for slot, faces in sorted(grouped.items()):
            mat = materials.add(slots[slot].material if slot < len(slots) else None)
            if op.output not in MESH_MODES:
                continue
            if mat in materials.textured and not mesh.uv_layers:
                raise ValueError(f"'{obj.name}' has a texture but no UV map. Unwrap the mesh first")
            tris = _triangles(mesh, faces, world, weights)
            scene.meshes.extend(geometry.batches(node, mat, tris))
    finally:
        if evaluated is not None:
            evaluated.to_mesh_clear()


def _selection(context, op):
    objects = context.selected_objects if op.use_selection else context.visible_objects
    meshes = [o for o in objects if o.type == 'MESH']
    rigs = {o.find_armature() for o in meshes} - {None}
    if not meshes or op.output in MOTION_MODES:
        rigs.update(o for o in objects if o.type == 'ARMATURE')
    if len(rigs) > 1 and op.output not in {'TEXTURES', 'PT'}:
        raise ValueError("Select one armature and its meshes per export")
    rig = next(iter(rigs), None)
    if not meshes and rig:
        meshes = [o for o in context.visible_objects if o.type == 'MESH' and o.find_armature() == rig]
    if op.output in MESH_MODES | TEX_MODES and not meshes:
        raise ValueError("Select a mesh or its armature in Object Mode")
    return sorted(meshes, key=lambda obj: obj.name), rig


def collect(context, op, warnings):
    meshes, rig = _selection(context, op)
    name = op.model_name or (rig.data.bones[0].name if rig and rig.data.bones else
                             meshes[0].name if meshes else 'Model')
    shader = op.custom_shader if op.shader == 'CUSTOM' else op.shader
    if shader == 'SOURCE':
        shader = '0@PokePack'
    if not re.fullmatch(r'[0-9]+@[A-Za-z0-9_.-]+', shader):
        raise ValueError("Enter the shader reference as index@name")
    scene = bch.Scene(_label(name), shader)
    if op.output not in {'TEXTURES', 'PT'}:
        scene.bones = motion.skeleton(rig, op.global_scale)
    if op.output in TEX_MODES | MESH_MODES:
        names = Names()
        mats = Materials(scene, op, warnings)
        for obj in meshes:
            node = obj.get('oras_node') if op.shader == 'SOURCE' else None
            _object(context, obj, node or names(obj.name), rig, scene, mats, op, warnings)
    requested = op.animation_source in {'ALL', 'SCENE'}
    active = op.animation_source == 'ACTIVE' and rig and rig.animation_data and rig.animation_data.action
    if op.output in MOTION_MODES or (op.output == 'COMBINED' and (requested or active)):
        motion.bake(context, rig, scene, op, Names())
    return scene


def build(asset, op, warnings, template=None):
    if op.output == 'MAT_REPLACE':
        from .companions import replace
        return replace(template, asset.material_clips, op.motion_slot, op.fit_duration)
    if op.output == 'PC':
        return gf1.container(b'PC', [bch.encode(asset, 'MODEL')])
    if op.output == 'PT':
        return gf1.container(b'PT', [bch.encode(asset, 'TEXTURES')])
    if op.output in {'GF1', 'TEMPLATE', 'MM'}:
        if op.output == 'TEMPLATE' and not template:
            raise ValueError("Choose an original decompressed ORAS pack")
        if template and template[:4] == b'BCH\0':
            return slots.BCHSlots(template).patch(asset.clips, op.motion_slot, op.fit_duration, warnings)
        data = game_motion.export(asset, warnings, template, op.motion_slot, op.fit_duration)
        if op.output == 'MM':
            parts = [bch.encode(bch.Scene(
                asset.name, asset.shader, asset.bones, asset.materials, asset.meshes, asset.textures)), data]
            if asset.material_clips:
                parts.append(bch.encode(asset, 'MATERIAL'))
            return gf1.container(b'MM', parts)
        return data
    return bch.encode(asset, op.output)


def save(context, op):
    if not op.filepath:
        raise ValueError("Choose an export path")
    dst = Path(bpy.path.abspath(op.filepath))
    if dst.suffix.lower() not in {op.filename_ext, '.bin'}:
        raise ValueError(f"Choose a {op.filename_ext} or .bin output file")
    if bpy.data.filepath and dst.resolve() == Path(bpy.data.filepath).resolve():
        raise ValueError("Choose a separate output file")
    template = None
    if op.output in {'TEMPLATE', 'MAT_REPLACE', 'PRESERVE'}:
        if not op.template_file:
            raise ValueError("Choose the original BCH, BS, PB, PK, MM or raw motion pack")
        src = Path(bpy.path.abspath(op.template_file))
        if dst.resolve() == src.resolve() or (dst.exists() and dst.samefile(src)):
            raise ValueError("Choose a different output path to preserve the original file")
        if src.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("Choose an extracted asset of at most 128 MiB")
        template = src.read_bytes()
        if op.output == 'TEMPLATE':
            slots.inspect(template, op.motion_slot)
    warnings = set()
    if op.output == 'PRESERVE':
        from . import preserve
        count, data = preserve.patch(template, _selection(context, op)[0])
        op.report({'INFO'}, f"Kept original model data and updated {count} bind positions")
        scene = None
    else:
        scene = collect(context, op, warnings)
        data = build(scene, op, warnings, template)
    temp = None
    try:
        with NamedTemporaryFile(dir=dst.parent, delete=False) as out:
            temp = out.name
            out.write(data)
        os.replace(temp, dst)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)
    for warning in sorted(warnings):
        op.report({'WARNING'}, warning)
    if scene is None:
        op.report({'INFO'}, f"Saved {dst.name} · {len(data):,} bytes")
        return
    total = sum(len(m.indices) // 3 for m in scene.meshes)
    op.report({'INFO'}, f"Exported {dst.name} · {total} triangles · {len(scene.textures)} textures · "
              f"{len(scene.clips)} skeletal · {len(scene.material_clips)} material · {len(data):,} bytes")
