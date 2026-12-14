# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate a rig and test its material tracks, texture swaps and position-only export."""

from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import bpy
import numpy as np


try:
    from bl_operators import oras_bch as package
except ImportError:
    package = next(m for name, m in sys.modules.items() if name.endswith('.oras_bch') or name == 'oras_bch')


bch, ma, action, reader, gf1, banks, pica, shader = (
    import_module(package.__name__ + '.' + m) for m in (
        'bch', 'material_anim', 'material_action', 'read_assets', 'gf1', 'companions', 'pica', 'shader'))


def one_clip(name, x):
    return ma.Clip(name, 1, 5, True, [
        ma.Track('Eyes', 21, ([0, x, x, 0, 0], [0]), (True, True)),
        ma.Track('Eyes', 9, ([1], [.25], [.5], None), (False,) * 4),
        ma.Track('Eyes', 13, ([0, 1, 1, 0, 0],), (True,))], ('Open', 'Shut'))


def resource(*clips):
    return bch.encode(bch.Scene('Test', material_clips=list(clips)), 'MATERIAL')


def decoded(data):
    return list(ma.clips(reader.H3D(data)))


class BinaryTests(unittest.TestCase):
    def test_every_target(self):
        tracks = []
        for k in ma.LABEL:
            n = ma.shape(k)[1]
            axes = tuple([0, 1, 1, 0, 0] if i == 0 else [0.5] for i in range(n))
            tracks.append(ma.Track('Eyes', k, axes, (k in ma.TEXTURES,) * n))
        clip = decoded(resource(ma.Clip('All', 1, 5, True, tracks, ('Open', 'Shut'))))[0]
        self.assertEqual(clip.textures, ('Open', 'Shut'))
        self.assertEqual(len(clip.tracks), 27)
        for original, track in zip(tracks, clip.tracks):
            self.assertEqual(original.target, track.target)
            for actual, expected in zip(track.axes, original.axes):
                np.testing.assert_allclose(actual, expected)

    def test_unsupported_and_duplicate(self):
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            ma.shape(28)
        clip = one_clip('Blink', -.25)
        clip.tracks.append(clip.tracks[0])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            resource(clip)
        clip = one_clip('Blink', -.25)
        clip.textures = ('One',)
        with self.assertRaisesRegex(ValueError, 'missing'):
            resource(clip)

    def test_template(self):
        original = resource(one_clip('First', -.25), one_clip('Second', -.5))
        new = ma.Clip('Rename', 1, 3, False, [ma.Track('Eyes', 21, ([0, -.75, 0], [0]), (True, True))])
        first, second = decoded(banks.replace(original, [new], 2, True))
        self.assertEqual(first.name, 'First')
        self.assertEqual(second.name, 'Second')
        self.assertTrue(second.loop)
        self.assertEqual(second.samples, 5)
        self.assertEqual(len(second.tracks), 3)
        np.testing.assert_allclose(first.tracks[0].axes[0], [0, -.25, -.25, 0, 0])
        np.testing.assert_allclose(second.tracks[0].axes[0], [0, 0, -.75, -.75, 0])
        self.assertIsNone(second.tracks[1].axes[3])
        self.assertEqual(decoded(banks.replace(original, [new], 1, False))[0].samples, 3)

    def test_sparse_wrappers(self):
        a = resource(one_clip('Idle', 0))
        b = resource(one_clip('Blink', -.25))
        for kind in (b'PB', b'PK', b'BS'):
            parts = [a, b'', b]
            if kind == b'BS':
                parts = [gf1.container(b'BA', parts)]
            src = gf1.container(kind, [b'skeleton'] + parts + [b'events']) + b'tail'
            dest = banks.replace(src, [one_clip('Test', -.75)], 3, True)
            old = list(banks.banks(src))
            new = list(banks.banks(dest))
            self.assertEqual([v[1] for v in new], [1, 3])
            self.assertEqual(old[0], new[0])
            self.assertEqual(decoded(new[1][2])[0].tracks[0].axes[0][1], -.75)
            indices = banks.table(dest)
            self.assertEqual(dest[indices[0]:indices[1]], b'skeleton'.ljust(128, b'\0'))
            self.assertEqual(dest[indices[-2]:], b'events'.ljust(128, b'\0') + b'tail')
            with self.assertRaisesRegex(ValueError, 'slot 2'):
                banks.replace(src, [one_clip('Test', -.5)], 2, True)


class SceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        bpy.ops.object.select_all(action='DESELECT')
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.object
        bpy.ops.object.armature_add()
        rig = bpy.context.object
        rig.data.bones[0].name = 'Origin'
        obj.modifiers.new('Skin', 'ARMATURE').object = rig
        obj.vertex_groups.new(name='Origin').add(list(range(8)), 1, 'REPLACE')
        mat = bpy.data.materials.new('Eyes')
        mat.use_nodes = True
        obj.data.materials.append(mat)
        tree = mat.node_tree
        node = tree.nodes.new('ShaderNodeTexImage')
        node.image = bpy.data.images.new('Open', 8, 8)
        bpy.data.images.new('Shut', 8, 8)
        bsdf = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
        tree.links.new(node.outputs[0], bsdf.inputs['Base Color'])
        scene = bpy.context.scene
        scene.render.fps = 30
        for frame, cell in ((1, 0), (2, 1), (3, 7), (5, 0)):
            rig['Expression'] = cell
            rig.keyframe_insert(data_path='["Expression"]', frame=frame)
            bone = rig.pose.bones['Origin']
            bone.location.x = frame
            bone.keyframe_insert(data_path='location', frame=frame)
        scene.frame_set(1)
        rig.animation_data.action.name = 'Wink'
        for f, kind in (('all.bch', 'COMBINED'), ('face.bch', 'MATERIAL'), ('field.mm', 'MM'), ('model.pc', 'PC')):
            bpy.ops.wm.oras_bch_export(filepath=str(cls.folder / f), output=kind)
        cls.rig = rig
        cls.mesh = obj

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def load(self, *names, **kwargs):
        bpy.ops.object.select_all(action='DESELECT')
        result = bpy.ops.wm.oras_bch_import(directory=str(self.folder),
                                             files=[{'name': f} for f in names], **kwargs)
        self.assertEqual(result, {'FINISHED'})
        return bpy.context.active_object

    def write(self, name, mode, **kwargs):
        out = self.folder / name
        self.assertEqual(bpy.ops.wm.oras_bch_export(filepath=str(out), output=mode, **kwargs), {'FINISHED'})
        return out.read_bytes()

    def test_atlas_and_field(self):
        for path in ('all.bch', 'field.mm'):
            rig = self.load(path)
            mat = rig.children[0].active_material
            self.assertEqual(rig.animation_data.action.get('oras_material'), 'Wink')
            self.assertEqual(len([fc for fc in rig.animation_data.action.fcurves
                                  if fc.data_path.startswith('["ORAS ')]), 2)
            bpy.context.scene.frame_set(3)
            uv = mat.node_tree.nodes['ORAS UV 0']
            np.testing.assert_allclose(uv.inputs['Location'].default_value[:2], [.75, -.5])
            self.assertAlmostEqual(rig.pose.bones['Origin'].location.x, 3, places=4)
            again = decoded(self.write('again.bch', 'MATERIAL'))[0]
            self.assertEqual(again.samples, 5)
            self.assertEqual(again.tracks[0].axes[0][2], -.75)
            self.assertEqual(again.tracks[0].axes[1][2], -.5)

    def test_attach_and_disable(self):
        rig = self.load('model.pc', 'face.bch', import_animations=False)
        self.assertEqual(rig.animation_data.action['oras_material'], 'Wink')
        rig = self.load('all.bch', import_materials=False, preview=False)
        self.assertNotIn('oras_channels', rig)
        self.assertNotIn('oras_preview', rig.children[0].active_material)
        self.assertEqual(decoded(self.write('skip.bch', 'ANIMATIONS', include_materials=False)), [])

    def test_motion_wrapper(self):
        original = self.folder / 'field.mm'
        rig = self.load('field.mm')
        out = self.write('patched.mm', 'MAT_REPLACE', template_file=str(original))
        self.assertEqual(gf1.Template(original.read_bytes()).block, gf1.Template(out).block)
        self.assertEqual(list(reader.parts(original.read_bytes()))[:2], list(reader.parts(out))[:2])
        self.assertEqual(decoded(list(reader.parts(out))[2])[0].name, 'Wink')
        self.assertIn('oras_channels', rig)

    def test_keep_original(self):
        self.load('model.pc', global_scale=.25)
        template = self.folder / 'model.pc'
        kwargs = {'template_file': str(template)}
        self.assertEqual(self.write('same.pc', 'PRESERVE', **kwargs), template.read_bytes())
        mesh = bpy.context.active_object.children[0]
        mesh.data.vertices[0].co.x += .5
        changed = self.write('edit.pc', 'PRESERVE', **kwargs)
        raw = template.read_bytes()
        self.assertEqual(len(raw), len(changed))
        self.assertIn(sum(a != b for a, b in zip(raw, changed)), range(1, 5))
        old, new = [reader.H3D(next(reader.parts(data))) for data in (raw, changed)]
        self.assertEqual(old.data[old.uint(16):old.uint(16) + old.uint(40)],
                         new.data[new.uint(16):new.uint(16) + new.uint(40)])
        with self.assertRaisesRegex(RuntimeError, 'different output'):
            self.write('model.pc', 'PRESERVE', **kwargs)
        mesh.data.vertices.add(1)
        with self.assertRaisesRegex(RuntimeError, 'Topology'):
            self.write('bad.pc', 'PRESERVE', **kwargs)
        self.assertFalse((self.folder / 'bad.pc').exists())

    def test_tev(self):
        rig = self.load('all.bch')
        mat = rig.children[0].active_material
        tev = json.loads(mat['oras_tev'])
        tev['stages'][1] = [0x00F00EF, 0, 1, 0xAA334455, 1]
        tev['constants'] = 0x500210
        tev['update'] = 0x1100
        mat['oras_tev'] = json.dumps(tev)
        shader.build(mat, rig, set())
        self.write('tev.bch', 'COMBINED')
        original = reader.read_files([self.folder / 'tev.bch']).models[0].materials[0]
        self.assertEqual(original.tev, tev)
        self.assertTrue(any(n.type == 'VECT_MATH' for n in mat.node_tree.nodes))

    def test_uv_modes(self):
        rig = self.load('all.bch')
        mat = rig.children[0].active_material
        rig.animation_data.action = None
        for mode in (0, 1, 2):
            mat['oras_uv'] = [float(mode), 1.0, 1.0, 0.0, 0.0, 0.0] * 3
            for k, val in ((19, [2., 3.]), (20, [.3]), (21, [.25, -.1])):
                key, _ = action.register(rig, mat, k)
                rig[key] = val
            shader.build(mat, rig, set())
            bpy.context.view_layer.update()
            uv = mat.node_tree.nodes['ORAS UV 0']
            u, v = pica.uv_offset(mode, 2, 3, .3, .25, -.1)
            np.testing.assert_allclose(uv.inputs['Location'].default_value[:2],
                                       [u - 2 * np.sin(.3), 1 - v - 3 * np.cos(.3)], atol=1e-5)

    def test_manual_swap(self):
        bpy.ops.object.select_all(action='DESELECT')
        self.mesh.select_set(True)
        bpy.context.view_layer.objects.active = self.mesh
        bpy.context.scene.frame_set(1)
        bpy.ops.wm.oras_add_track(target='13', images='Open, Shut')
        bpy.ops.wm.oras_add_track(target='9')
        key = next(k for k, v in action.properties(self.rig).items() if v[1] == 13)
        self.rig[key][0] = 1
        self.rig.keyframe_insert(data_path=action.path(key), frame=3)
        bpy.context.scene.frame_set(3)
        self.write('swaps.bch', 'COMBINED')
        asset = reader.read_files([self.folder / 'swaps.bch'])
        self.assertEqual(set(asset.images), {'Open', 'Shut'})
        clip = asset.material_clips[0]
        self.assertEqual(clip.textures, ('Open', 'Shut'))
        self.assertEqual({c.target for c in clip.tracks}, {9, 13, 21})
        rig = self.load('swaps.bch')
        mat = rig.children[0].active_material
        bpy.context.scene.frame_set(3)
        self.assertEqual(mat.node_tree.nodes['Sampler 0 choice 1 • RGB'].inputs[0].default_value, 1.0)
        bpy.context.scene.frame_set(1)
        self.assertEqual(mat.node_tree.nodes['Sampler 0 choice 1 • RGB'].inputs[0].default_value, 0.0)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__('__main__'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.testsRun < 11:
        raise RuntimeError("ORAS material tests failed")
