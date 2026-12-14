# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ORAS model, texture and motion operators registered by Blender's bl_operators package."""

from functools import lru_cache
from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ExportHelper, ImportHelper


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
            ('ANIMATIONS', "BCH • Skeletal Animations", "Named H3D quaternion animation tracks"),
            None,
            ('TEMPLATE', "ORAS • Replace Motion Slots", "Update a copy of a BCH, BS, PB, PK, MM or GF1 file"),
            ('GF1', "GF1 • New Motion Pack", "New Gen 6 skeleton and indexed clips without game-specific companions"),
            ('MM', "MM • Field Model & Motions", "New two-section MoveModel with BCH and GF1"),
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
        if self.output == 'TEMPLATE':
            suffix = Path(self.template_file).suffix.lower()
            return suffix if suffix in {'.pb', '.pk', '.mm', '.bs', '.gf1', '.bch'} else '.bin'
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
        if self.output not in {'TEXTURES', 'PT'}:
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
        if self.output in {'COMBINED', 'ANIMATIONS', 'TEMPLATE', 'GF1', 'MM'}:
            box = layout.box()
            box.label(text="Skeletal Animation • 30 fps", icon='ACTION')
            box.prop(self, "animation_source")
            if self.animation_source == 'ALL':
                box.prop(self, "action_filter")
                if self.output == 'TEMPLATE':
                    box.label(text="Replaces consecutive slots in name order", icon='INFO')
            if self.animation_source == 'NONE':
                if self.output != 'COMBINED':
                    box.label(text="Choose a motion source", icon='ERROR')
            elif self.output in {'COMBINED', 'ANIMATIONS'}:
                if self.animation_source != 'ALL':
                    box.prop(self, "clip_name")
                box.prop(self, "loop")
            else:
                box.label(text="Playback is controlled by the game")
        if self.output in {'PC', 'PT', 'MM', 'GF1'}:
            layout.label(text="New pack without original companion data", icon='INFO')

    def execute(self, context):
        from .export import save
        try:
            save(context, self)
        except (ValueError, OSError, RuntimeError, OverflowError) as exc:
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
        layout.prop(self, "import_textures")
        layout.prop(self, "import_animations")
        if self.import_animations:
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


classes = (WM_OT_oras_bch_import, WM_OT_oras_bch_export)


def menu_import(self, _context):
    self.layout.operator("wm.oras_bch_import", text="Nintendo 3DS ORAS (.bch/.bin/.pc/.pt/...)")


def menu_export(self, _context):
    self.layout.operator("wm.oras_bch_export", text="Nintendo 3DS ORAS (.bch)").output = 'COMBINED'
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
