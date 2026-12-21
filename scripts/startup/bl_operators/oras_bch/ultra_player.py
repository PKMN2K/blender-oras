# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Assemble the matching Ultra Sun player outfit and base animation bank."""

from dataclasses import replace
from pathlib import Path
from struct import error as StructError

import numpy as np

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper


# GARC offsets from the base and zero-based CM indices for the US outfit.
PARTS = ((2, 0, 'face'), (3, 12, 'hair'), (5, 4, 'bag'), (6, 0, 'ring'),
         (7, 18, 'shorts'), (8, 21, 'hat'), (9, 4, 'legs'), (10, 15, 'shoes'), (12, 34, 'top'))


FEMALE_PARTS = ((14, 0, 'face'), (15, 44, 'hair'), (18, 5, 'bag'), (19, 0, 'ring'),
                (20, 18, 'shorts'), (21, 22, 'hat'), (22, 0, 'legs'), (23, 17, 'shoes'),
                (25, 31, 'top'))


def _bind(bones, joints):
    # Several hats, skirts and hairstyles have a short local skeleton under
    # Head_attach or Waist_attach. Mesh vertices use this local space too.
    indices = {bone.name: i for i, bone in enumerate(bones)}
    mapped = []
    for joint in joints:
        name = joint.name.removesuffix('_attach')
        if name not in indices:
            if joint.parent < 0:
                raise ValueError(f"Unresolved outfit attachment {joint.name}")
            indices[name] = len(bones)
            bones.append(replace(joint, parent=mapped[joint.parent]))
        mapped.append(indices[name])
    return mapped


def _mount(bones, joints, mapping):
    if not joints or not joints[0].name.endswith('_attach'):
        return None
    from .import_model import rest_matrices, TO_BLENDER
    world = rest_matrices(bones, 1.0)
    return np.asarray(TO_BLENDER.inverted() @ world[mapping[0]], dtype=np.float32)


def _assemble(read, op, player=None):
    from . import read_assets, ultra_model as gf, ultra_motion
    field = op.variant == 'FIELD'
    base = 200 if field else 174
    if player is None:
        player = int(getattr(op, 'player', 'MALE') == 'FEMALE')
    parts = gf.members(read(base, player))
    name, offset, _ = gf.package(parts[0])
    if name.removesuffix('_fi') != f'p{player + 1}_base':
        raise ValueError("Mismatched Ultra Sun player base")
    bones, _ = gf.model(parts[0], offset)
    model = read_assets.Model(name, bones, [], [])
    palette = gf.members(read(base + (13 if player else 1), 0))
    loaded, layers, origins = {}, {}, []
    colors = {1: op.skin, 3: op.hair_color, 4: op.eyes, 5: op.hair_color}

    shared = {}
    for delta, index, part in (FEMALE_PARTS if player else PARTS):
        if part in ('hat', 'bag', 'ring') and not getattr(op, part):
            continue
        if part in ('hair', 'face') and not op.hat:
            index += 1
        blocks = gf.members(read(base + delta, index))
        data = blocks[0]
        part_name, at, textures = gf.package(data)
        joints, sections = gf.model(data, at)
        mapping = _bind(bones, joints)
        mount = _mount(bones, joints, mapping)
        materials = {}
        for tag, section in sections:
            if tag == b'material':
                mat, image = gf.material_names(section)
                if mat.endswith('fes_akashi'):
                    continue
                if (mat, image) in shared:  # The ankles and legs use the same skin material.
                    materials[mat] = shared[mat, image]
                    continue
                if image not in textures or mat in layers:
                    raise ValueError(f"Missing or ambiguous texture for {mat}")
                shared[mat, image] = materials[mat] = len(model.materials)
                model.materials.append(read_assets.Material(
                    mat, (image, '', ''), '0@BattleChar', (2, 2) * 3, (0, 1, 1, 0, 0, 0) * 3, False))
                loaded[image] = gf.texture(data, textures[image])
                layers[mat] = []
                stem = image.removesuffix('_on').removesuffix('_off')
                for block in blocks[1:]:
                    if block[:4] != b'\x13\x12\x04\x15':
                        continue
                    mask = block[40:104].split(b'\0')[0].decode('ascii').removesuffix('.tga')
                    code = mask[-2:]
                    if mask[:-4] != stem or not code.isdigit() or int(code) not in colors:
                        continue
                    row = int(code)
                    start = colors[row] * 4
                    rgb = palette[row - 1][start:start + 3]
                    if len(rgb) != 3:
                        raise ValueError("Incomplete player palette")
                    loaded[mask] = gf.texture(block)
                    layers[mat].append((mask, rgb))
            elif tag == b'mesh':
                mesh_name = section[4:68].split(b'\0')[0]
                if b'bag_charm' in mesh_name or (op.hat and b'nohat' in mesh_name):
                    continue
                for mesh in gf.batches(section, materials, len(joints)):
                    mesh.parts = [(faces, tuple(mapping[i] for i in palette_ids), kind)
                                  for faces, palette_ids, kind in mesh.parts]
                    if mount is not None:
                        attrs = mesh.attributes
                        attrs[0] = attrs[0] @ mount[:3, :3].T + mount[:3, 3]
                        if 1 in attrs:
                            attrs[1][:, :3] = attrs[1][:, :3] @ mount[:3, :3].T
                    model.meshes.append(mesh)
                    origins.append((part, base + delta, index))
    if not model.meshes:
        raise ValueError("The selected player has no visible parts")
    label = 'Overworld' if field else 'Battle'
    idle = 1 if field else 5
    actions = []
    if op.motion != 'NONE':
        slot = {'IDLE': idle, 'SLOT': op.slot, 'ALL': 0}[op.motion]
        actions = list(ultra_motion.clips(parts[1], label, slot, op.root_motion))
        actions.sort(key=lambda a: a.slot != idle)
    return model, loaded, layers, origins, actions


def _shade(material, images, tints):
    """Keep the base sampler, 8-bit masks and palette multipliers independently editable."""
    tree = material.node_tree
    base = tree.nodes['ORAS Texture 0']
    base.location = (-850, 550)
    color = base.outputs['Color']
    for i, (key, rgb) in enumerate(tints):
        mask = tree.nodes.new('ShaderNodeTexImage')
        mask.label = key
        mask.image = images[key]
        mask.location = (-850 + 220 * i, -20 - i * 200)
        mix = tree.nodes.new('ShaderNodeMixRGB')
        mix.blend_type = 'MULTIPLY'
        mix.label = {'01': 'Skin', '03': 'Hair', '04': 'Eyes', '05': 'Brows'}[key[-2:]]
        mix.location = (-520 + 220 * i, 300 - i * 100)
        srgb = [c / 255 for c in rgb]
        mix.inputs[2].default_value = tuple(
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb) + (1,)
        tree.links.new(mask.outputs['Alpha'], mix.inputs[0])
        tree.links.new(color, mix.inputs[1])
        color = mix.outputs[0]
    shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.location = (260, 350)
    shader.inputs['Specular IOR Level'].default_value = 0
    tree.links.new(color, shader.inputs['Base Color'])
    # A mostly unlit preview keeps the original painted shadows readable.
    emission = tree.nodes.new('ShaderNodeEmission')
    emission.location = (260, 560)
    tree.links.new(color, emission.inputs['Color'])
    mix = tree.nodes.new('ShaderNodeMixShader')
    mix.location = (630, 400)
    mix.inputs[0].default_value = 0.72
    tree.links.new(shader.outputs[0], mix.inputs[1])
    tree.links.new(emission.outputs[0], mix.inputs[2])
    output = next(n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL')
    output.location = (860, 400)
    surface = mix.outputs[0]
    if material.get('oras_cutout'):
        for link in list(shader.inputs['Alpha'].links):
            tree.links.remove(link)
        transparent = tree.nodes.new('ShaderNodeBsdfTransparent')
        transparent.location = (630, 600)
        masked = tree.nodes.new('ShaderNodeMixShader')
        masked.location = (860, 400)
        output.location = (1080, 400)
        tree.links.new(base.outputs['Alpha'], masked.inputs[0])
        tree.links.new(transparent.outputs[0], masked.inputs[1])
        tree.links.new(surface, masked.inputs[2])
        surface = masked.outputs[0]
    tree.links.new(surface, output.inputs['Surface'])
    tree.nodes.active = base


def load(context, op):
    from . import import_model, import_motion, import_scene, ultra_archive
    with ultra_archive.source(Path(bpy.path.abspath(op.filepath))) as read:
        model, textures, layers, origins, clips = _assemble(read, op)
    before = set(import_scene._ids())
    selected, active = list(context.selected_objects), context.view_layer.objects.active
    scene = context.scene
    saved = (scene.frame_start, scene.frame_end, scene.frame_current,
             scene.render.fps, scene.render.fps_base)
    actions = []
    try:
        for obj in selected:
            obj.select_set(False)
        images = import_model.images(textures)
        rig, meshes = import_model.build(context, model, images, set(), op.global_scale)
        rig['ultra_variant'] = op.variant
        rig['ultra_source'] = 'a/2/0/0' if op.variant == 'FIELD' else 'a/1/7/4'
        for obj, (part, archive, entry) in zip(meshes, origins):
            obj['ultra_part'] = part
            obj['ultra_source'] = f'a/{archive // 100}/{archive // 10 % 10}/{archive % 10} [{entry}]'
        for mat in {obj.active_material for obj in meshes}:
            _shade(mat, images, layers[mat['oras_name']])
        fps = 30 if op.set_fps else scene.render.fps / scene.render.fps_base
        for clip in clips:
            action = import_motion.action(clip, rig, op.global_scale, fps)
            action['oras_format'] = 'GFL2'
            action['ultra_variant'] = op.variant
            action['ultra_root_motion'] = op.root_motion
            actions.append(action)
        if actions:
            if op.set_fps:
                scene.render.fps, scene.render.fps_base = 30, 1
            import_motion.activate(context, rig, actions[0])
        context.view_layer.objects.active = rig
        rig.select_set(True)
    except Exception:
        if context.mode == 'EDIT_ARMATURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        created = set(import_scene._ids()) - before
        if created:
            bpy.data.batch_remove(ids=list(created))
        scene.frame_start, scene.frame_end, frame, scene.render.fps, scene.render.fps_base = saved
        scene.frame_set(frame)
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active
        raise
    op.report({'INFO'}, f"{model.name} • {len(meshes)} meshes, {len(model.bones)} bones, {len(actions)} Actions")


class WM_OT_oras_ultra_player(Operator, ImportHelper):
    """Read the player's outfit, rig and base motions from a plain Ultra Sun image or extracted RomFS"""

    bl_idname = "wm.oras_ultra_player"
    bl_label = "Import Ultra Sun Player"
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filter_glob: StringProperty(default="*.3ds;4;0", options={'HIDDEN'})
    player: EnumProperty(name="Player", items=(
        ('MALE', "Male", "First player rig"), ('FEMALE', "Female", "Second player rig")))
    variant: EnumProperty(name="Model", items=(
        ('BATTLE', "Battle", "Detailed face and hands"),
        ('FIELD', "Overworld", "Simplified player and field motions")))
    hat: BoolProperty(name="Hat", default=True)
    bag: BoolProperty(name="Backpack", default=True)
    ring: BoolProperty(name="Z-Power Ring", default=True)
    skin: IntProperty(name="Skin Palette", min=1, max=4, default=2)
    hair_color: IntProperty(name="Hair Palette", min=1, max=9, default=1)
    eyes: IntProperty(name="Eye Palette", min=1, max=9, default=9)
    motion: EnumProperty(name="Base Motions", items=(
        ('IDLE', "Idle", "Load the looping idle for this rig"),
        ('ALL', "All Slots", "Create Actions for every occupied skeletal slot in the base bank"),
        ('SLOT', "One Slot", "Preserve one-based numbering, including empty slots"),
        ('NONE', "Rest Pose", "Import the model without Actions")))
    slot: IntProperty(name="Slot", min=1, max=512, default=1)
    root_motion: BoolProperty(name="Apply Travel to Origin", default=False,
                              description="Apply the separate movement channel to the Origin bone")
    set_fps: BoolProperty(name="Set Scene to 30 fps", default=True)
    global_scale: FloatProperty(name="Scale", min=0.0001, max=10000, default=1, precision=4)

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def draw(self, _context):
        ui = self.layout
        ui.use_property_split = True
        ui.use_property_decorate = False
        ui.label(text="Plain .3ds or extracted RomFS", icon='INFO')
        ui.label(text="Choose a/1/7/4 or a/2/0/0")
        for key in ('player', 'variant', 'hat', 'bag', 'ring', 'skin', 'hair_color', 'eyes', 'motion'):
            ui.prop(self, key)
        if self.motion == 'SLOT':
            ui.prop(self, 'slot')
        if self.motion != 'NONE':
            if self.variant == 'FIELD':
                ui.prop(self, 'root_motion')
            ui.prop(self, 'set_fps')
        ui.prop(self, 'global_scale')

    def execute(self, context):
        try:
            load(context, self)
        except (OSError, ValueError, RuntimeError, IndexError, OverflowError, StructError, TypeError) as exc:
            self.report({'ERROR'}, f"Ultra Sun player import failed. {exc}")
            return {'CANCELLED'}
        return {'FINISHED'}
