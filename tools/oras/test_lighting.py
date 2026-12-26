# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Synthetic tests. No game data or internet connection required."""

from importlib import import_module
import json
from pathlib import Path
from struct import pack_into
import sys
from tempfile import TemporaryDirectory
import unittest

import bpy
import numpy as np

try:
    from bl_operators import oras_bch as package
except ImportError:
    package = next(m for k, m in sys.modules.items() if k.endswith('.oras_bch') or k == 'oras_bch')


table, retail, reader, export, model, lighting_ops = (
    import_module(package.__name__ + '.' + name)
    for name in ('light_table', 'retail', 'read_assets', 'export', 'import_model', 'lighting_ops'))


def curve():
    return 'Test curve', tuple((i * 13) | ((i % 15) << 12) | ((i % 2) << 23) for i in range(256))


class TableTests(unittest.TestCase):
    def test_endpoints_and_sign(self):
        self.assertEqual(table.decode(0x7fffff), (1, 1))
        self.assertEqual(table.decode(0xfff000), (0, -1))
        self.assertEqual(table.decode(0x800000), (0, 0))

    def test_signed_lookup(self):
        _, words = curve()
        for v, index, delta in ((-1, 128, 0), (-.5 / 128, 255, .5), (0, 0, 0),
                                (1, 127, 1), (128.5 / 128, 127, 1.5)):
            expected = index * 13 / 4095 + delta * (-1 if index % 2 else 1) * (index % 15) / 2047
            self.assertAlmostEqual(table.sample(words, v), expected)

    def test_resolve_command_and_reject_incomplete(self):
        h = object.__new__(reader.H3D)
        h.root = 16
        h.data = bytearray(2048)
        h.string_range = 400, 430
        h.data[400:410] = b'Set\0Curve\0'
        # Set dictionary, one sampler record, command pointer, material keys.
        pack_into('<II', h.data, h.root + 48, 88, 1)
        pack_into('<I', h.data, 88, 96)
        pack_into('<III', h.data, 96, 112, 1, 400)
        pack_into('<IIII', h.data, 112, 0, 512, 258, 404)
        pack_into('<I', h.data, 128 + 0xe0, 400)
        pack_into('<I', h.data, 128 + 0xf8, 404)
        _, words = curve()
        pack_into('<257I', h.data, 512, words[0], (255 << 20) | 0xf01c8, *words[1:])
        self.assertEqual(table.read(h, 128), (('Curve', words), None, None))
        h._reflection_data.clear()
        pack_into('<I', h.data, 120, 2)
        self.assertFalse(table.read(h, 128))


class PreviewTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_homefile(use_empty=True)
        bpy.ops.mesh.primitive_plane_add()
        self.obj = bpy.context.object
        spec = reader.Material('Face', ('Pigment', '', ''), '1@PokePack', (2, 2) * 3,
                               (0, 1, 1, 0, 0, 0) * 3, True, reflection=(curve(), None, None))
        self.mat = model._material(spec, {}, set())
        self.obj.data.materials.append(self.mat)
        self.tree = self.mat.node_tree

    def test_reversible(self):
        original = {n.name for n in self.tree.nodes}
        before = self.mat['oras_tev'], self.mat['oras_colors']
        for mode in ('POKEMON', 'FIELD', 'TRAINER', 'PROP'):
            self.assertEqual(bpy.ops.wm.oras_lighting(mode=mode), {'FINISHED'})
            self.assertTrue(self.tree.nodes['ORAS lighting'].is_active_output)
        self.assertEqual(bpy.ops.wm.oras_lighting(mode='REMOVE'), {'FINISHED'})
        self.assertEqual(original, {n.name for n in self.tree.nodes})
        self.assertTrue(next(n for n in self.tree.nodes if n.type == 'OUTPUT_MATERIAL').is_active_output)
        self.assertEqual(before, (self.mat['oras_tev'], self.mat['oras_colors']))

    def test_display(self):
        scene = bpy.context.scene
        scene.view_settings.exposure = 1.5
        before = scene.view_settings.view_transform, scene.render.dither_intensity
        retail.display(scene)
        retail.display(scene)
        self.assertEqual(scene.view_settings.view_transform, 'Standard')
        self.assertEqual(scene.render.dither_intensity, 0)
        retail.display(scene, True)
        self.assertEqual(scene.view_settings.exposure, 1.5)
        self.assertEqual(before, (scene.view_settings.view_transform, scene.render.dither_intensity))

    def test_no_companion_then_attach(self):
        m = self.mat
        retail.apply(m, None, set())
        img = model.images({'Pigment': (np.full((8, 8, 4), 175, np.uint8), 0)})['Pigment']
        self.assertEqual(model.attach([m], {'Pigment': img}), 1)
        retail.apply(m, None, set())
        preview = self.tree.nodes['ORAS light sampler 0'].image
        self.assertTrue(preview.colorspace_settings.is_data)
        self.assertIsNotNone(preview.packed_file)
        self.assertFalse(img.colorspace_settings.is_data)
        self.assertEqual(export._material_source(m)[0].image, img)
        self.assertEqual(preview['oras_raw_source'], img)
        count = len(bpy.data.images)
        retail.apply(m, None, set())
        self.assertEqual(count, len(bpy.data.images))

    def test_base_colour_upload_and_cache(self):
        pixels = np.arange(256, dtype=np.uint8).reshape(16, 16)
        rgba = np.stack([pixels, pixels, pixels, 255 - pixels], axis=-1)
        src = model.images({'Pigment': (rgba, 0)})['Pigment']
        original = src.packed_file.data
        model.attach([self.mat], {'Pigment': src})
        retail.apply(self.mat, None, set())
        preview = self.tree.nodes['ORAS light sampler 0'].image
        self.assertEqual(src.packed_file.data, original)
        self.assertEqual(export._material_source(self.mat)[0].image, src)
        # Exercise the packed copy. A stale packed file can look correct until
        # the first reload, then silently revert to eight bits per channel.
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'sampler.png'
            path.write_bytes(preview.packed_file.data)
            saved = bpy.data.images.load(str(path))
            saved.colorspace_settings.name = 'Non-Color'
            saved.alpha_mode = 'CHANNEL_PACKED'
            values = np.rint(np.array(saved.pixels[:]) * 255).reshape(16, 16, 4)
            bpy.data.images.remove(saved)
        five = (pixels & 248) | (pixels >> 5)
        six = (pixels & 252) | (pixels >> 6)
        np.testing.assert_array_equal(values[::-1], np.stack([five, six, five, 255 - pixels], axis=-1))
        graph = retail.Preview(self.mat, None, set())
        graph.family = 'POKEMON'
        self.assertEqual(graph.image(src, 0), preview)
        full = graph.image(src, 2)
        self.assertNotEqual(full, preview)
        np.testing.assert_array_equal(np.rint(np.array(full.pixels[:]) * 255).reshape(16, 16, 4)[::-1], rgba)
        graph.family = 'TRAINER'
        self.assertEqual(graph.image(src, 0), full)

    def test_mirror_filter_on_one_axis(self):
        img = model.images({'Pigment': (np.full((8, 16, 4), 255, np.uint8), 0)})['Pigment']
        model.attach([self.mat], {'Pigment': img})
        for wrap, axis, size in [((3, 2), 0, 16), ((2, 3), 1, 8)]:
            self.mat['oras_wrap'] = list(wrap + (2, 2) * 2)
            retail.apply(self.mat, None, set())
            texture = self.tree.nodes['ORAS light sampler 0']
            self.assertEqual(texture.extension, 'REPEAT')
            vector = texture.inputs[0].links[0].from_node
            limit = vector.inputs[axis].links[0].from_node
            self.assertEqual(limit.type, 'CLAMP')
            self.assertAlmostEqual(limit.inputs['Min'].default_value, .5 / size)
            self.assertAlmostEqual(limit.inputs['Max'].default_value, 1 - .5 / size)
            self.assertNotEqual(vector.inputs[1 - axis].links[0].from_node.type, 'CLAMP')
        self.mat['oras_wrap'] = [2, 2] * 3
        retail.apply(self.mat, None, set())
        self.assertNotIn('ORAS mirror edge 0', self.tree.nodes)

    def test_unrecognized(self):
        self.mat['oras_shader'] = 'CustomEffect'
        self.assertFalse(retail.apply(self.mat, None, set()))
        self.assertNotIn('oras_retail', self.mat)
        self.mat['oras_lighting'] = 'Field'
        self.assertEqual(retail.profile(self.mat), 'FIELD')

    def test_estimate(self):
        del self.mat['oras_reflection']
        warnings = set()
        retail.apply(self.mat, None, warnings)
        self.assertTrue(warnings)
        self.assertEqual(self.mat['oras_light_status'], 'Estimated curve')

    def test_alpha_and_buffer(self):
        # Use a flat sampler, copy it to the delayed buffer, then read it.
        m = self.mat
        step = [0x000f000f, 0, 0, 0, 0]
        m['oras_tev'] = json.dumps(dict(constants=0, update=0x1100, alpha=0x8061, buffer=0,
            stages=[[0x30003, 0, 0, 0, 0], [0x10001, 0, 0, 0, 0], [0xd000d, 0, 0, 0, 0], step, step, step]))
        retail.apply(m, None, set())
        self.assertIn('PICA Alpha Test', self.tree.nodes)
        self.assertEqual(self.tree.nodes['PICA Alpha Test'].operation, 'GREATER_THAN')
        self.assertEqual(self.tree.nodes['ORAS lighting'].inputs[0].links[0].from_node.type, 'MIX_SHADER')

    def test_render_signed_table(self):
        # Sample the actual Cycles shader at two positions in every signed bin.
        g = retail.Preview(self.mat, None, set())
        u = g.split(g.node('TexCoord').outputs['Generated'])[0]
        index = g.scalar('FLOOR', g.scalar('MULTIPLY', u, 512))
        value = g.response(g.scalar('MULTIPLY_ADD', index, 1 / 256, -1))
        emission = g.node('Emission')
        g.put(emission.inputs[0], value)
        output = g.node('OutputMaterial')
        output.is_active_output = True
        g.put(output.inputs[0], emission.outputs[0])
        bpy.ops.object.camera_add(location=(0, 0, 2))
        scene = bpy.context.scene
        scene.camera = bpy.context.object
        scene.camera.data.type = 'ORTHO'
        scene.camera.data.ortho_scale = 2
        scene.render.engine = 'CYCLES'
        scene.cycles.samples, scene.cycles.use_denoising = 1, False
        scene.cycles.pixel_filter_type = 'BOX'
        scene.render.filter_size = .01
        scene.render.resolution_x, scene.render.resolution_y = 512, 4
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = 'OPEN_EXR'
        scene.render.image_settings.color_depth = '32'
        with TemporaryDirectory() as temp:
            path = str(Path(temp) / 'lookup.exr')
            scene.render.filepath = path
            bpy.ops.render.render(write_still=True)
            image = bpy.data.images.load(path)
            values = np.array(image.pixels[:]).reshape((4, 512, 4))[2, :, :3]
            bpy.data.images.remove(image)
        _, words = curve()
        ref = np.clip([table.sample(words, i / 256 - 1) for i in range(512)], 0, 1)
        for channel in values.T:
            np.testing.assert_allclose(channel, ref, atol=1e-6)


if __name__ == '__main__':
    result = unittest.main(argv=[sys.argv[0]], exit=False, verbosity=2).result
    if not result.wasSuccessful() or result.testsRun < 12:
        raise RuntimeError("ORAS lighting tests failed")
