# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""File menu and viewport drop entry points shared by the fork and extension."""

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper


class WM_OT_oras_smd_import(Operator, ImportHelper):
    """Import a StudioMDL reference, matching parts and skeletal animation files together or in stages"""

    bl_idname = "wm.oras_smd_import"
    bl_label = "Import StudioMDL Data"
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filename_ext = ".smd"
    filter_glob: StringProperty(default="*.smd", options={'HIDDEN'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    target: EnumProperty(name="Armature", items=(
        ('AUTO', "Automatic", "New rig for a model. Animation files use the selected rig if available"),
        ('NEW', "Create New", "Use the reference or the first animation pose as rest pose"),
        ('SELECTED', "Use Selected", "Require the selected rig or skinned mesh and check the bone hierarchy"),
    ))
    up_axis: EnumProperty(name="Orientation", items=(
        ('AUTO', "Automatic", "Use the rig or recognize common Pokémon names. Other models use Z up"),
        ('Y', "3DS / SPICA / Ohana3DS • Y Up", "Convert Y-up data to Blender's Z-up space"),
        ('Z', "Valve / Source • Z Up", "Keep the original axes"),
    ))
    uv_origin: EnumProperty(name="UV Origin", items=(
        ('AUTO', "Match Orientation", "Flip V for Y-up data. Keep V for Z-up data"),
        ('TOP', "Top Left", "Flip the V component of every UV layer"),
        ('BOTTOM', "Bottom Left", "Keep SMD texture coordinates unchanged"),
    ))
    global_scale: FloatProperty(name="Scale", default=1.0, min=0.0001, max=10000, precision=4,
                                description="Scale positions and bone translations. Imported rigs keep their scale")
    import_textures: BoolProperty(name="Find Textures", default=True)
    texture_directory: StringProperty(name="Texture Folder", subtype='DIR_PATH', options={'SKIP_SAVE'},
                                      description="Leave blank to search beside the SMD and in textures or materials")
    pack_textures: BoolProperty(name="Pack Images", default=True, description="Embed linked images in the .blend")
    import_animations: BoolProperty(name="Skeletal Actions", default=True)
    source_fps: IntProperty(name="Source FPS", min=1, max=240, default=30,
                            description="SMD carries frame numbers. Use the clip's original playback rate")
    set_fps: BoolProperty(name="Set Scene FPS", default=True,
                          description="For clips, set the scene rate unless another Action is already active")
    loop: BoolProperty(name="Loop Actions", default=False,
                       description="Mark new Actions as cyclic for BCH export")

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def invoke(self, context, event):
        if self.properties.is_property_set("filepath") or self.files:
            return context.window_manager.invoke_props_dialog(self, width=440)
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.label(text="Select matching model and animation files", icon='INFO')
        layout.prop(self, 'target')
        layout.prop(self, 'up_axis')
        layout.prop(self, 'uv_origin')
        layout.prop(self, 'global_scale')
        layout.prop(self, 'import_textures')
        if self.import_textures:
            layout.prop(self, 'texture_directory')
            layout.prop(self, 'pack_textures')
        layout.prop(self, 'import_animations')
        if self.import_animations:
            layout.prop(self, 'source_fps')
            layout.prop(self, 'set_fps')
            layout.prop(self, 'loop')

    def execute(self, context):
        from . import import_smd
        try:
            import_smd.load(context, self)
        except (OSError, RuntimeError, ValueError, OverflowError, TypeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class IO_FH_oras_smd(bpy.types.FileHandler):
    bl_idname = "IO_FH_oras_smd"
    bl_label = "StudioMDL Data"
    bl_import_operator = "wm.oras_smd_import"
    bl_file_extensions = ".smd"

    @classmethod
    def poll_drop(cls, context):
        return bool(context.area and context.area.type == 'VIEW_3D' and context.mode == 'OBJECT')


classes = (WM_OT_oras_smd_import, IO_FH_oras_smd)
