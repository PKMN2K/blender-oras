# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ORAS lighting controls for selected rigs, meshes and existing .blend files."""

from pathlib import Path
from struct import error
import json

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Operator, Panel
from bpy_extras.io_utils import ImportHelper

from . import read_assets, retail, ultra_archive


def selected(context):
    result = {}
    rigs = {o for o in context.selected_objects if o.type == 'ARMATURE'}
    for obj in context.scene.objects:
        if obj.type != 'MESH':
            continue
        rig = obj.find_armature()
        if not obj.select_get() and rig not in rigs:
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat and mat.use_nodes and mat.is_editable:
                result[mat] = (rig, obj)
    return result


def prepare(mat, obj):
    mat['oras_vertex_color'] = 'Color' in obj.data.color_attributes
    if retail.profile(mat) == 'POKEMON':
        mat['oras_rest_normal'] = 'ORAS_Rest' in obj.data.attributes
        mat['oras_bind_normal'] = (not mat['oras_rest_normal'] and
                                   'BindNormal' in obj.data.attributes and
                                   obj.data.attributes['BindNormal'].data_type == 'FLOAT_VECTOR')
        mat['oras_portrait_contact'] = (
            mat['oras_bind_normal'] and role(mat.get('oras_name', mat.name)) == 'body' and
            all(name in obj.data.attributes and obj.data.attributes[name].data_type == 'FLOAT'
                for name in ('Visibility', 'Belly')))


def materials(data):
    result = []
    for part in read_assets.parts(read_assets.decompress(data)):
        if part[:4] != b'BCH\0':
            continue
        h = read_assets.H3D(part)
        for model in h.entries(0):
            for pos in h.array(model + 0x34, 44, 4096):
                spec = h.material(pos)
                if spec.reflection:
                    result.append((h.name(model + 0x84), spec))
    return result


def role(name):
    name = name.lower()
    for word in ('eye', 'mouth', 'hair', 'face', 'head', 'tail', 'wing', 'body'):
        if word in name:
            return word
    return 'body'


def closest(mat, choices):
    name = mat.get('oras_name', mat.name)
    signature = json.loads(mat.get('oras_tev', '{}')).get('stages', ())
    highlight = next((n.get('oras_name') for n in mat.node_tree.nodes if n.get('oras_unit') == 1), '')

    def score(item):
        _, spec = item
        rows = spec.tev.get('stages', ())
        same = sum(a[:3] == b[:3] for a, b in zip(signature, rows))
        return (name == spec.name, same, bool(highlight and highlight == spec.textures[1]),
                role(name) == role(spec.name), role(spec.name) == 'body')

    return max(choices, key=score)


def portrait_shadows(targets, matches):
    """Share only the shadow curve of matching skin and facial patches on the same rig."""
    def group(mat):
        rig, obj = targets[mat]
        return rig or obj, matches[mat][0], mat.get('oras_tev')

    skin = {}
    for mat, (_, spec) in matches.items():
        name = mat.get('oras_name', mat.name).lower()
        if ('body' in name and mat.get('oras_shader') == '1@PokePack' and
                mat.get('oras_tev') and spec.reflection[0]):
            skin.setdefault(group(mat), spec.reflection[0])
    for mat in matches:
        if 'oras_portrait_shadow' in mat:
            del mat['oras_portrait_shadow']
        if (mat.get('oras_shader') == '1@PokePack' and
                role(mat.get('oras_name', mat.name)) in ('eye', 'mouth', 'face') and
                group(mat) in skin):
            mat['oras_portrait_shadow'] = json.dumps(skin[group(mat)], separators=(',', ':'))


def load_reference(path, targets, index=0):
    if path.suffix.lower() in {'.pc', '.bch', '.bin', '.mm'}:
        if path.stat().st_size > read_assets.LIMIT:
            raise ValueError("Choose a smaller lighting reference")
        choices = materials(path.read_bytes())
        return {mat: [item for item in choices if retail.FAMILIES.get(item[1].shader) == retail.profile(mat)]
                for mat in targets}
    # Existing files can lack the LUT section entirely. Only read the selected
    # families and remember the chosen donor on each substituted material.
    result, cache = {}, {}
    with ultra_archive.source(path, omega_ruby=True) as read:
        for mat, (rig, obj) in targets.items():
            family = retail.profile(mat)
            if family == 'POKEMON':
                label = ' '.join((mat.name, obj.name, rig.name if rig else '',
                                  *(n.get('oras_name', '') for n in mat.node_tree.nodes))).lower()
                known = {'pikachu': 275, 'clefairy': 419, 'lapras': 1363, 'eevee': 1379, 'mewtwo': 1523}
                match = next((i for name, i in known.items() if name in label), None)
                refs = [(8, index or match)] if index or match else [(8, 2883), (8, 2827)]
            elif family in ('TRAINER', 'FIELD'):
                refs = [(133, 20)] if family == 'TRAINER' else [(21, 172)]
            else:
                continue
            result[mat] = []
            for archive, slot in refs:
                if (archive, slot) not in cache:
                    cache[archive, slot] = materials(read(archive, slot))
                result[mat].extend(item for item in cache[archive, slot]
                                   if retail.FAMILIES.get(item[1].shader) == family)
    return result


class WM_OT_oras_light_reference(Operator, ImportHelper):
    bl_idname = 'wm.oras_light_reference'
    bl_label = 'Load Lighting Reference'
    bl_description = "Read light tables for selected ORAS materials from your own model or plain Omega Ruby image"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(default="*.3ds;*.pc;*.bch;*.bin;*.mm;[0-9]", options={'HIDDEN'})
    pokemon_slot: IntProperty(name="Pokémon model archive index", default=0, min=0, max=65535,
                              description="Use zero for automatic selection. Applies only to a ROM or RomFS")
    replace: BoolProperty(name="Replace existing tables", default=False,
                          description="Override tables already stored on the selected materials")

    def execute(self, context):
        targets = {m: v for m, v in selected(context).items() if self.replace or not m.get('oras_reflection')}
        try:
            refs = load_reference(Path(self.filepath), targets, self.pokemon_slot)
            matches = {mat: closest(mat, options) for mat, options in refs.items() if options}
        except (OSError, ValueError, IndexError, error) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if not matches:
            self.report({'WARNING'}, "No missing tables matched. Select a compatible model or enable Replace existing tables")
            return {'CANCELLED'}
        warnings = set()
        portrait_shadows(targets, matches)
        for mat, (model, spec) in matches.items():
            prepare(mat, targets[mat][1])
            retail.assign_table(mat, spec.reflection)
            if spec.rim and ('oras_rim' not in mat or mat.get('oras_borrowed_rim')):
                mat['oras_rim'] = spec.rim
                mat['oras_borrowed_rim'] = True
            elif not spec.rim and mat.get('oras_borrowed_rim'):
                del mat['oras_rim'], mat['oras_borrowed_rim']
            if not mat.get('oras_tev') and retail.profile(mat) == 'FIELD':
                mat['oras_reference_tev'] = json.dumps(spec.tev)
                mat['oras_reference_colors'] = json.dumps(spec.colors)
            mat['oras_light_reference'] = model + ' / ' + spec.name
            retail.apply(mat, targets[mat][0], warnings)
        self.report({'INFO'}, f"Applied reference tables to {len(matches)} materials")
        return {'FINISHED'}


class WM_OT_oras_lighting(Operator):
    bl_idname = 'wm.oras_lighting'
    bl_label = 'Apply Omega Ruby Lighting'
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(name="Lighting", items=[
        ('AUTO', "From ORAS shader", "Detect imported ORAS materials"),
        ('POKEMON', "Pokémon", "Use the Pokémon preview on the selection"),
        ('TRAINER', "Battle trainer", "Use battle character lighting"),
        ('FIELD', "Field character", "Use field character lighting"),
        ('PROP', "Prop", "Use the field diffuse and vertex colour preview"),
        ('REMOVE', "Restore materials", "Remove the lighting layer on the selection"),
        ('DISPLAY', "Standard sRGB", "Use a neutral display transform in this scene"),
        ('RESET', "Restore display", "Revert the scene colour settings")], default='AUTO')
    side: EnumProperty(name="Pokémon view", items=[
        ('NEAR', "Near", "Player side"), ('FAR', "Far", "Opponent side"),
        ('PORTRAIT', "Portrait", "Camera-relative key with soft highlights for inspecting custom models"),
        ('AUTO', "Automatic", "Use portrait for custom PokePack materials without native lighting tables")],
        default='AUTO')

    def execute(self, context):
        if self.mode in ('RESET', 'DISPLAY'):
            retail.display(context.scene, restore=self.mode == 'RESET')
            return {'FINISHED'}
        warnings, count = set(), 0
        for mat, (rig, obj) in selected(context).items():
            if self.mode == 'REMOVE':
                if mat.get('oras_retail'):
                    retail.clear(mat)
                    count += 1
                continue
            if self.mode == 'AUTO' and not retail.automatic(mat):
                continue
            mat['oras_retail_family'] = self.mode
            family = retail.profile(mat)
            if family == 'POKEMON':
                mat['oras_pokemon_view'] = self.side
            if family == 'POKEMON' and self.side in ('NEAR', 'FAR'):
                x, y, z = retail.SUN
                mat['oras_light_direction'] = (x, y if self.side == 'NEAR' else -y, z)
            elif 'oras_light_direction' in mat:
                del mat['oras_light_direction']
            prepare(mat, obj)
            count += int(retail.apply(mat, rig, warnings))
        if not count:
            self.report({'WARNING'}, "Select a compatible mesh or rig. Use a material family button for untagged meshes")
            return {'CANCELLED'}
        for w in sorted(warnings):
            self.report({'WARNING'}, w)
        self.report({'INFO'}, f"Updated {count} materials")
        return {'FINISHED'}


class VIEW3D_PT_oras_lighting(Panel):
    bl_label = "Omega Ruby Lighting"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'ORAS'

    def draw(self, context):
        layout = self.layout
        layout.label(text="Material Preview or Rendered", icon='SHADING_RENDERED')
        op = layout.operator('wm.oras_lighting', text="Apply to Selected ORAS Models")
        op.mode, op.side = 'AUTO', 'AUTO'
        op = layout.operator('wm.oras_lighting', text="Pokémon portrait")
        op.mode, op.side = 'POKEMON', 'PORTRAIT'
        for row in ((('POKEMON', 'Pokémon near'), ('POKEMON', 'Pokémon far')),
                    (('TRAINER', 'Battle trainer'), ('FIELD', 'Field character')),
                    (('PROP', 'Prop'), ('REMOVE', 'Restore materials'))):
            r = layout.row(align=True)
            for mode, name in row:
                op = r.operator('wm.oras_lighting', text=name)
                op.mode = mode
                op.side = 'FAR' if name.endswith('far') else 'NEAR'
        layout.operator('wm.oras_light_reference', icon='FILE_FOLDER')
        obj = context.object
        mat = obj.active_material if obj and obj.type == 'MESH' else None
        if mat and mat.get('oras_retail'):
            layout.label(text=mat['oras_light_status'], icon='MATERIAL')
            if retail.portrait(mat):
                layout.label(text="Portrait • Camera space", icon='CAMERA_DATA')
            if mat.get('oras_light_reference'):
                layout.label(text=mat['oras_light_reference'])
            key = mat.node_tree.nodes.get('ORAS Key')
            if key:
                r = layout.row(align=True)
                for port in key.inputs:
                    r.prop(port, 'default_value', text=port.name)
        r = layout.row(align=True)
        r.operator('wm.oras_lighting', text="Standard sRGB").mode = 'DISPLAY'
        r.operator('wm.oras_lighting', text="Restore display").mode = 'RESET'


classes = (WM_OT_oras_light_reference, WM_OT_oras_lighting, VIEW3D_PT_oras_lighting)
