# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run in background Blender with factory startup. Everything is generated in memory or a temporary directory."""

from pathlib import Path
from struct import pack_into, unpack_from
import tempfile
import unittest

import bpy
import numpy as np

try:
    from bl_operators import oras_bch as exporter
except ImportError:
    # Optional extension installed in stock Blender.
    import sys
    exporter = next(mod for name, mod in sys.modules.items() if name.endswith('.oras_bch') or name == 'oras_bch')

from importlib import import_module
geometry, gf1, slots, texture = (import_module(exporter.__name__ + '.' + name)
                                 for name in ('geometry', 'gf1', 'slots', 'texture'))


def clip(duration, animate=False):
    x = range(duration + 1) if animate else [0] * (duration + 1)
    return gf1.encode_clip(duration, [(x, [0] * len(x), [0] * len(x), *([None] * 6))])


def make_pack():
    root = gf1.Joint('Origin', -1, 0, (0, 0, 0), (0, 0, 0, 1))
    return gf1.new_pack([root], 0, [clip(10), b'', clip(20)])


class BinaryTests(unittest.TestCase):
    def test_index_width_and_samples(self):
        for n in (1, 255, 256, 340):
            data = clip(n, True)
            self.assertEqual(unpack_from('<HH', data), (7, n))
            self.assertEqual((data[4] >> 6) | ((data[5] & 1) << 2), 6)
            offset = 8 if n > 255 else 7
            fmt = 'H' if n > 255 else 'B'
            self.assertEqual(unpack_from(f'<{n}{fmt}', data, offset), (n - 1, *range(1, n)))
            self.assertEqual(unpack_from(f'<{n + 1}f', data, -4 * (n + 1)), tuple(range(n + 1)))

    def test_sparse_slots_and_companions(self):
        raw = make_pack()
        for kind in (b'PB', b'BS', b'PK', b'MM'):
            for alignment in (4, 128):
                with self.subTest(kind=kind, alignment=alignment):
                    entries = [raw, b'other data', b'keep this too']
                    if kind == b'MM':
                        entries.insert(0, b'BCH\0model')
                    src = gf1.Template(gf1.container(kind, entries, alignment))
                    dst = gf1.Template(src.replace({1: clip(340, True)}))
                    self.assertEqual(src.replace({1: src.original(1)}), src.data)
                    self.assertEqual(dst.original(3), src.original(3))
                    self.assertEqual(dst.slots[2], 0)
                    self.assertEqual(dst.original(1), clip(340, True))
                    self.assertEqual(dst.joints, src.joints)
                    self.assertEqual(dst.data[dst.end:], src.data[src.end:])
                    self.assertEqual(dst.offsets[-1], len(dst.data))
                    if kind == b'MM':
                        self.assertEqual(dst.data[dst.offsets[0]:dst.start], src.data[src.offsets[0]:src.start])
                    with self.assertRaises(ValueError):
                        src.replace({2: clip(5)})

    def test_aliased_slots(self):
        raw = bytearray(make_pack())
        pack_into('<I', raw, 12, unpack_from('<I', raw, 8)[0])
        src = gf1.Template(bytes(raw))
        dest = gf1.Template(src.replace({2: clip(90, True)}))
        self.assertEqual(dest.original(1), src.original(1))
        self.assertEqual(dest.original(2), clip(90, True))
        self.assertEqual(dest.original(3), src.original(3))

    def test_reject_invalid_headers(self):
        for data in (b'', b'BS\x00\x00', b'BCH\0\x21', make_pack()[:-1], bytes(4096)):
            with self.assertRaises(ValueError):
                slots.inspect(data, 1)

    def test_palettes_and_weights(self):
        weights = geometry.quantize([(i, 1.0) for i in range(6)])
        self.assertEqual(len(weights), 4)
        self.assertEqual(sum(w for _, w in weights), 100)
        triangles = [[((i, j) + (0,) * 12, ((i, 100),)) for j in range(3)] for i in range(22)]
        batches = list(geometry.batches('Test', 0, triangles))
        self.assertEqual([len(b.palette) for b in batches], [20, 2])
        self.assertEqual(sum(len(b.indices) for b in batches), 66)

    def test_texture_tiling(self):
        img = np.arange(8 * 16 * 4, dtype=np.uint8).reshape(8, 16, 4)
        for fmt, bits in ((0, 32), (1, 24), (2, 16), (3, 16), (4, 16), (12, 4), (13, 8)):
            encoded = texture.encode_pixels(img, fmt)
            self.assertEqual(len(encoded), 16 * bits)
        self.assertEqual(texture.encode_pixels(img, 0)[:12], bytes([3, 2, 1, 0, 7, 6, 5, 4, 67, 66, 65, 64]))
        with self.assertRaises(ValueError):
            texture.encode_pixels(img[:, :9], 0)


class OperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Reloading factory preferences here would disable the installed extension.
        bpy.ops.object.select_all(action='DESELECT')
        bpy.ops.mesh.primitive_cube_add()
        cube = bpy.context.object
        bpy.ops.object.armature_add()
        cls.rig = rig = bpy.context.object
        rig.data.bones[0].name = 'Origin'
        cube.modifiers.new('Skin', 'ARMATURE').object = rig
        cube.vertex_groups.new(name='Origin').add(list(range(8)), 1.0, 'REPLACE')
        bone = rig.pose.bones[0]
        for frame, value in ((1, 0), (31, 3)):
            bone.location.x = value
            bone.keyframe_insert(data_path='location', frame=frame)
        rig.animation_data.action.name = 'Wave'
        rig.animation_data.action.use_cyclic = True
        scene = bpy.context.scene
        scene.render.fps = 30
        scene.frame_start, scene.frame_end = 1, 31
        scene.frame_set(7, subframe=0.25)

    def export(self, path, output, **kw):
        def state():
            sc = bpy.context.scene
            return (sc.frame_current, sc.frame_subframe, self.rig.animation_data.action.name,
                    len(bpy.data.actions), len(bpy.data.objects), len(bpy.data.armatures))
        before = state()
        result = bpy.ops.wm.oras_bch_export(filepath=str(path), output=output, **kw)
        self.assertEqual(state(), before)
        self.assertEqual(result, {'FINISHED'})
        return path.read_bytes()

    def test_motion_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'original.pb'
            src = gf1.container(b'PB', [make_pack(), b'events'], 4)
            path.write_bytes(src)
            dest = Path(folder) / 'new.pb'
            data = self.export(dest, 'TEMPLATE', template_file=str(path))
            self.assertEqual(path.read_bytes(), src)
            self.assertEqual(unpack_from('<H', gf1.Template(data).original(1), 2)[0], 10)
            self.assertEqual(gf1.Template(data).original(3), clip(20))
            data = self.export(dest, 'TEMPLATE', template_file=str(path), fit_duration=False)
            self.assertEqual(unpack_from('<H', gf1.Template(data).original(1), 2)[0], 30)
            self.assertTrue(data.endswith(b'events\0\0'))
            with self.assertRaisesRegex(RuntimeError, 'preserve the original'):
                self.export(path, 'TEMPLATE', template_file=str(path))
            self.assertEqual(path.read_bytes(), src)

    def test_bch_model_and_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / 'source.bch'
            data = self.export(src, 'COMBINED', animation_source='ALL', action_filter='wav')
            self.assertEqual(data[:6], b'BCH\0!!')
            original = slots.BCHSlots(data)
            self.assertEqual(original.read(1)[1:], ('Wave', True, 30, ['Origin']))
            self.assertEqual([unpack_from('<I', original.content, 12 * i + 4)[0] for i in (0, 1, 3, 8)],
                             [1, 1, 1, 1])
            path = Path(folder) / 'new.bch'
            new = slots.BCHSlots(self.export(path, 'TEMPLATE', template_file=str(src), animation_source='SCENE'))
            self.assertEqual(new.read(1), original.read(1))
            self.assertEqual(new.raw, original.raw)
            self.assertEqual(new.commands, original.commands)
            self.assertGreater(len(new.content), len(original.content))

    def test_mm_and_separate_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            mm = gf1.Template(self.export(d / 'field.mm', 'MM'))
            raw = self.export(d / 'out.gf1', 'GF1', animation_source='SCENE')
            self.assertEqual(mm.block, raw)
            for mode, name in (('PC', 'asset.pc'), ('PT', 'asset.pt')):
                data = self.export(d / name, mode)
                self.assertEqual(data[:2], mode.encode())
                offset = unpack_from('<I', data, 4)[0]
                self.assertEqual(data[offset:offset + 4], b'BCH\0')


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__('__main__'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful() or result.testsRun < 9:
        raise RuntimeError('ORAS exporter tests failed')
