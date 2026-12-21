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


class UltraPlayerTests(unittest.TestCase):
    """Exercise the additional importer with synthetic data, including sparse slots."""

    @classmethod
    def setUpClass(cls):
        cls.archive, cls.model, cls.motion = (
            import_module(exporter.__name__ + '.ultra_' + name)
            for name in ('archive', 'model', 'motion'))

    def test_plain_garc(self):
        import io
        header = b'CRAG' + pack('<I8xI4x', 24, 80)
        offsets = b'OTAF' + pack('<IH2xII', 20, 2, 16, 0)
        records = b'BTAF' + pack('<II', 36, 1) + pack('<4I', 1, 0, 4, 3) + bytes(8)
        data = header + offsets + records + b'xyz\0'
        self.assertEqual(self.archive._member(io.BytesIO(data), 0, len(data), 1), b'xyz')
        with self.assertRaises(ValueError):
            self.archive._member(io.BytesIO(data), 0, len(data) - 1, 1)
        with self.assertRaises(ValueError):
            self.archive._member(io.BytesIO(data), 0, len(data), 2)

    def test_cm_and_mask(self):
        mask = bytearray(128 + 64)
        pack_into('<I', mask, 0, 0x15041213)
        pack_into('<I', mask, 24, 64)
        pack_into('<4H', mask, 104, 8, 8, 0x26, 1)
        mask[128:] = bytes([127]) * 64
        members = self.model.members(gf1.container(b'CM', [b'x', bytes(mask)]))
        rgba, fmt = self.model.texture(members[1])
        self.assertEqual(fmt, 8)
        np.testing.assert_array_equal(rgba[:, :, 3], 127)
        with self.assertRaises(ValueError):
            self.model.texture(mask[:-1])

    def test_gfl2_vertices(self):
        # Three float position and normal components, two UVs, byte joint and weight.
        regs = ((0x201, 0x117bb), (0x202, 0x40000000), (0x203, 1),
                (0x204, 0x43210), (0x205, 34 << 16), (0x242, 4), (0x2bb, 0x87410))
        commands = b''.join(pack('<II', value, 0xf0000 | reg) for reg, value in regs)
        raw = pack('<8fBB', 1, 2, 3, 0, 0, 1, 0.125, 0.75, 2, 255)
        attrs = self.model._vertices(commands, raw, 1)
        np.testing.assert_allclose(attrs[4][0], [0.125, 0.25])
        self.assertEqual(attrs[7][0, 0], 2)
        self.assertEqual(attrs[8][0, 0], 1)
        with self.assertRaises(ValueError):
            self.model._vertices(commands, raw[:-1], 1)

    def test_player_bank(self):
        # A blank first slot and one looping clip with a quantized Z translation.
        flags = (3 << 9) | (1 << 12) | (1 << 15) | (4 << 24)
        curve = pack('<fI2B2x4f4H', np.pi / 4, 2, 0, 2, 4, 1, 0, 0, 0, 0, 65535, 0)
        tracks = pack('<II8sII', 1, 8, b'\x05Waist', flags, len(curve)) + curve
        bank = pack('<3I', 2, 0, 8) + pack('<8I', 0x60000, 2, 0, 36, 32, 1, len(tracks), 68)
        bank += pack('<IH30x', 2, 1) + tracks
        clip, = self.motion.clips(bank, 'Test', 0)
        self.assertEqual((clip.slot, clip.samples, clip.loop), (2, 3, True))
        np.testing.assert_allclose(clip.tracks['Waist'][2][2], [1, 3, 5])
        np.testing.assert_allclose(clip.tracks['Waist'][1][0], [np.sqrt(0.5)], atol=1e-6)
        with self.assertRaisesRegex(ValueError, 'slot 1'):
            list(self.motion.clips(bank, 'Test', 1))
        with self.assertRaises(ValueError):
            list(self.motion.clips(bank[:-1], 'Test', 2))

    def test_reject_wrong_image(self):
        before = set(bpy.data.objects)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'empty.3ds'
            path.write_bytes(bytes(1024))
            with self.assertRaisesRegex(RuntimeError, 'plain Ultra Sun'):
                bpy.ops.wm.oras_ultra_player(filepath=str(path))
        self.assertEqual(before, set(bpy.data.objects))



class UltraAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = import_module(exporter.__name__ + '.ultra_assets')
        cls.ops = import_module(exporter.__name__ + '.ultra_ops')

    def test_filtered_roster(self):
        choices = {0: 'p1_base', 2: 'tr0001', 7: 'tr0001', 9: 'tr0002'}
        self.assertEqual(self.assets.selection('', choices), [0])
        self.assertEqual(self.assets.selection('all', choices), [0, 2, 7, 9])
        self.assertEqual(self.assets.selection('9,2-7,2', choices), [9, 2, 7])
        self.assertEqual(self.assets.selection('TR0001', choices), [2, 7])
        for bad in ('3', '7-2', 'unknown', '2,'):
            with self.assertRaises(ValueError):
                self.assets.selection(bad, choices)

    def test_form_directory(self):
        table = pack('<HBBHBB', 0, 1, 1, 1, 3, 7)
        self.assertEqual(self.assets.form_index(table, 2, 2), 3)
        for args in ((0, 0), (1, 1), (2, 3), (809, 0)):
            with self.assertRaises(ValueError):
                self.assets.form_index(table, *args)

    def test_separate_motion(self):
        from types import SimpleNamespace
        opt = SimpleNamespace(motion='ALL', slot=1, root_motion=False)
        tracks = pack('<II8sII', 1, 8, b'\x05Waist', 2 << 18, 0)
        part = pack('<11I', 0x60000, 3, 0, 36, 44, 1, len(tracks), 80, 3, 4, 80 + len(tracks))
        part += pack('<IH30x', 2, 1) + tracks + bytes(4)
        bank = gf1.container(b'PC', [b'', part, b'', part])
        clips = self.assets.separate_clips(bank, opt, {'Waist'}, 'Test')
        self.assertEqual([c.slot for c in clips], [2, 4])
        with self.assertRaisesRegex(ValueError, "compatible"):
            self.assets.separate_clips(bank, opt, {'Head'}, 'Test')
        opt.motion = 'IDLE'
        self.assertEqual(len(self.assets.separate_clips(part, opt, {'Waist'}, 'Test')), 1)
        self.assertIsNone(self.assets.separate_clips(gf1.container(b'PC', [b'abcd']), opt, set(), 'Test'))

    def test_terrain_table(self):
        table = pack('<II12xH10xH10xH10x', 3, 1, 3, 0xffff, 42)
        self.assertEqual(self.assets.tile_ids(gf1.container(b'TR', [table])), [3, 42])
        with self.assertRaises(ValueError):
            self.assets.tile_ids(gf1.container(b'TR', [table[:22]], alignment=1))

    def test_attachment_bones(self):
        from types import SimpleNamespace
        # Use the same import as the decoder to exercise its bone representation.
        bone = self.assets.gf.bch.Bone
        base = [bone('Root'), bone('Head', 0, translation=(0, 10, 0))]
        part = [bone('Head_attach'), bone('Hat', 0)]
        mapping = self.ops.ultra_player._bind(base, part)
        self.assertEqual(mapping, [1, 2])
        self.assertEqual(base[2].parent, 1)
        mount = self.ops.ultra_player._mount(base, part, mapping)
        np.testing.assert_allclose(mount[:3, 3], [0, 10, 0], atol=0.0001)
        op = SimpleNamespace(variant='FIELD', player='FEMALE', category='CLOTHING', part='Hat')
        self.assertEqual(self.ops._archive(op), 221)
        op.part = 'Legs'
        self.assertEqual(self.ops._archive(op), 222)

    def test_flim_layout(self):
        pixels = bytes(range(64))
        data = pixels + pack('<4sHHII4x4sIHHHBBI', b'FLIM', 0xfeff, 20, 0, 104,
                             b'imag', 16, 8, 4, 128, 1, 4, 64)
        header = pack('<4sHHIII4sHHI4I4sHH', b'SARC', 20, 0xfeff, 64 + len(data), 64, 0,
                      b'SFAT', 12, 1, 101, 0, 0x1000000, 0, len(data), b'SFNT', 8, 0)
        archive = header + b'icon\0\0\0\0' + data
        image, = self.assets.resources(archive, 'Test')
        self.assertEqual(image.model.name, 'icon')
        rgba, fmt = image.textures['icon']
        self.assertEqual((rgba.shape, fmt), ((4, 8, 4), 8))
        self.assertEqual(int(rgba[0, 0, 3]), 21)
        with self.assertRaises(ValueError):
            list(self.assets.layout_images(archive[:-1]))

    def test_loose_texture_and_rollback(self):
        def texture(name):
            tile = bytearray(128 + 64)
            pack_into('<II8s', tile, 0, 0x15041213, 1, b'texture')
            pack_into('<I', tile, 24, 64)
            pack_into('<64sHHH', tile, 40, name, 8, 8, 0x26)
            tile[128:] = bytes(range(64))
            return bytes(tile)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'test.pc'
            call = bpy.ops.wm.oras_ultra_assets
            path.write_bytes(gf1.container(b'PC', [texture(b'good.tga'), texture(b'bad.tga')[:-1]], alignment=1))
            before = set(bpy.data.objects), set(bpy.data.images), set(bpy.data.materials)
            with self.assertRaisesRegex(RuntimeError, 'Truncated'):
                call(filepath=str(path), category='FILE')
            self.assertEqual(before, (set(bpy.data.objects), set(bpy.data.images), set(bpy.data.materials)))
            path.write_bytes(lz_literals(texture(b'panel.tga'), 17))
            self.assertEqual(call(filepath=str(path), category='FILE'), {'FINISHED'})
            obj = bpy.context.view_layer.objects.active
            self.assertEqual(len(obj.data.polygons), 2)
            image = obj.active_material.node_tree.nodes['ORAS Texture 0'].image
            self.assertTrue(image.packed_file)
            self.assertEqual(image['oras_name'], 'panel')
            self.assertTrue(obj.active_material['oras_cutout'])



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
