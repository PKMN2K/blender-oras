# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""A labelled, editable XY type specimen for Blender Grease Pencil."""

import math
import os
from pathlib import Path
from statistics import median
import string
from tempfile import NamedTemporaryFile
import unicodedata

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy.types import Operator, Panel
from bpy_extras.io_utils import ExportHelper

from .font_outline import BOTTOM, TOP, outline
from .font_ttf import encode

LATIN = string.ascii_uppercase + string.ascii_lowercase + string.digits + string.punctuation
EXTRAS = "éÉ♀♂…’“”–—×★♥→←↑↓♪¥°áíóúñüöäçß¡¿"
COLS = 10
DX, DY = 1.15, 1.53


def characters(raw):
    keys = "".join(dict.fromkeys(c for c in unicodedata.normalize('NFC', raw) if not c.isspace()))
    if not keys or len(keys) > 512 or any(ord(c) >= 65535 or not c.isprintable() for c in keys):
        raise ValueError("Choose 1 to 512 printable BMP letters or symbols. Space is included automatically.")
    return keys


def origin(i):
    return (i % COLS * DX, -(i // COLS) * DY)


def _sheet(context):
    obj = context.active_object
    if obj and obj.type == 'GREASEPENCIL' and obj.get("oras_font_version") == 1:
        return obj
    return None


def _ink(obj):
    keys = obj["oras_charset"]
    cells = {}
    radii = []
    for layer in obj.data.layers:
        if layer.hide or layer.opacity <= 0:
            continue
        if len(layer.frames) > 1 or (len(layer.frames) and layer.frames[0].frame_number != 1):
            raise ValueError(f"Keep the drawing on frame 1 of {layer.name}, or hide the layer")
        if not len(layer.frames):
            continue
        matrix = layer.matrix_local
        for stroke in layer.frames[0].drawing.strokes:
            pts = []
            for pt in stroke.points:
                x, y, _ = matrix @ pt.position
                if not all(math.isfinite(a) for a in (x, y, pt.radius)):
                    raise ValueError("Check the sheet for invalid coordinates")
                pts.append((x, y, pt.radius if pt.opacity > .01 else None))
            if not any(r is not None for x, y, r in pts):
                continue
            if stroke.cyclic and len(pts) > 1:
                pts.append(pts[0])
            first = None
            line = []
            for x, y, radius in pts:
                if radius is None:
                    line = []
                    continue
                col = round((x-.5)/DX)
                row = round((.36-y)/DY)
                index = row * COLS + col
                if row < 0 or not 0 <= col < COLS or index >= len(keys):
                    raise ValueError(f"Stroke outside the sheet at X {x:.2f}, Y {y:.2f}")
                if first is None:
                    first = index
                if first != index:
                    raise ValueError(f"Stroke crosses from {keys[first]} into {keys[index]}. Separate those letters.")
                ox, oy = origin(index)
                if not line:
                    cells.setdefault(keys[index], []).append(line)
                line.append((x-ox, y-oy, radius))
                if radius > 0:
                    radii.append(radius)
    reference = median(radii) if radii else 1.0
    if obj["oras_pressure"]:
        for strokes in cells.values():
            for path in strokes:
                path[:] = [(x, y, r/reference) for x, y, r in path]
    return cells


def font_bytes(obj):
    shapes = {}
    for key, paths in _ink(obj).items():
        try:
            shapes[key] = outline(paths, obj["oras_weight"], obj["oras_pressure"])
        except ValueError as exc:
            raise ValueError(f"Cell {key} (U+{ord(key):04X}): {exc}") from exc
    data = encode(obj["oras_family"], shapes, obj["oras_spacing"], obj["oras_space"], obj["oras_caps"])
    return data, len(shapes)


def _paper(scene, obj):
    guides = bpy.data.collections.new("Letter guides")
    guides.hide_render = True
    guides.hide_select = True
    scene.collection.children.link(guides)
    colors = [("Paper", (.91, .94, .94)), ("Frame", (.045, .085, .13)),
              ("Ruling", (.47, .61, .66)), ("Baseline", (.015, .46, .37)),
              ("Label", (.85, .97, .94))]
    mats = []
    for name, rgb in colors:
        material = bpy.data.materials.new("Font • " + name)
        material.diffuse_color = (*rgb, 1)
        mats.append(material)
    verts, faces, slots = [], [], []

    def box(x, y, w, h, z, slot):
        faces.append(tuple(range(len(verts), len(verts)+4)))
        verts.extend(((x, y, z), (x+w, y, z), (x+w, y+h, z), (x, y+h, z)))
        slots.append(slot)

    def text(value, x, y, size, slot):
        data = bpy.data.curves.new("Guide", 'FONT')
        data.body, data.size, data.align_y = value, size, 'CENTER'
        data.materials.append(mats[slot])
        label = bpy.data.objects.new("Guide " + value, data)
        label.location = (x, y, -.012)
        label.parent = obj
        guides.objects.link(label)

    keys = obj["oras_charset"]
    for i, ch in enumerate(keys):
        x, y = origin(i)
        box(x-.043, y+BOTTOM-.043, 1.086, 1.455, -.05, 1)
        box(x, y+BOTTOM, 1, TOP-BOTTOM, -.04, 0)
        box(x, y+.70, 1, .005, -.03, 2)
        for j in range(17):
            box(x+j/17+.012, y+.48, .033, .004, -.03, 2)
        box(x, y-.003, 1, .006, -.03, 3)
        # Tiny side marks leave room for round stroke caps.
        for xx in (x+.07, x+.93):
            box(xx-.002, y+BOTTOM, .004, .048, -.03, 2)
            box(xx-.002, y+TOP-.048, .004, .048, -.03, 2)
        text(ch, x+.012, y+1.06, .164, 4)
        text("U+%04X" % ord(ch), x+.59, y+1.055, .092, 4)
    mesh = bpy.data.meshes.new("Paper and lines")
    mesh.from_pydata(verts, [], faces)
    for m in mats:
        mesh.materials.append(m)
    for p, index in zip(mesh.polygons, slots):
        p.material_index = index
    paper = bpy.data.objects.new("Guides • cap / x-height / baseline", mesh)
    guides.objects.link(paper)
    paper.parent = obj


def _frame(context, obj, whole=False):
    if not context.area or context.area.type != 'VIEW_3D':
        return
    view = context.space_data
    region = view.region_3d
    if region is None:
        return
    view.overlay.show_floor = view.overlay.show_cursor = False
    view.overlay.show_axis_x = view.overlay.show_axis_y = False
    view.overlay.show_ortho_grid = False
    view.overlay.show_relationship_lines = False
    view.shading.type = 'SOLID'
    view.shading.light = 'FLAT'
    view.shading.color_type = 'MATERIAL'
    view.shading.background_type = 'VIEWPORT'
    view.shading.background_color = (.18, .23, .27)
    view.lens = 50
    region.view_rotation = (1, 0, 0, 0)
    region.view_perspective = 'ORTHO'
    count = len(obj["oras_charset"])
    if whole:
        w, h = min(COLS, count) * DX, math.ceil(count / COLS) * DY
        center = ((w-DX)*.5+.5, .44-(h-DY)*.5, 0)
    else:
        x, y = origin(obj["oras_index"])
        w, h, center = DX, DY, (x+.5, y+.44, 0)
    region.view_location = center
    window = next(r for r in context.area.regions if r.type == 'WINDOW')
    usable = max(240, window.width - sum(r.width for r in context.area.regions
                                         if r.type in {'TOOLS', 'UI'} and r.width > 1))
    ratio = window.width / window.height if window.height > 1 else 1.65
    reserve = window.width / usable if window.width > 240 else 1.35
    region.view_distance = max(w*reserve, h*ratio)*.8
    context.area.tag_redraw()


def new_sheet(context, family, keys):
    keys = characters(keys)
    scene = bpy.data.scenes.new("Font • " + family)
    context.window.scene = scene
    pencils = bpy.data.grease_pencils_v3 if hasattr(bpy.data, "grease_pencils_v3") else bpy.data.grease_pencils
    gp = pencils.new(family)
    obj = bpy.data.objects.new("Ink • " + family, gp)
    scene.collection.objects.link(obj)
    gp.layers.new("Ink", set_active=True).frames.new(1)
    gp.layers.active.use_lights = False
    black = bpy.data.materials.new("Font • ink")
    bpy.data.materials.create_gpencil_data(black)
    black.grease_pencil.color = (.012, .023, .042, 1)
    black.grease_pencil.show_fill = False
    gp.materials.append(black)
    obj["oras_font_version"] = 1
    obj["oras_family"], obj["oras_charset"] = family, keys
    obj["oras_index"], obj["oras_weight"] = 0, .095
    obj["oras_pressure"], obj["oras_caps"] = False, False
    obj["oras_spacing"], obj["oras_space"] = 55, 350
    for key, low, high, tip in [
            ("weight", .022, .20, "Printed stroke thickness in ems"),
            ("spacing", 5, 200, "Space on each side in thousandths of an em"),
            ("space", 100, 1000, "Advance of a blank space in thousandths of an em")]:
        obj.id_properties_ui("oras_" + key).update(min=low, max=high, description=tip)
    _paper(scene, obj)
    scene.frame_start = scene.frame_end = 1
    scene.frame_set(1)
    scene.tool_settings.gpencil_stroke_placement_view3d = 'ORIGIN'
    scene.tool_settings.gpencil_sculpt.lock_axis = 'AXIS_Z'
    context.view_layer.objects.active = obj
    obj.select_set(True)
    context.view_layer.update()
    _frame(context, obj)
    if context.area and context.area.type == 'VIEW_3D' and not bpy.app.background:
        bpy.ops.object.mode_set(mode='PAINT_GREASE_PENCIL')
    return obj


class WM_OT_oras_font_sheet(Operator):
    """Create a separate scene with an ink layer and a guide box for each character"""
    bl_idname = "wm.oras_font_sheet"
    bl_label = "New Font Sheet"
    bl_options = {'REGISTER', 'UNDO'}

    family: StringProperty(name="Family", default="Field Notes")
    preset: EnumProperty(name="Characters", items=(
        ('GAME', "Game Latin", "Printable ASCII plus accents, symbols and arrows"),
        ('ASCII', "Printable ASCII", "Uppercase, lowercase, numbers and punctuation"),
        ('CAPS', "Capitals and digits", "A–Z and 0–9"),
        ('CUSTOM', "Custom", "Use only the characters entered below")))
    extra: StringProperty(name="Add characters", description="Paste any additional letters or symbols here")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        self.layout.prop(self, "family")
        self.layout.prop(self, "preset")
        self.layout.prop(self, "extra", text="Characters" if self.preset == 'CUSTOM' else "Add characters")
        self.layout.label(text="Creates a new scene. Space is automatic.", icon='INFO')

    def execute(self, context):
        keys = {'GAME': LATIN + EXTRAS, 'ASCII': LATIN, 'CAPS': string.ascii_uppercase + string.digits,
                'CUSTOM': ""}[self.preset] + self.extra
        if not self.family.strip() or len(self.family.strip()) > 48:
            self.report({'ERROR'}, "Enter a font family of 1 to 48 characters")
            return {'CANCELLED'}
        try:
            new_sheet(context, self.family.strip(), keys)
        except ValueError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class WM_OT_oras_font_focus(Operator):
    """Frame a box, the whole sheet, or the next blank letter"""
    bl_idname = "wm.oras_font_focus"
    bl_label = "Find Letter"
    action: StringProperty(default="FIND", options={'HIDDEN'})
    letter: StringProperty(name="Character")

    def invoke(self, context, event):
        if self.action == "FIND":
            self.letter = ""
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        obj = _sheet(context)
        if not obj:
            return {'CANCELLED'}
        keys = obj["oras_charset"]
        index = obj["oras_index"]
        if self.action == "FIND":
            letter = unicodedata.normalize("NFC", self.letter)
            if len(letter) != 1 or letter not in keys:
                self.report({'WARNING'}, "This letter is not on the sheet")
                return {'CANCELLED'}
            index = keys.index(letter)
        if self.action == "EMPTY":
            try:
                cells = _ink(obj)
            except ValueError as exc:
                self.report({'ERROR'}, str(exc))
                return {'CANCELLED'}
            for step in range(1, len(keys)+1):
                i = (index+step) % len(keys)
                if keys[i] not in cells:
                    index = i
                    break
            else:
                self.report({'INFO'}, "Every box has ink")
        index += {"PREV": -1, "NEXT": 1}.get(self.action, 0)
        obj["oras_index"] = index % len(keys)
        _frame(context, obj, self.action == "ALL")
        return {'FINISHED'}


class WM_OT_oras_font_export(Operator, ExportHelper):
    """Write a scalable monochrome font with a space and every drawn character"""
    bl_idname = "wm.oras_font_export"
    bl_label = "Export TrueType Font"
    filename_ext = ".ttf"
    filter_glob: StringProperty(default="*.ttf", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return _sheet(context) is not None

    def invoke(self, context, event):
        self.filepath = bpy.path.clean_name(_sheet(context)["oras_family"]) + ".ttf"
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        obj = _sheet(context)
        tmp = None
        try:
            path = Path(bpy.path.abspath(self.filepath))
            if path.suffix.lower() != ".ttf":
                raise ValueError("Choose a .ttf file")
            data, count = font_bytes(obj)
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                tmp = Path(stream.name)
                stream.write(data)
            os.replace(tmp, path)
        except (ValueError, OSError, KeyError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        self.report({'INFO'}, f"Exported {count} drawn glyphs and space. {len(obj['oras_charset'])-count} blank cells.")
        return {'FINISHED'}


class VIEW3D_PT_oras_font(Panel):
    bl_label = "Grease Pencil Font"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'ORAS'

    def draw(self, context):
        layout = self.layout
        obj = _sheet(context)
        if not obj:
            layout.operator("wm.oras_font_sheet", icon='NEWFOLDER')
            layout.label(text="Select the Ink object to resume.")
            return
        keys = obj["oras_charset"]
        index = obj["oras_index"]
        layout.prop(obj, '["oras_family"]', text="Family")
        row = layout.row(align=True)
        row.operator("wm.oras_font_focus", text="", icon='TRIA_LEFT').action = 'PREV'
        row.operator("wm.oras_font_focus", text=f"{keys[index]}    {index+1} / {len(keys)}").action = 'HERE'
        row.operator("wm.oras_font_focus", text="", icon='TRIA_RIGHT').action = 'NEXT'
        row = layout.row(align=True)
        row.operator("wm.oras_font_focus", text="Find", icon='VIEWZOOM').action = 'FIND'
        row.operator("wm.oras_font_focus", text="Sheet", icon='VIEW_ORTHO').action = 'ALL'
        layout.operator("wm.oras_font_focus", text="Next Blank", icon='NEXT_KEYFRAME').action = 'EMPTY'
        if obj.mode != 'PAINT_GREASE_PENCIL':
            layout.operator("object.mode_set", text="Draw Ink", icon='GREASEPENCIL').mode = 'PAINT_GREASE_PENCIL'
        layout.label(text="Green line = baseline")
        layout.label(text="Dashes = lowercase height")
        layout.separator()
        box = layout.box()
        box.label(text="TrueType output")
        for key, label in (("weight", "Stroke weight"), ("spacing", "Side spacing"),
                           ("space", "Space width"), ("pressure", "Use pen pressure"),
                           ("caps", "Use capitals for blank a–z")):
            box.prop(obj, '["oras_' + key + '"]', text=label)
        layout.operator("wm.oras_font_export", text="Export Font (.ttf)", icon='EXPORT')
        layout.operator("wm.oras_font_sheet", text="New Font Sheet", icon='ADD')


classes = (WM_OT_oras_font_sheet, WM_OT_oras_font_focus, WM_OT_oras_font_export, VIEW3D_PT_oras_font)
