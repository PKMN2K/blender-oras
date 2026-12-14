# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run headless in the fork or with the ORAS extension enabled. No game data needed."""

from importlib import import_module
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import sys
import unittest

import bpy
import numpy as np


try:
    from bl_operators import oras_bch as exporter
except ImportError:
    exporter = next(mod for name, mod in sys.modules.items() if name.endswith('.oras_bch') or name == 'oras_bch')


bch, gf1, reader, read_motion, read_pica, texture = (
    import_module(exporter.__name__ + '.' + m)
    for m in ('bch', 'gf1', 'read_assets', 'read_motion', 'read_pica', 'texture'))


def raw_motion(name='Tip'):
    root = gf1.Joint('Origin', -1, 0, (0, 0, 0), (0, 0, 0, 1))
    child = gf1.Joint(name, 0, 0, (0, 2, 0), (0, 0, 0, 1))
    animated = ([0, 1, 2], [2, 2, 2], [0, 0, 0]) + (None,) * 6
    clip = gf1.encode_clip(2, [(None,) * 9, animated])
    return gf1.new_pack([root, child], 0, [clip, b'', clip])


def lz_literals(data, magic):
    return pack('<I', (len(data) << 8) | magic) + b''.join(
        b'\0' + data[i:i + 8] for i in range(0, len(data), 8))


class FormatTests(unittest.TestCase):
    def test_lz(self):
        for kind in (16, 17):
            data = raw_motion()
            self.assertEqual(reader.decompress(lz_literals(data, kind)), data)
            with self.assertRaises(ValueError):
                reader.decompress(lz_literals(data, kind)[:-2])
        self.assertEqual(reader.decompress(b'\x10\x09\0\0\x10abc\x30\x02'), b'abcabcabc')
        self.assertEqual(reader.decompress(b'\x11\x09\0\0\x10abc\x50\x02'), b'abcabcabc')

    def test_narrow_and_wide_gf1(self):
        for n in (2, 255, 256, 512):
            axes = (list(range(n + 1)), [0] * (n + 1), [1] * (n + 1)) + (None,) * 6
            raw = gf1.encode_clip(n, [axes])
            count, tracks = read_motion._decode(raw, [gf1.Template(raw_motion()).joints[0]])
            self.assertEqual(count, n + 1)
            np.testing.assert_array_equal(tracks['Origin'][2][0], np.arange(n + 1))

    def test_hermite_and_step(self):
        # Two keys with distinct incoming/outgoing tangents at t = 0 and 2.
        channel = read_motion._channel([0, 2], [0, 2], 3, 2, [0, 0], [2, 0])
        np.testing.assert_allclose(channel, [0, 1.5, 2])
        np.testing.assert_allclose(read_motion._channel([0, 2], [0, 2], 3, 0), [0, 0, 2])
        # Raw GF1 Hermite X and two zero constants, rotation and scale omitted.
        codes = [0, 0, 7, 0, 0, 1, 1]
        octals = sum(v << (3 * i) for i, v in enumerate(codes)).to_bytes(3, 'little')
        data = pack('<HH', 7, 2) + octals + b'\0' + pack('<4f', 0, 2, 2, 0)
        _, tracks = read_motion._decode(data, [gf1.Template(raw_motion()).joints[0]])
        np.testing.assert_allclose(tracks['Origin'][2][0], channel)

    def test_bch_scalar_curve_formats(self):
        pairs = [(pack('<4f', 0, 1, 0, 0), pack('<4f', 2, 3, 0, 0)),
                 (pack('<Ihh', 4096, 0, 0), pack('<Ihh', 3 * 4096 + 2, 0, 0)),
                 (pack('<BH3x', 0, 1), pack('<BH3x', 2, 3)),
                 (pack('<3f', 0, 1, 0), pack('<3f', 2, 3, 0)),
                 (pack('<HHh', 0, 1, 0), pack('<HHh', 64, 3, 0)),
                 (pack('<I', 256), pack('<I', 3 * 256 + 2)),
                 (pack('<2f', 0, 1), pack('<2f', 2, 3)),
                 (pack('<I', 4096), pack('<I', 3 * 4096 + 2))]
        for kind, (first, last) in enumerate(pairs):
            data = bytes(12) + pack('<BBH4fI', 1, kind, 2, 1, 0, 1, 0.5, 36) + first + last
            np.testing.assert_allclose(read_motion._curve(data, 0, 3), [1, 2, 3])

    def test_tiled_pixels(self):
        a = np.zeros((16, 32, 4), np.uint8)
        a[:8, :, 0], a[:, :16, 1], a[:, ::2, 3] = 255, 255, 255
        for fmt in (0, 1, 2, 3, 4, 12, 13):
            out = read_pica.decode(texture.encode_pixels(a, fmt), fmt, 32, 16)
            np.testing.assert_allclose(out[:, :, :3], a[:, :, :3], atol=3 if fmt >= 12 else 0)
            if fmt in (0, 2, 4, 13):
                np.testing.assert_array_equal(out[:, :, 3], a[:, :, 3])
        for fmt in range(5, 12):
            size = (128, 128, 64, 64, 64, 32, 32)[fmt - 5]
            self.assertEqual(read_pica.decode(bytes(size), fmt, 8, 8).shape, (8, 8, 4))

    def test_bad_container(self):
        bad = bytearray(gf1.container(b'PB', [raw_motion()]))
        pack_into('<I', bad, 4, len(bad) + 1)
        with self.assertRaises(ValueError):
            list(reader.parts(bad))


class ImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        bpy.ops.object.select_all(action='DESELECT')
        bpy.ops.mesh.primitive_cube_add()
        mesh = bpy.context.object
        bpy.ops.object.armature_add()
        rig = bpy.context.object
        rig.data.bones[0].name = "Origin"
        bpy.ops.object.mode_set(mode='EDIT')
        child = rig.data.edit_bones.new('Tip')
        child.head, child.tail = (0, 0, 2), (0, 0, 3)
        child.parent = rig.data.edit_bones['Origin']
        bpy.ops.object.mode_set(mode='OBJECT')
        mesh.modifiers.new('Skin', 'ARMATURE').object = rig
        mesh.vertex_groups.new(name='Tip').add(list(range(8)), 1.0, 'REPLACE')
        mat = bpy.data.materials.new('Fabric')
        mat.diffuse_color = (0.12, 0.43, 0.28, 1)
        mesh.data.materials.append(mat)
        b = rig.pose.bones['Tip']
        for frame, x in ((1, 0), (4, 2)):
            b.location.x = x
            b.keyframe_insert(data_path='location', frame=frame)
        rig.animation_data.action.name = 'Reach'
        rig.animation_data.action.use_cyclic = True
        bpy.context.scene.render.fps = 30
        for mode, name in (('PC', 'model.bin'), ('PT', 'images.pt'), ('COMBINED', 'all.bch'),
                           ('MM', 'field.mm'), ('ANIMATIONS', 'animation.bch')):
            bpy.ops.wm.oras_bch_export(filepath=str(cls.folder / name), output=mode)
        for kind in ('pb', 'pk', 'bs'):
            data = gf1.container(kind.upper().encode(), [raw_motion(), b'companion'])
            (cls.folder / ('moves.' + kind)).write_bytes(data)
        (cls.folder / 'wrong.gf1').write_bytes(raw_motion('WrongBone'))
        (cls.folder / 'motion.gf1').write_bytes(raw_motion())
        (cls.folder / 'compressed.bin').write_bytes(lz_literals((cls.folder / 'model.bin').read_bytes(), 17))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        bpy.ops.object.select_all(action='DESELECT')

    def load(self, *names, **kw):
        result = bpy.ops.wm.oras_bch_import(directory=str(self.folder), files=[{'name': x} for x in names], **kw)
        self.assertEqual(result, {'FINISHED'})
        return bpy.context.active_object

    def test_combined_and_lossless_texture(self):
        rig = self.load('all.bch')
        self.assertEqual(len(rig.data.bones), 2)
        mesh = rig.children[0]
        self.assertEqual(len(mesh.data.polygons), 12)
        self.assertEqual(mesh.vertex_groups[0].name, 'Tip')
        self.assertEqual(rig.animation_data.action.frame_range[:], (1, 4))
        self.assertTrue(rig.animation_data.action.use_cyclic)
        bpy.context.scene.frame_set(4)
        self.assertAlmostEqual(rig.pose.bones['Tip'].location.x, 2, places=4)
        out = self.folder / 'again.bch'
        bpy.ops.wm.oras_bch_export(filepath=str(out), output='COMBINED')
        original, second = [reader.read_files([f]) for f in (self.folder / 'all.bch', out)]
        self.assertEqual(set(original.images), set(second.images))
        for name, (pixels, fmt) in original.images.items():
            np.testing.assert_array_equal(pixels, second.images[name][0])

    def test_companions(self):
        rig = self.load('moves.pk', 'images.pt', 'compressed.bin', motion_slot=3)
        self.assertEqual(rig.animation_data.action['oras_slot'], 3)
        self.assertTrue(rig.animation_data.action.use_fake_user)
        self.assertEqual(rig.animation_data.action['oras_format'], 'GF1')
        image = rig.children[0].data.materials[0].node_tree.nodes['ORAS Texture 0'].image
        self.assertTrue(image.packed_file)
        self.assertTrue(image['oras_name'])

    def test_later_binding(self):
        rig = self.load('model.bin')
        node = rig.children[0].data.materials[0].node_tree.nodes['ORAS Texture 0']
        self.assertIsNone(node.image)
        self.load('images.pt')
        self.assertTrue(node.image.packed_file)
        self.load('animation.bch')
        first = rig.animation_data.action
        self.load('moves.bs')
        self.assertEqual(rig.animation_data.action, first)

    def test_skeleton_from_raw(self):
        rig = self.load('motion.gf1')
        self.assertEqual(len(rig.data.bones), 2)
        self.assertEqual(rig.animation_data.action['oras_slot'], 1)
        bpy.context.scene.frame_set(3)
        self.assertAlmostEqual(rig.pose.bones['Tip'].location.x, 2, places=5)

    def test_mm(self):
        rig = self.load('field.mm')
        self.assertEqual(rig.animation_data.action['oras_format'], 'GF1')
        self.assertEqual(len(rig.children), 1)

    def test_rollback_mismatch(self):
        old = [len(group) for group in (bpy.data.objects, bpy.data.actions, bpy.data.images, bpy.data.materials)]
        with self.assertRaisesRegex(RuntimeError, 'WrongBone'):
            self.load('model.bin', 'images.pt', 'wrong.gf1')
        self.assertEqual(old, [len(group) for group in (bpy.data.objects, bpy.data.actions, bpy.data.images, bpy.data.materials)])

    def test_skip_empty_slot(self):
        with self.assertRaisesRegex(RuntimeError, 'slot'):
            self.load('moves.pb', motion_slot=2)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__('__main__'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.testsRun < 13:
        raise RuntimeError("ORAS import tests failed")
