# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import ORAS assets in one operation, or add a companion to the selected rig."""

from pathlib import Path

import bpy

from . import import_model, import_motion, read_assets


def _target(context):
    obj = context.active_object
    if not obj or not obj.select_get():
        return None
    if obj.type == 'ARMATURE':
        return obj
    return obj.find_armature() if obj.type == 'MESH' else None


def _materials(context, rig):
    objects = context.selected_objects if not rig else [
        o for o in context.scene.objects if o.type == 'MESH' and o.find_armature() == rig]
    return {s.material for obj in objects if obj.type == 'MESH' for s in obj.material_slots if s.material}


def _ids():
    for group in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.images,
                  bpy.data.materials, bpy.data.actions):
        yield from group


def load(context, op):
    paths = [Path(bpy.path.abspath(op.directory)) / f.name for f in op.files if f.name]
    if not paths and op.filepath:
        paths = [Path(bpy.path.abspath(op.filepath))]
    if not paths:
        raise ValueError("Select a model, texture pack or motion file")
    assets = read_assets.read_files(paths, models=op.import_models, textures=op.import_textures,
                                    animations=op.import_animations, shadows=op.import_shadows,
                                    slot=op.motion_slot, materials=op.import_materials)
    before = set(_ids())
    selected = list(context.selected_objects)
    old = context.view_layer.objects.active
    target = _target(context) if not assets.models else None
    missing, rigs, objects, actions = set(), [], [], []
    try:
        loaded = import_model.images(assets.images)
        if assets.models:
            for obj in selected:
                obj.select_set(False)
            for model in assets.models:
                rig, meshes = import_model.build(context, model, loaded, missing, op.global_scale)
                if rig and not model.name.lower().endswith('_shadow'):
                    rigs.append(rig)
                objects.extend(meshes)
            if (assets.clips or assets.material_clips) and len(rigs) > 1:
                raise ValueError("Choose one model at a time when binding skeletal animation")
            target = rigs[0] if rigs else None
        scene = context.scene
        fps = 30 if op.set_fps else scene.render.fps / scene.render.fps_base
        if assets.clips:
            if not target:
                source = next((clip for clip in assets.clips if clip.joints), None)
                if not source or assets.models:
                    raise ValueError("Select a rig or include its model with this animation")
                bones = import_motion.bones_from_pack(source.joints)
                world = import_model.rest_matrices(bones, op.global_scale)
                target = import_model.armature(context, paths[0].stem, bones, op.global_scale, world)
                rigs.append(target)
            scale = target.get('oras_scale', op.global_scale)
            for clip in assets.clips:
                actions.append(import_motion.action(clip, target, scale, fps))
        if assets.material_clips and not target:
            raise ValueError("Select a matching armature or include the model with its material animations")
        if assets.models:
            from . import shader, retail
            animated = {track.material for clip in assets.material_clips for track in clip.tracks}
            for mat in {obj.active_material for obj in objects if obj.active_material}:
                mat['oras_use_tev'] = op.preview
                if op.preview and getattr(op, 'retail_lighting', True) and retail.profile(mat):
                    mat['oras_retail'] = True
                if op.preview and mat.get('oras_name') not in animated:
                    shader.build(mat, target, assets.warnings)
        if missing:
            assets.warnings.add(f"{len(missing)} texture references have no matching image. Import the texture pack with the rig selected")
        if loaded and not assets.models:
            materials = _materials(context, target)
            bound = import_model.attach(materials, loaded)
            if bound:
                from . import retail
                for mat in materials:
                    if mat.get('oras_retail'):
                        retail.apply(mat, target, assets.warnings)
            if not bound:
                assets.warnings.add("Textures were packed without a matching material on the selection")
        if assets.material_clips:
            from . import material_action
            material_action.bind(context, target, _materials(context, target), assets.material_clips,
                                 actions, fps, assets.warnings)
        if actions:
            if op.set_fps:
                scene.render.fps, scene.render.fps_base = 30, 1
            if not import_motion.activate(context, target, actions[0]):
                assets.warnings.add("Kept the current Action. Choose an imported clip in the Action Editor")
        if rigs or objects:
            for o in list(context.selected_objects):
                o.select_set(False)
            visible = [o for o in rigs + objects if not o.hide_get()]
            for o in visible:
                o.select_set(True)
            if visible:
                context.view_layer.objects.active = visible[0]
        if (getattr(op, 'retail_display', False) and
                any(obj.active_material and obj.active_material.get('oras_retail') for obj in objects)):
            retail.display(scene)
    except Exception:
        if context.mode == 'EDIT_ARMATURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        created = set(_ids()) - before
        if created:
            bpy.data.batch_remove(ids=list(created))
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = old
        raise
    for message in sorted(assets.warnings):
        op.report({'WARNING'}, message)
    op.report({'INFO'}, f"Imported {len(objects)} meshes, {len(loaded)} images and {len(actions)} Actions")
