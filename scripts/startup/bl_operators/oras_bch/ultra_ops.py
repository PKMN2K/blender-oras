# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""File browser and Blender scene integration for Ultra Sun assets."""

from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from struct import error as StructError

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper

from . import read_assets, ultra_archive, ultra_assets as assets, ultra_player


CLOTHING = ('Face', 'Hair', 'Glasses', 'Bag', 'Ring', 'Bottoms', 'Hat', 'Legs', 'Shoes', 'Suit', 'Top')
CATEGORIES = (
    ('HUMAN', "Players, Trainers & NPCs", "Both assembled players and all trainer records"),
    ('PROP', "Character Props", "Objects, Poké Balls and items in the character archives"),
    ('CAMEO', "Overworld Pokémon", "Field characters from the NPC archive"),
    ('CLOTHING', "Clothing & Accessories", "Individual player parts with their original bind pose"),
    ('POKEMON', "Pokémon & Forms", "National Dex, form, color and motion bank"),
    ('BACKGROUND', "Battle Background", "Battle scenery from a/0/8/1"),
    ('MAP', "Field Map", "Field geometry and texture sets from a/0/8/2"),
    ('OBJECT', "Field Object", "Field models from a/0/8/6 using a map texture set"),
    ('ROOM', "Scenery Parts", "Environment packs from a/1/6/6"),
    ('CUTSCENE', "Scene Asset", "Model or image from a/0/8/7"),
    ('EFFECT', "Effect Asset", "Model or image from a/0/9/8"),
    ('PICTURE', "Pokémon Pictures", "2D pictures from a/2/4/4"),
    ('ICON', "Pokémon Icons", "2D icons from a/2/5/7"),
    ('PORTRAIT', "Pokémon Portraits", "ETC1A4 images from a/2/7/3"),
    ('LAYOUT', "Interface Images", "FLIM textures in a UI archive, for example 67, 99 or 242"),
    ('ARCHIVE', "Other GARC Entry", "Specify the archive number and entry in the RomFS"),
    ('FILE', "Loose File", "A single unpacked GFL2 model, texture or supported container"),
)


def _archive(op):
    base = 200 if op.variant == 'FIELD' or op.category == 'CAMEO' else 174
    if op.category in assets.CHARACTERS:
        return base
    if op.category == 'CLOTHING':
        part = op.part
        if part == 'Pin':
            if op.player != 'FEMALE':
                raise ValueError("Hairpins are in the female wardrobe")
            return base + 17
        i = CLOTHING.index(part)
        return base + (14 + int(i >= 3) if op.player == 'FEMALE' else 2) + i
    if op.category == 'LAYOUT':
        return op.layout_archive
    return assets.ARCHIVES.get(op.category, op.archive)


def _path(archive, index):
    return f'a/{archive // 100}/{archive // 10 % 10}/{archive % 10} [{index}]'


def _roster(read, op):
    return dict(assets.roster(read, _archive(op), assets.CHARACTERS.get(op.category, ('',))))


@lru_cache(maxsize=8)
def _names(path, modified, archive, category):
    with ultra_archive.source(path) as read:
        return list(assets.roster(read, archive, assets.CHARACTERS.get(category, ('',))))


def _suggest(op, context, text):
    try:
        path = Path(bpy.path.abspath(op.filepath))
        params = getattr(context.space_data, 'params', None)
        if params and params.filename:
            path = Path(bpy.path.abspath(params.directory).decode()) / params.filename
        if not path.is_file():
            return []
        records = _names(path, path.stat().st_mtime_ns, _archive(op), op.category)
        return [('all', f'All {len(records)} entries')] + [
            (str(i), name) for i, name in records if text.lower() in f'{i} {name}'.lower()]
    except (OSError, ValueError, IndexError, StructError, AttributeError, TypeError):
        return []


def _items(read, op, path, rig):
    category = op.category
    if category == 'FILE':
        with path.open('rb') as f:
            data = ultra_archive._read(f, 0, f.seek(0, 2))
        yield path.name, _loose(data, path.stem, op, rig)
        return
    archive = _archive(op)
    if category in assets.CHARACTERS or category == 'CLOTHING':
        choices = _roster(read, op)
        for i in assets.selection(op.entries, choices):
            if category == 'HUMAN' and i < 2:
                model, loaded, layers, origins, clips = ultra_player._assemble(read, op, i)
                asset = assets.Asset(model, loaded, clips, layers, origins)
            else:
                asset = assets.character(read(archive, i), op)
            yield _path(archive, i), [asset]
    elif category == 'POKEMON':
        index = assets.form_index(read(94, 0), op.species, op.form)
        yield _path(94, 1 + 9 * index), [assets.pokemon(read, op.species, op.form, op)]
    elif category == 'MAP':
        yield _path(82, 1 + op.map_id * 11), assets.map_assets(read, op.map_id, op.terrain)
    else:
        i = op.index
        label = _path(archive, i)
        data = read(archive, i)
        if category == 'OBJECT':
            textures = assets.blocks(read_assets.decompress(read(82, 1 + op.map_id * 11)))[0]
            yield label, assets.resources(read_assets.decompress(data), label, textures)
        else:
            yield label, _loose(data, label, op, rig)


def _loose(data, label, op, rig):
    data = read_assets.decompress(data)
    clips = assets.separate_clips(data, op, set(rig.data.bones.keys()) if rig else set(), label)
    if clips is not None:
        return clips
    if data.startswith(b'CM'):
        return [assets.character(data, op)]
    return assets.resources(data, label)


def _build(context, source, asset, op, shift, images, missing):
    from . import import_model, import_motion
    model = asset.model
    if not model.meshes and not model.bones:
        raise ValueError(f"No mesh in {source}")
    images.update(import_model.images({k: v for k, v in asset.textures.items() if k not in images}))
    rig, objects = import_model.build(context, model, images, missing, op.global_scale)
    for mat in {o.active_material for o in objects}:
        node = mat.node_tree.nodes.get('ORAS Texture 0')
        if node and node.image:
            ultra_player._shade(mat, images, asset.layers.get(mat['oras_name'], []))
    roots = [rig] if rig else objects
    for obj in objects + ([rig] if rig else []):
        obj['ultra_source'] = source
        obj['ultra_category'] = op.category
        if op.category in assets.CHARACTERS or op.category == 'CLOTHING':
            obj['ultra_variant'] = 'FIELD' if op.category == 'CAMEO' else op.variant
        if op.category == 'POKEMON':
            obj['ultra_species'], obj['ultra_form'], obj['ultra_shiny'] = op.species, op.form, op.shiny
    for obj, (part, archive, entry) in zip(objects, asset.origins):
        obj['ultra_part'] = part
        obj['ultra_source'] = _path(archive, entry)
    for obj in roots:
        obj.location += shift
        obj.select_set(False)
    if rig:
        rig.name = f'{model.name} • {source}'
    scene = context.scene
    fps = 30 if op.set_fps else scene.render.fps / scene.render.fps_base
    for i, clip in enumerate(asset.clips):
        action = import_motion.action(clip, rig, op.global_scale, fps)
        action['oras_format'] = 'GFL2'
        action['ultra_source'] = source
        action['ultra_root_motion'] = op.root_motion
        if op.category == 'POKEMON':
            action['ultra_bank'] = int(op.bank)
        if not i:
            ad = rig.animation_data_create()
            ad.action = action
            if getattr(action, 'slots', None):
                ad.action_slot = action.slots[0]
    return roots, len(objects)


def load(context, op):
    from mathutils import Vector
    from . import import_scene, import_motion
    from .read_motion import Motion
    path = Path(bpy.path.abspath(op.filepath))
    before = set(import_scene._ids())
    selected, active = list(context.selected_objects), context.view_layer.objects.active
    scene = context.scene
    saved = (scene.frame_start, scene.frame_end, scene.frame_current, scene.render.fps, scene.render.fps_base)
    meshes = actions = count = 0
    rig = active if active and active.type == 'ARMATURE' and active in selected else None
    additions = []
    roots, missing = [], set()
    try:
        for obj in selected:
            obj.select_set(False)
        with (nullcontext() if op.category == 'FILE' else ultra_archive.source(path)) as read:
            for source, group in _items(read, op, path, rig):
                images = {}
                start = count
                for asset in group:
                    if isinstance(asset, Motion):
                        fps = 30 if op.set_fps else scene.render.fps / scene.render.fps_base
                        action = import_motion.action(asset, rig, rig.get('oras_scale', op.global_scale), fps)
                        action['oras_format'] = 'GFL2'
                        action['ultra_source'] = source
                        additions.append(action)
                        continue
                    split = op.category in assets.CHARACTERS or op.category == 'CLOTHING' or asset.is_plane
                    shift = Vector((count % op.columns, count // op.columns, 0))
                    shift *= op.spacing * op.global_scale if split else 0
                    objects, n = _build(context, source, asset, op, shift, images, missing)
                    roots.extend(objects)
                    meshes += n
                    count += 1
                    actions += len(asset.clips)
                if additions:
                    for obj in selected:
                        obj.select_set(True)
                    if not rig.animation_data or not rig.animation_data.action:
                        if op.set_fps:
                            scene.render.fps, scene.render.fps_base = 30, 1
                        import_motion.activate(context, rig, additions[0], preserve_mode=True)
                    op.report({'INFO'}, f"Added {len(additions)} Actions for {rig.name}")
                    return
                if count == start:
                    raise ValueError(f"No supported model or image in {source}")
        if actions:
            if op.set_fps:
                scene.render.fps, scene.render.fps_base = 30, 1
            scene.frame_start = 1
            scene.frame_end = max(2, max(round(o.animation_data.action.frame_range[1])
                                         for o in roots if o.animation_data and o.animation_data.action))
            scene.frame_set(1)
        for obj in roots:
            obj.select_set(True)
        context.view_layer.objects.active = roots[0]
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
    if missing:
        op.report({'WARNING'}, f"{len(missing)} external textures unresolved, including {sorted(missing)[0]}")
    op.report({'INFO'}, f"Ultra Sun • {count} assets, {meshes} meshes, {actions} Actions")



class WM_OT_oras_ultra_assets(Operator, ImportHelper):
    """Import models, rigs, skeletal Actions and images from a plain Ultra Sun dump"""

    bl_idname = "wm.oras_ultra_assets"
    bl_label = "Import Ultra Sun Assets"
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filter_glob: StringProperty(default="*", options={'HIDDEN'})
    category: EnumProperty(name="Asset", items=CATEGORIES)
    variant: EnumProperty(name="Version", items=(
        ('BATTLE', "Battle", "Detailed battle characters"), ('FIELD', "Overworld", "Field characters")))
    entries: StringProperty(name="Entries", search=_suggest, search_options={'SUGGESTION'},
                            description="Leave blank for first, use IDs, ranges, internal names or all")
    index: IntProperty(name="Entry", min=0, max=65534, default=1)
    layout_archive: IntProperty(name="GARC", min=0, max=999, default=99)
    archive: IntProperty(name="GARC", min=0, max=999, default=174,
                         description="Use 174 for a/1/7/4, 94 for a/0/9/4")
    terrain: BoolProperty(name="Include Terrain", default=True, description="Read referenced a/0/8/6 chunks")
    map_id: IntProperty(name="Map", min=0, max=335, default=0)
    player: EnumProperty(name="Player", items=(('MALE', "Male", ""), ('FEMALE', "Female", "")))
    part: EnumProperty(name="Part", items=[(v, v, "") for v in (*CLOTHING, 'Pin')])
    species: IntProperty(name="National Dex", min=1, max=808, default=25, description="808 is the egg")
    form: IntProperty(name="Form Slot", min=0, max=255, default=0)
    extra_textures: BoolProperty(name="Extra Textures", default=False,
                                 description="Pack unused maps and masks in the Image Editor")
    shiny: BoolProperty(name="Shiny", default=False)
    bank: EnumProperty(name="Motion Bank", items=(
        ('4', "1 • Battle", "Battle clips"), ('5', "2 • Interaction", "Interaction clips"),
        ('6', "3 • Field", "Field clips"), ('7', "4 • Additional", "Additional slots, often empty")))
    motion: EnumProperty(name="Motions", items=(
        ('IDLE', "First Loop", "Use a looping clip, first available clip or rest pose"),
        ('NONE', "Rest Pose", "Skip animation data"),
        ('SLOT', "One Slot", "One-based slot including gaps"),
        ('ALL', "All in Bank", "Create Actions for the occupied skeletal slots in the selected bank")))
    slot: IntProperty(name="Slot", min=1, max=1024, default=1)
    root_motion: BoolProperty(name="Apply Travel to Origin", default=False)
    set_fps: BoolProperty(name="Set Scene to 30 fps", default=True)
    columns: IntProperty(name="Grid Columns", min=1, max=512, default=10)
    spacing: FloatProperty(name="Spacing", min=0, max=100000, default=300)
    global_scale: FloatProperty(name="Scale", min=0.0001, max=10000, default=1, precision=4)
    # Shared defaults for assembled players. The Player operator also exposes palette controls.
    hat = bag = ring = True
    skin, hair_color, eyes = 2, 1, 9

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def draw(self, context):
        ui = self.layout
        ui.use_property_split = True
        ui.use_property_decorate = False
        ui.prop(self, 'category')
        cat = self.category
        if cat != 'FILE':
            ui.label(text="Plain .3ds or RomFS a/#/#/#", icon='INFO')
        if cat in assets.CHARACTERS or cat == 'CLOTHING':
            if cat != 'CAMEO':
                ui.prop(self, 'variant')
            if cat == 'CLOTHING':
                ui.prop(self, 'player')
                ui.prop(self, 'part')
            ui.prop(self, 'entries')
            ui.label(text="First if blank • 2,5-8 • name • all")
            if cat == 'HUMAN':
                ui.label(text="0 male • 1 female • 2+ trainers")
            ui.prop(self, 'columns')
            ui.prop(self, 'spacing')
        elif cat == 'POKEMON':
            for key in ('species', 'form', 'shiny'):
                ui.prop(self, key)
            if self.motion != 'NONE':
                ui.prop(self, 'bank')
        elif cat != 'FILE':
            if cat == 'LAYOUT':
                ui.prop(self, 'layout_archive')
                ui.prop(self, 'columns')
                ui.prop(self, 'spacing')
            if cat == 'ARCHIVE':
                ui.prop(self, 'archive')
            if cat in ('MAP', 'OBJECT'):
                ui.prop(self, 'map_id')
            if cat == 'MAP':
                ui.prop(self, 'terrain')
            else:
                ui.prop(self, 'index')
        if cat in assets.CHARACTERS or cat in ('CLOTHING', 'POKEMON'):
            ui.prop(self, 'extra_textures')
        if cat in assets.CHARACTERS or cat in ('POKEMON', 'FILE', 'ARCHIVE', 'CUTSCENE', 'EFFECT'):
            ui.prop(self, 'motion')
            if self.motion == 'SLOT':
                ui.prop(self, 'slot')
            if self.motion != 'NONE':
                ui.prop(self, 'root_motion')
                ui.prop(self, 'set_fps')
        ui.prop(self, 'global_scale')

    def execute(self, context):
        try:
            load(context, self)
        except (OSError, ValueError, RuntimeError, IndexError, KeyError, OverflowError, StructError, TypeError) as exc:
            self.report({'ERROR'}, f"Ultra Sun asset import failed. {exc}")
            return {'CANCELLED'}
        return {'FINISHED'}
