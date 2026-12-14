# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise StudioMDL import using generated text, textures and animation data."""

from importlib import import_module
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import bpy
from mathutils import Euler, Matrix, Vector
import numpy as np


try:
    from bl_operators import oras_bch as package
except ImportError:
    package = next(m for name, m in sys.modules.items() if name.endswith('.oras_bch') or name == 'oras_bch')


smd, reader, model = (import_module(package.__name__ + '.' + m) for m in ('smd', 'read_assets', 'import_model'))

# Child before its parent, noncontiguous IDs, a seam and both weighting syntaxes.
REF = '''version 1  // test fixture
nodes
  17 "Tip joint" 4
  4 "Origin" -1
end
skeleton
time 0
4 0 0 0 0 0 0
17 0 1 0 0 0 0
end
triangles
"Body Skin.tga"
4 0 0 0 0 0 1 .1 .2
4 1 0 0 0 0 1 .8 .2 1 17 .75
17 1 1 0 0 0 1 .8 .9 0
Eyes
4 0 0 0 0 0 1 .3 .4 0
17 1 1 0 0 0 1 .8 .9 2 17 .25 17 .75
4 0 1 0 0 0 1 .1 .9 2 4 .1 17 .9
end
'''

# These IDs differ from the model. The child holds its previous value at time 9.
MOTION = '''version 1
nodes
2 "Origin" -1
7 "Tip joint" 2
end
skeleton
time 8
2 0 0 0 0 0 0
7 0 1 0 0 0 0
time 9
2 2 0 0 0 0 0
time 10
2 4 0 0 0 0 1.570796327
7 0 3 0 .3 -.4 .2
end
'''


def parse(text):
    return smd.parse(Path('sample.smd'), text.encode('utf-8-sig'))


def write(path, data):
    path.write_bytes(data.encode('utf-8-sig'))


class ParserTests(unittest.TestCase):
    def test_ids_links_and_encodings(self):
        doc = parse(REF.replace('\n', '\r\n'))
        self.assertEqual(list(doc.nodes), [4, 17])
        self.assertEqual(doc.nodes[17].name, 'Tip joint')
        self.assertEqual(doc.triangles[0][0], 'Body Skin.tga')
        self.assertEqual(doc.triangles[0][1][1].weights, ((4, .25), (17, .75)))
        self.assertEqual(doc.triangles[1][1][1].weights, ((17, 1.0),))
        old = smd.parse('old.smd', REF.replace('Eyes', 'Glacé').encode('cp1252'))
        self.assertEqual(old.triangles[1][0], 'Glacé')

    def test_ohana_and_static(self):
        ref = REF.replace('4 0 0 0 0 0 1 .1 .2', '2 1,024.5 0 0 0 0 1 .1 .2 1 17 1e0')
        corner = parse(ref).triangles[0][1][0]
        self.assertEqual(corner.position, (1024.5, 0, 0))
        self.assertEqual(corner.weights, ((17, 1.0),))
        static = 'version 1\nnodes\nend\nskeleton\ntime 0\nend\ntriangles\nFlat\n'
        static += ''.join(f'0 {x} {y} 0 0 0 1 0 0\n' for x, y in [(0, 0), (1, 0), (1, 1)])
        self.assertEqual(parse(static + 'end\n').nodes[0].name, 'Root')

    def test_diagnostics(self):
        for bad in (REF.replace('"Origin" -1', '"Origin" 17'),
                    REF.replace('"Tip joint" 4', '"Tip joint" 15'),
                    REF.replace('"Tip joint"', '"Origin"'),
                    REF.replace('1 17 .75', '1 99 .75'),
                    REF.replace('1 17 .75', '1 17 -1'),
                    REF.replace('1 17 .75', '1 17 nan'),
                    REF.replace('1 17 .75', '3 17 .75'),
                    REF.replace('4 0 0 0 0 0 1 .1 .2\n', ''),
                    REF.rstrip()[:-3], MOTION.replace('time 10', 'time 9'),
                    'version 1\nvertexanimation\nend', '\x00\x01'):
            with self.subTest(bad=bad[:40]), self.assertRaisesRegex(ValueError, 'sample.smd, line'):
                parse(bad)


class BlenderTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.object.select_all(action='DESELECT')
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        write(self.folder / 'model.smd', REF)
        write(self.folder / 'reach.smd', MOTION)
        write(self.folder / 'walk.smd', MOTION.replace('4 0 0 0 0 1.570796327', '3 0 0 0 0 0'))
        self.pixels = np.arange(8 * 8 * 4, dtype=np.uint8).reshape(8, 8, 4)
        self.pixels[:, :, 3] = 255
        (self.folder / 'textures').mkdir()
        (self.folder / 'textures/Body Skin.PNG').write_bytes(model._png(self.pixels))
        (self.folder / 'Eyes.png').write_bytes(model._png(self.pixels[::-1]))

    def load(self, *files, **settings):
        if len(files) == 1:
            kwargs = {'filepath': str(self.folder / files[0])}
        else:
            kwargs = {'directory': str(self.folder), 'files': [{'name': p} for p in files]}
        result = bpy.ops.wm.oras_smd_import(**kwargs, **settings)
        self.assertEqual(result, {'FINISHED'})
        return bpy.context.active_object

    def export(self, filename, mode, **settings):
        path = self.folder / filename
        self.assertEqual(bpy.ops.wm.oras_bch_export(filepath=str(path), output=mode, **settings), {'FINISHED'})
        return reader.read_files([path])

    def test_reference(self):
        rig = self.load('model.smd', global_scale=2)
        self.assertEqual(rig.type, 'ARMATURE')
        self.assertEqual(rig['oras_smd_up'], 'Y')
        self.assertIsNone(rig.animation_data)
        self.assertEqual(rig.data.bones['Tip joint'].parent.name, 'Origin')
        np.testing.assert_allclose(rig.data.bones['Tip joint'].head_local, (0, 0, 2), atol=1e-5)
        obj = rig.children[0]
        mesh = obj.data
        self.assertEqual(obj.find_armature(), rig)
        self.assertEqual((len(mesh.vertices), len(mesh.polygons), len(mesh.materials)), (4, 2, 2))
        self.assertEqual([p.material_index for p in mesh.polygons], [0, 1])
        np.testing.assert_allclose(mesh.vertices[2].co, (2, 0, 2))
        np.testing.assert_allclose(mesh.corner_normals[0].vector, (0, -1, 0), atol=1e-4)
        np.testing.assert_allclose(mesh.uv_layers[0].data[0].uv, (.1, .8))
        np.testing.assert_allclose(mesh.uv_layers[0].data[3].uv, (.3, .6))
        self.assertAlmostEqual(obj.vertex_groups['Origin'].weight(1), .25)
        self.assertAlmostEqual(obj.vertex_groups['Tip joint'].weight(1), .75)
        for mat in mesh.materials:
            image = mat.node_tree.nodes['ORAS Texture 0'].image
            self.assertTrue(image.packed_file)
        self.assertIn('wm.oras_smd_import', bpy.ops.wm.oras_smd_import.__doc__)

    def test_valve_v3_and_normals(self):
        rows = REF.replace('version 1', 'version 3').splitlines()
        start = rows.index('triangles')
        for i in range(start + 1, len(rows)):
            if rows[i][0].isdigit():
                if len(rows[i].split()) == 9:
                    rows[i] += ' 0'
                rows[i] += ' 1 .4 .6'
        write(self.folder / 'more.smd', '\n'.join(rows))
        rig = self.load('more.smd', up_axis='Z', pack_textures=False)
        mesh = rig.children[0].data
        self.assertEqual(len(mesh.uv_layers), 2)
        np.testing.assert_allclose(mesh.uv_layers[0].data[0].uv, (.1, .2))
        np.testing.assert_allclose(mesh.uv_layers[1].data[0].uv, (.4, .6))
        np.testing.assert_allclose(mesh.vertices[2].co, (1, 1, 0))
        np.testing.assert_allclose(mesh.corner_normals[0].vector, (0, 0, 1))
        self.assertIsNone(mesh.materials[0].node_tree.nodes['ORAS Texture 0'].image.packed_file)

    def test_motion_on_selected_mesh(self):
        rig = self.load('model.smd', global_scale=.5)
        bpy.context.view_layer.objects.active = rig.children[0]
        self.load('reach.smd', target='SELECTED', source_fps=30, loop=True)
        active = rig.animation_data.action
        self.assertEqual(active['oras_format'], 'SMD')
        self.assertTrue(active.use_fake_user and active.use_cyclic)
        self.assertEqual(active.frame_range[:], (1, 3))
        child = rig.pose.bones['Tip joint']
        root = rig.pose.bones['Origin']
        bpy.context.scene.frame_set(2)
        np.testing.assert_allclose(child.matrix.translation, (1, 0, .5), atol=1e-5)
        bpy.context.scene.frame_set(3)
        np.testing.assert_allclose(child.matrix.translation, (.5, 0, 0), atol=1e-5)
        local = root.matrix.inverted() @ child.matrix
        target = Matrix.LocRotScale(Vector((0, 1.5, 0)), Euler((.3, -.4, .2), 'XYZ'), None)
        np.testing.assert_allclose(local, target, atol=1e-5)
        n = len(bpy.data.actions)
        self.load('walk.smd', source_fps=15)
        self.assertEqual(len(bpy.data.actions), n + 1)
        self.assertEqual(rig.animation_data.action, active)
        self.assertEqual(bpy.context.scene.render.fps, 30)
        self.assertEqual(bpy.context.scene.frame_current, 3)

    def test_selected_rotation_modes(self):
        for mode in ('XYZ', 'ZYX', 'AXIS_ANGLE'):
            rig = self.load('model.smd')
            pb = rig.pose.bones['Tip joint']
            pb.rotation_mode = mode
            self.load('reach.smd')
            bpy.context.scene.frame_set(3)
            self.assertEqual(pb.rotation_mode, mode)
            local = pb.parent.matrix.inverted() @ pb.matrix
            np.testing.assert_allclose(local.to_3x3(), Euler((.3, -.4, .2), 'XYZ').to_matrix(), atol=1e-5)

    def test_standalone_and_retime(self):
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = 60, 1
        rig = self.load('reach.smd', target='NEW', source_fps=30, set_fps=False)
        self.assertFalse(rig.children)
        self.assertEqual(rig.animation_data.action.frame_range[:], (1, 5))
        scene.frame_set(5)
        np.testing.assert_allclose(rig.pose.bones['Origin'].matrix.translation, (4, 0, 0), atol=1e-5)

    def test_export_and_attach(self):
        rig = self.load('walk.smd', 'model.smd', 'reach.smd')
        self.assertEqual(rig.animation_data.action['oras_original_name'], 'reach')
        output = self.export('demo.bch', 'COMBINED', animation_source='ACTIVE')
        self.assertEqual(len(output.clips), 1)
        self.assertEqual(output.clips[0].samples, 3)
        np.testing.assert_allclose(output.clips[0].tracks['Origin'][2][0], [0, 2, 4], atol=1e-5)
        np.testing.assert_array_equal(output.images['Body_Skin'][0], self.pixels)
        self.assertEqual(len(output.models[0].meshes), 2)
        self.assertEqual(self.export('clip.gf1', 'GF1').clips[0].samples, 3)
        self.assertEqual(self.export('field.mm', 'MM').clips[0].samples, 3)
        self.export('demo.pt', 'PT')
        rig = self.load('model.smd', import_textures=False)
        self.assertEqual(self.export('demo.pc', 'PC').models[0].materials[0].textures[0], 'Body_Skin')
        tex = rig.children[0].data.materials[0].node_tree.nodes['ORAS Texture 0']
        self.assertIsNone(tex.image)
        bpy.ops.wm.oras_bch_import(filepath=str(self.folder / 'demo.pt'))
        self.assertTrue(tex.image.packed_file)
        bpy.ops.wm.oras_bch_import(filepath=str(self.folder / 'demo.pc'))
        other = bpy.context.active_object
        self.load('reach.smd')
        self.assertEqual(other.animation_data.action['oras_format'], 'SMD')

    def test_multiple_mesh_parts(self):
        write(self.folder / 'extra.smd', REF)
        rig = self.load('model.smd', 'extra.smd', 'reach.smd')
        self.assertEqual(len(rig.children), 2)
        self.assertEqual(rig.children[0].active_material, rig.children[1].active_material)
        self.assertEqual(len({c.find_armature() for c in rig.children}), 1)

    def test_missing_images_and_folder(self):
        custom = self.folder / 'images'
        custom.mkdir()
        (custom / 'eyes.PnG').write_bytes(model._png(self.pixels))
        write(self.folder / 'external.smd', REF.replace('Body Skin.tga', '../textures/Body Skin.PNG'))
        rig = self.load('external.smd', texture_directory=str(custom))
        m1, m2 = rig.children[0].data.materials
        self.assertIsNone(m1.node_tree.nodes['ORAS Texture 0'].image)
        self.assertTrue(m2.node_tree.nodes['ORAS Texture 0'].image.packed_file)

    def test_selected_mismatch_and_failure_cleanup(self):
        rig = self.load('model.smd')
        groups = [bpy.data.objects, bpy.data.images, bpy.data.armatures, bpy.data.materials, bpy.data.actions]
        before = list(map(len, groups))
        write(self.folder / 'wrong.smd', MOTION.replace('Tip joint', 'WrongBone'))
        with self.assertRaisesRegex(RuntimeError, "WrongBone"):
            self.load('wrong.smd')
        write(self.folder / 'wrong.smd', MOTION.replace('"Tip joint" 2', '"Tip joint" -1'))
        with self.assertRaisesRegex(RuntimeError, "different parent"):
            self.load('wrong.smd')
        write(self.folder / 'wrong.smd', REF.replace('17 0 1 0 0 0 0', '17 0 2 0 0 0 0'))
        with self.assertRaisesRegex(RuntimeError, "bind pose"):
            self.load('wrong.smd', target='SELECTED')
        write(self.folder / 'wrong.smd', MOTION.replace('time 10', 'time 9999999'))
        with self.assertRaisesRegex(RuntimeError, "frame limit"):
            self.load('model.smd', 'wrong.smd', set_fps=True)
        self.assertEqual(list(map(len, groups)), before)
        self.assertEqual(bpy.context.active_object, rig)
        self.assertTrue(rig.select_get())


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__('__main__'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.testsRun < 12:
        raise RuntimeError("SMD import tests failed")
