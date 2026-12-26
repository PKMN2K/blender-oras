# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ORAS model, texture and motion operators registered by Blender's bl_operators package."""

from functools import lru_cache
from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement, Panel
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import font_sheet, smd_ops, lighting_ops
from .material_anim import LABEL, TEXTURES
from .ultra_player import WM_OT_oras_ultra_player
from .ultra_ops import WM_OT_oras_ultra_assets


@lru_cache(maxsize=16)
def _preview(path, mtime_ns, slot):
    from .slots import inspect
    if path.stat().st_size > 128 * 1024 * 1024:
        return ("Large file", "Checked on export")
    return inspect(path.read_bytes(), slot)


class WM_OT_oras_bch_export(Operator, ExportHelper):
    """Export a Nintendo 3DS H3D asset or a Pokémon Gen 6 skeletal motion pack"""

    bl_idname = "wm.oras_bch_export"
    bl_label = "Export ORAS Asset"
    bl_options = {'PRESET'}

    filter_glob: StringProperty(default="*.bch;*.bin;*.bs;*.pb;*.pk;*.mm;*.pc;*.pt;*.gf1", options={'HIDDEN'})
    output: EnumProperty(
        name="Output", default='COMBINED',
        items=(
            ('COMBINED', "BCH • Model, Textures & Actions", "Single H3D version 33 resource"),
            ('MODEL', "BCH • Model Only", "Keep references to separately exported textures"),
            ('TEXTURES', "BCH • Textures Only", "All used base color textures"),
            ('ANIMATIONS', "BCH • Animations", "Skeletal and optional material tracks"),
            ('MATERIAL', "BCH • Material Animations", "Facial atlas, texture swaps, colors and UVs"),
            ('MAT_REPLACE', "ORAS • Replace Material Slots", "Edit material tracks in a BCH, BS, PB, PK or MM copy"),
            ('PRESERVE', "ORAS • Keep Original Shaders", "Update only bind positions in a model copy"),
            None,
            ('TEMPLATE', "ORAS • Replace Motion Slots", "Update a copy of a BCH, BS, PB, PK, MM or GF1 file"),
            ('GF1', "GF1 • New Motion Pack", "New Gen 6 skeleton and indexed clips without game-specific companions"),
            ('MM', "MM • Field Model & Motions", "BCH model, GF1 and optional material animations"),
            ('PC', "PC • Model", "One BCH model inside a PC container"),
            ('PT', "PT • Textures", "One BCH texture resource inside a PT container"),
        ),
        options={'SKIP_SAVE'},
    )
    use_selection: BoolProperty(name="Selected Objects", default=True,
                                description="Export selected meshes, or select an armature for its bound meshes")
    global_scale: FloatProperty(name="Scale", default=1, min=0.0001, max=10000, precision=4,
                                description="Scale positions and bone translations into game units")
    model_name: StringProperty(name="Model Name", description="Leave empty to use the first bone or mesh name")
    apply_modifiers: BoolProperty(name="Apply Static Modifiers", default=True,
                                  description="Skinned meshes always use their original bind geometry")
    cutout: BoolProperty(name="Alpha Cutout", default=True, description="Discard texels below half opacity")
    shader: EnumProperty(name="Shader", items=(
        ('SOURCE', "Imported Settings", "Keep imported shader references and UV transforms. New materials use 0@PokePack"),
        ('0@PokePack', "Pokémon • PokePack", "0@PokePack"),
        ('0@BattleChar', "Trainer • BattleChar", "0@BattleChar"),
        ('0@DefaultShader', "Standard H3D", "0@DefaultShader"),
        ('CUSTOM', "Custom Reference", "Use the shader index and name from a specific target asset"),
    ))
    custom_shader: StringProperty(name="Reference", default="0@PokePack")
    texture_format: EnumProperty(name="Texture Format", items=(
        ('RGBA8', "RGBA8", "32-bit color with alpha"),
        ('RGB8', "RGB8", "24-bit color"),
        ('RGBA5551', "RGBA5551", "16-bit with binary alpha"),
        ('RGB565', "RGB565", "16-bit opaque color"),
        ('RGBA4', "RGBA4", "16-bit with 4-bit alpha"),
        ('ETC1', "ETC1", "4 bits per pixel, lossy, no alpha"),
        ('ETC1A4', "ETC1A4", "8 bits per pixel, lossy with 4-bit alpha"),
    ))
    resize: BoolProperty(name="Resize to Powers of Two", default=False,
                         description="Resample each side to the next supported size, clamped to 8–1024")
    include_materials: BoolProperty(name="Material Animations", default=True)
    eye_atlas: BoolProperty(name="Convert Expression Keys", default=True,
                            description="Read the rig's Expression property as a zero-based cell number")
    face_material: StringProperty(name="Face Material", description="Exported material name, empty detects Eyes")
    atlas_columns: IntProperty(name="Columns", default=4, min=1, max=256)
    atlas_rows: IntProperty(name="Rows", default=2, min=1, max=256)
    animation_source: EnumProperty(name="Motion", default='ACTIVE', items=(
        ('ACTIVE', "Active Action", "Use the current armature Action and its own frame range"),
        ('ALL', "All Matching Actions", "Use compatible bone Actions in alphabetical order"),
        ('SCENE', "Scene Timeline", "Bake the evaluated scene frame range including NLA"),
        ('NONE', "No Animation", "Skip animation in combined BCH output"),
    ))
    action_filter: StringProperty(name="Name Contains", description="Optional case-insensitive Action filter")
    clip_name: StringProperty(name="Clip Name", description="Name of a single BCH clip, defaults to Action name")
    loop: EnumProperty(name="Loop", items=(
        ('AUTO', "Use Action Cyclic Flag", "Follow each Action's Cyclic setting"),
        ('LOOP', "Always", "Loop BCH clips"), ('ONCE', "Never", "Play BCH clips once"),
    ))
    template_file: StringProperty(name="Original Pack", subtype='FILE_PATH', options={'SKIP_SAVE'},
                                  description="Extracted, decompressed BCH, BS, PB, PK, MM or GF1 file")
    motion_slot: IntProperty(name="First Motion Slot", min=1, max=65534, default=1,
                             description="1-based slot number in the original motion table")
    fit_duration: BoolProperty(name="Match Original Duration", default=True,
                               description="Resample to preserve the original slot's timing and companion tracks")

    @property
    def filename_ext(self):
        if self.output in {'TEMPLATE', 'MAT_REPLACE', 'PRESERVE'}:
            suffix = Path(self.template_file).suffix.lower()
            return suffix if suffix in {'.pb', '.pk', '.mm', '.bs', '.gf1', '.bch', '.pc'} else '.bin'
        return {'PC': '.pc', 'PT': '.pt', 'MM': '.mm', 'GF1': '.gf1'}.get(self.output, '.bch')

    @classmethod
    def poll(cls, context):
        return context.mode in {'OBJECT', 'POSE'}

    def draw(self, _context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "output")
        layout.prop(self, "use_selection")
        if self.output == 'PRESERVE':
            layout.prop(self, 'template_file', text='Original Model')
            layout.label(text='Only bind positions will change', icon='INFO')
            layout.label(text='Keep topology intact. Save a copy')
            return
        if self.output == 'MAT_REPLACE':
            box = layout.box()
            box.prop(self, 'template_file', text='Original Pack')
            box.prop(self, 'motion_slot', text='First Material Slot')
            box.prop(self, 'fit_duration')
        if self.output == 'TEMPLATE':
            box = layout.box()
            box.label(text="Original BCH, BS, PB, PK, MM or GF1", icon='FILE_FOLDER')
            box.prop(self, "template_file", text="")
            box.prop(self, "motion_slot")
            if self.template_file:
                try:
                    path = Path(bpy.path.abspath(self.template_file))
                    for line in _preview(path, path.stat().st_mtime_ns, self.motion_slot):
                        box.label(text=line, icon='INFO')
                except (OSError, ValueError) as exc:
                    box.label(text=str(exc), icon='ERROR')
            box.prop(self, "fit_duration")
            box.label(text="Choose a new destination file")
        if self.output not in {'TEXTURES', 'PT', 'MATERIAL', 'MAT_REPLACE'}:
            layout.prop(self, "global_scale")
        if self.output in {'COMBINED', 'MODEL', 'PC', 'MM'}:
            box = layout.box()
            box.label(text="Model", icon='MESH_DATA')
            box.prop(self, "model_name")
            box.prop(self, "shader")
            if self.shader == 'CUSTOM':
                box.prop(self, "custom_shader")
            box.prop(self, "apply_modifiers")
            box.prop(self, "cutout")
        if self.output in {'COMBINED', 'TEXTURES', 'PT', 'MM'}:
            box = layout.box()
            box.label(text="Base Color Textures", icon='IMAGE_DATA')
            box.prop(self, "texture_format")
            box.prop(self, "resize")
        if self.output in {'COMBINED', 'ANIMATIONS', 'TEMPLATE', 'GF1', 'MM', 'MATERIAL', 'MAT_REPLACE'}:
            box = layout.box()
            box.label(text="Animation • 30 fps", icon='ACTION')
            box.prop(self, "animation_source")
            if self.animation_source == 'ALL':
                box.prop(self, "action_filter")
                if self.output == 'TEMPLATE':
                    box.label(text="Replaces consecutive slots in name order", icon='INFO')
            if self.animation_source == 'NONE':
                if self.output != 'COMBINED':
                    box.label(text="Choose a motion source", icon='ERROR')
            elif self.output in {'COMBINED', 'ANIMATIONS', 'MATERIAL'}:
                if self.animation_source != 'ALL':
                    box.prop(self, "clip_name")
                box.prop(self, "loop")
            else:
                box.label(text="Playback is controlled by the game")
        if self.output in {'COMBINED', 'ANIMATIONS', 'MATERIAL', 'MAT_REPLACE', 'MM'}:
            if self.animation_source not in {'SCENE', 'NONE'}:
                box = layout.box()
                only = self.output in {'MATERIAL', 'MAT_REPLACE'}
                if not only:
                    box.prop(self, 'include_materials')
                if only or self.include_materials:
                    box.prop(self, 'eye_atlas')
                    if self.eye_atlas:
                        box.prop(self, 'face_material')
                        box.prop(self, 'atlas_columns')
                        box.prop(self, 'atlas_rows')
            elif self.animation_source == 'SCENE':
                layout.label(text='Material tracks require Actions', icon='INFO')
        if self.output in {'PC', 'PT', 'MM', 'GF1'}:
            layout.label(text="New pack without original companion data", icon='INFO')

    def execute(self, context):
        from .export import save
        try:
            save(context, self)
        except (ValueError, OSError, RuntimeError, OverflowError, IndexError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class WM_OT_oras_bch_import(Operator, ImportHelper):
    """Select one ORAS model and its companion files together, or add textures and Actions to the selected rig"""

    bl_idname = "wm.oras_bch_import"
    bl_label = "Import ORAS Assets"
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filter_glob: StringProperty(default="*.bch;*.bin;*.pc;*.pt;*.mm;*.gf1;*.pb;*.pk;*.bs;*.cm;*.ad;*.gr;*.bg",
                                options={'HIDDEN'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    import_models: BoolProperty(name="Models and Armatures", default=True)
    import_textures: BoolProperty(name="Pack Textures", default=True,
                                 description="Embed the images in the Blender scene and match texture names")
    import_shadows: BoolProperty(name="Include Shadow Models", default=False,
                                description="Import separate shadow models as hidden objects")
    preview: BoolProperty(name="Preview PICA Combiners", default=True,
                          description="Preview texture stages with editable Blender nodes")
    retail_lighting: BoolProperty(name="Omega Ruby Lighting", default=True,
                                  description="Apply material light tables and display-byte combiners to recognized ORAS shaders")
    retail_display: BoolProperty(name="Use Standard sRGB Display", default=True,
                                 description="Switch this scene to Standard sRGB. Restore previous settings from the ORAS panel")
    import_materials: BoolProperty(name="Facial and Material Actions", default=True)
    import_animations: BoolProperty(name="Skeletal Actions", default=True)
    motion_slot: IntProperty(name="Motion Slot", min=0, max=65534, default=0,
                             description="0 imports all occupied slots. Slot numbering starts at 1")
    set_fps: BoolProperty(name="Set Scene to 30 fps", default=True,
                          description="Otherwise rescale key times to match the current scene frame rate")
    global_scale: FloatProperty(name="Scale", min=0.0001, max=10000, default=1, precision=4)

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def draw(self, _context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.label(text="Select the model and companion files together", icon='INFO')
        layout.prop(self, "import_models")
        if self.import_models:
            layout.prop(self, "import_shadows")
            layout.prop(self, "preview")
            if self.preview:
                layout.prop(self, "retail_lighting")
                if self.retail_lighting:
                    layout.prop(self, "retail_display")
        layout.prop(self, "import_textures")
        layout.prop(self, "import_animations")
        layout.prop(self, "import_materials")
        if self.import_animations or self.import_materials:
            layout.prop(self, "motion_slot")
            layout.label(text="0 imports all occupied slots")
            layout.prop(self, "set_fps")
        layout.prop(self, "global_scale")

    def execute(self, context):
        from .import_scene import load
        try:
            load(context, self)
        except (ValueError, OSError, RuntimeError, OverflowError, IndexError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class WM_OT_oras_add_track(Operator):
    """Create an animatable rig property for the active material and key it at the current frame"""

    bl_idname = "wm.oras_add_track"
    bl_label = "Add ORAS Material Track"
    bl_options = {'REGISTER', 'UNDO'}

    target: EnumProperty(name="Channel", default="21",
                         items=[(str(i), LABEL[i], "") for i in sorted(LABEL)])
    images: StringProperty(name="Image Names", description="Comma-separated Blender image names in index order")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and obj.type == 'MESH' and obj.active_material and obj.find_armature())

    def invoke(self, context, _event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, _context):
        self.layout.prop(self, 'target')
        if int(self.target) in TEXTURES:
            self.layout.prop(self, 'images')

    def execute(self, context):
        from . import material_action, shader
        from .export import _label, _material_source
        obj = context.active_object
        mat, rig = obj.active_material, obj.find_armature()
        target = int(self.target)
        try:
            names = []
            if target in TEXTURES:
                for item in self.images.split(','):
                    image = bpy.data.images.get(item.strip())
                    if not image:
                        raise ValueError("Enter existing Blender image names separated by commas")
                    name = image.get('oras_name') or _label(Path(image.name).stem)
                    if name in names:
                        raise ValueError("Use distinct texture names")
                    image['oras_name'] = name
                    names.append(name)
            if 'oras_name' not in mat:
                node, _ = _material_source(mat)
                if not node:
                    raise ValueError("Connect an image texture to the material's Base Color first")
                mat['oras_name'] = _label(mat.name)
                node['oras_unit'] = 0
                node['oras_name'] = node.image.get('oras_name') or _label(Path(node.image.name).stem)
            unit = (target - 13) // 2 if target in TEXTURES else (target - 19) // 3
            if unit >= 0 and not any(n.get('oras_unit') == unit for n in mat.node_tree.nodes):
                raise ValueError(f"This material has no texture sampler {unit}")
            key, _ = material_action.register(rig, mat, target, names)
            rig.keyframe_insert(data_path=material_action.path(key), group="ORAS Materials")
            if target in TEXTURES:
                for curve in rig.animation_data.action.fcurves:
                    if curve.data_path == material_action.path(key):
                        for point in curve.keyframe_points:
                            point.interpolation = 'CONSTANT'
            warnings = set()
            shader.build(mat, rig, warnings)
            for warning in sorted(warnings):
                self.report({'WARNING'}, warning)
            self.report({'INFO'}, f"Keyed {key} on {rig.name}")
        except (ValueError, TypeError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class VIEW3D_PT_oras_materials(Panel):
    bl_label = "Material Animation"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'ORAS'

    @classmethod
    def poll(cls, context):
        return context.object and context.object.type in {'MESH', 'ARMATURE'}

    def draw(self, context):
        from . import material_action
        layout = self.layout
        obj = context.object
        rig = obj if obj.type == 'ARMATURE' else obj.find_armature()
        if not rig:
            layout.label(text="Select a rig or skinned mesh", icon='INFO')
            return
        mat = obj.active_material if obj.type == 'MESH' else None
        if mat:
            layout.label(text=mat.name, icon='MATERIAL')
            layout.operator("wm.oras_add_track", text="Add ORAS Material Track", icon='ADD')
        else:
            layout.label(text="Select a mesh to add a track", icon='INFO')
        if 'Expression' in rig:
            layout.prop(rig, '["Expression"]', text='Expression')
        seen = set()
        for key, (name, channel, images) in material_action.properties(rig).items():
            if key not in rig or (mat and mat.get('oras_name', mat.name) != name):
                continue
            if name not in seen:
                if not mat:
                    layout.label(text=name, icon='MATERIAL')
                seen.add(name)
            layout.prop(rig, material_action.path(key), text=LABEL[channel])
            if images:
                index = int(rig[key][0])
                label = images[index] if 0 <= index < len(images) else "Invalid texture index"
                layout.label(text=f"{index}  {label}", icon='IMAGE_DATA')
        if seen:
            layout.label(text="Press I over a value to key it")
        layout.operator("wm.oras_bch_export", text="Export Material BCH", icon='EXPORT').output = 'MATERIAL'


classes = (WM_OT_oras_bch_import, WM_OT_oras_ultra_assets, WM_OT_oras_ultra_player, WM_OT_oras_bch_export,
           WM_OT_oras_add_track, VIEW3D_PT_oras_materials) + smd_ops.classes + font_sheet.classes + lighting_ops.classes


def menu_import(self, _context):
    self.layout.operator("wm.oras_bch_import", text="Nintendo 3DS ORAS (.bch/.bin/.pc/.pt/...)")
    self.layout.operator("wm.oras_ultra_assets", text="Ultra Sun Assets (.3ds / RomFS / GFL2)")
    self.layout.operator("wm.oras_ultra_player", text="Ultra Sun Player (.3ds / RomFS)")
    self.layout.operator("wm.oras_smd_import", text="Valve StudioMDL Data (.smd)")


def menu_export(self, _context):
    self.layout.operator("wm.oras_font_export", text="Grease Pencil Font (.ttf)")
    self.layout.operator("wm.oras_bch_export", text="Nintendo 3DS ORAS (.bch)").output = 'COMBINED'
    self.layout.operator("wm.oras_bch_export", text="ORAS Material Animation (.bch)").output = 'MATERIAL'
    self.layout.operator("wm.oras_bch_export", text="ORAS Keep Original Shaders").output = 'PRESERVE'
    self.layout.operator("wm.oras_bch_export", text="ORAS Replace Motion (.bch/.bs/.pb/.pk/.mm)").output = 'TEMPLATE'


# The optional extension uses these entry points. The Blender fork registers
# classes via bl_operators and calls both menus from space_topbar.
def register():
    if getattr(bpy.types, "WM_OT_oras_bch_export", None):
        raise RuntimeError("ORAS export is already built into this Blender installation")
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
