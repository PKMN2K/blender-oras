# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for the ORAS Grease Pencil TrueType feature."""
from importlib import import_module
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

import bpy

try:
    from bl_operators import oras_bch as package
except ImportError:
    package = next(m for name, m in sys.modules.items() if name.endswith('.oras_bch') or name == 'oras_bch')
sheet = import_module(package.__name__ + '.font_sheet')


def stroke(obj, ch, coords, cyclic=False):
    index = obj["oras_charset"].index(ch)
    ox, oy = sheet.origin(index)
    drawing = obj.data.layers.active.frames[0].drawing
    drawing.add_strokes([len(coords)])
    line = drawing.strokes[-1]
    line.cyclic = cyclic
    for i, (point, coord) in enumerate(zip(line.points, coords)):
        point.position = (ox+coord[0], oy+coord[1], 0)
        point.opacity, point.radius = 1.0, .035+.006*i
    drawing.tag_positions_changed()


def counters(ring):
    return sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(ring, ring[1:]+ring[:1]))


class FontTest(unittest.TestCase):
    def setUp(self):
        original = bpy.context.scene
        result = bpy.ops.wm.oras_font_sheet(family="Test ink", preset='CUSTOM', extra="A aOé♀♂.A")
        self.assertEqual(result, {'FINISHED'})
        self.assertNotEqual(original, bpy.context.scene)
        self.obj = bpy.context.active_object

    def test_unicode_and_navigation(self):
        self.assertEqual(sheet.characters("Ae\u0301 Aé\n."), "Aé.")
        self.assertEqual(self.obj["oras_charset"], "AaOé♀♂.")
        bpy.ops.wm.oras_font_focus(action="FIND", letter="é")
        self.assertEqual(self.obj["oras_index"], 3)
        bpy.ops.wm.oras_font_focus(action="FIND", letter="♀")
        self.assertEqual(self.obj["oras_index"], 4)
        stroke(self.obj, "♂", [(.45, .35)])
        bpy.ops.wm.oras_font_focus(action="EMPTY")
        self.assertEqual(self.obj["oras_index"], 6)
        with self.assertRaises(ValueError):
            sheet.characters("  ")
        with self.assertRaises(ValueError):
            sheet.characters(chr(0x1f43e))

    def test_union_and_holes(self):
        stroke(self.obj, "A", [(.2, .03), (.5, .7), (.8, .03)])
        stroke(self.obj, "A", [(.32, .28), (.68, .28)])
        stroke(self.obj, "O", [(.2, .05), (.2, .7), (.8, .7), (.8, .05)], True)
        for paths in sheet._ink(self.obj).values():
            rings = sheet.outline(paths, .095, False)
            self.assertEqual(len(rings), 2)
            areas = sorted(counters(r) for r in rings)
            self.assertLess(areas[0], 0)
            self.assertGreater(areas[1], 0)

    def test_visibility_and_pressure(self):
        stroke(self.obj, ".", [(.55, .05)])
        stroke(self.obj, "a", [(.22, .3), (.4, .55), (.61, .1)])
        data, n = sheet.font_bytes(self.obj)
        self.assertEqual(n, 2)
        self.obj["oras_pressure"] = True
        self.assertNotEqual(data, sheet.font_bytes(self.obj)[0])
        self.obj.data.layers.active.hide = True
        with self.assertRaises(ValueError):
            sheet.font_bytes(self.obj)

    def test_bad_cell_preserves_file(self):
        with TemporaryDirectory() as temp:
            path = Path(temp, 'saved.ttf')
            path.write_bytes(b"previous font")
            for coords in ([], [(.01, .05)], [(.2, .4), (1.25, .4)]):
                if coords:
                    stroke(self.obj, "A", coords)
                try:
                    self.assertEqual(bpy.ops.wm.oras_font_export(filepath=str(path)), {'CANCELLED'})
                except RuntimeError as problem:
                    self.assertIn("Error", str(problem))
                self.assertEqual(path.read_bytes(), b"previous font")

    def test_sfnt_and_blender_reader(self):
        stroke(self.obj, "A", [(.2, .04), (.5, .65), (.8, .04)])
        stroke(self.obj, "é", [(.48, .53), (.66, .72)])
        first, n = sheet.font_bytes(self.obj)
        self.assertEqual(n, 2)
        self.obj["oras_caps"] = True
        with TemporaryDirectory() as temp:
            path = Path(temp, "Test ink.ttf")
            self.assertEqual(bpy.ops.wm.oras_font_export(filepath=str(path)), {'FINISHED'})
            data = path.read_bytes()
            self.assertNotEqual(data, first)
            self.assertEqual(sheet.font_bytes(self.obj)[0], data)
            self.assertEqual(data[:4], bytes.fromhex("00010000"))
            total = sum(a for a, in struct.iter_unpack(">I", data))
            self.assertEqual(total & 0xffffffff, 0xb1b0afba)
            font = bpy.data.fonts.load(str(path))
            self.assertIsNotNone(font)
            bpy.data.fonts.remove(font)


if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(FontTest))
    if not result.wasSuccessful() or result.testsRun != 5:
        raise RuntimeError("Grease Pencil font tests failed")
