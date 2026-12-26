# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Editable PICA texture environments and optional ORAS lighting."""

import json
from math import sin, cos

import bpy

from . import material_action as action, material_anim as anim, pica


def _rgba(word):
    return [(word >> n & 255) / 255.0 for n in (0, 8, 16, 24)]


class Graph:
    tag = "oras_generated"

    def __init__(self, mat, rig, warnings):
        self.mat = mat
        self.tree = mat.node_tree
        self.rig = rig
        self.warnings = warnings
        self.channels = {target: (key, names) for key, (name, target, names) in action.properties(rig).items()
                         if name == mat.get('oras_name', mat.name)}
        self.colors = json.loads(mat.get('oras_colors', '{}'))
        self.cache = {}
        self.stage = -1
        self.row = 0
        for node in list(self.tree.nodes):
            if node.get(self.tag):
                self.tree.nodes.remove(node)

    def node(self, kind, label='', at=None):
        node = self.tree.nodes.new("ShaderNode" + kind)
        node[self.tag] = True
        if label:
            node.name = node.label = label
        if at is None:
            node.location = (-2150 + self.stage * 340 + 66 * (self.row % 4), 550 - 68 * self.row)
            node.hide = True
            self.row += 1
        else:
            node.location = at
        return node

    def drive(self, socket, axis, expr, mapping):
        # Only fixed expressions and Blender property paths. Never execute
        # expressions supplied by BCH files or by any object custom property.
        fc = socket.driver_add('default_value', axis) if axis >= 0 else socket.driver_add('default_value')
        d = fc.driver
        for name, (target, component) in mapping.items():
            v = d.variables.new()
            v.name = name
            v.type = 'SINGLE_PROP'
            v.targets[0].id = self.rig
            v.targets[0].data_path = action.path(self.channels[target][0]) + f'[{component}]'
        d.expression = expr

    def coords(self, unit, image, y):
        first = 19 + unit * 3
        uv = self.mat.get('oras_uv', (0, 1, 1, 0, 0, 0) * 3)
        mode, sx, sy, angle, tx, ty = uv[unit * 6:unit * 6 + 6]
        animated = any(i in self.channels for i in range(first, first + 3))
        if not animated and unit == 0 and self.tag == 'oras_generated':
            return image.inputs[0].links[0].from_socket if image.inputs[0].is_linked else None
        if not sx and not sy:
            sx, sy = 1, 1
        src = self.node('TexCoord', at=(-4520, y))
        rot = self.node('Mapping', f'ORAS Rotation {unit}', (-4320, y))
        uv = self.node('Mapping', f'ORAS UV {unit}', (-4090, y))
        self.tree.links.new(src.outputs['UV'], rot.inputs[0])
        self.tree.links.new(rot.outputs[0], uv.inputs[0])
        loc, scale = uv.inputs['Location'], uv.inputs['Scale']
        rot.inputs['Rotation'].default_value[2] = -angle
        u, v = pica.uv_offset(mode, sx, sy, angle, tx, ty)
        loc.default_value = (u - sx * sin(angle), 1 - v - sy * cos(angle), 0)
        scale.default_value = (sx, sy, 1)
        if animated:
            if first in self.channels:
                for i in range(2):
                    self.drive(scale, i, 'x', {'x': (first, i)})
            if first + 1 in self.channels:
                self.drive(rot.inputs['Rotation'], 2, '-a', {'a': (first + 1, 0)})
            expressions = {
                0: ('x*(.5*(1-sin(a)-cos(a))-u)', '1-y*(.5*(1-sin(a)+cos(a))-v)'),
                1: ('-x*(cos(a)*u+sin(a)*(v+1))', '1-y*(sin(a)*u+cos(a)*(1-v))'),
                2: ('.5-x*(cos(a)*(u+.5)+sin(a)*(v+.5))', '.5+y*(sin(a)*(u+.5)-cos(a)*(v+.5))')
            }
            for i, expr in enumerate(expressions.get(mode, expressions[0])):
                inputs = {}
                for var, offset, component, default in (('x', 0, 0, sx), ('y', 0, 1, sy), ('a', 1, 0, angle),
                                                         ('u', 2, 0, tx), ('v', 2, 1, ty)):
                    if var not in expr:
                        continue
                    if first + offset in self.channels:
                        inputs[var] = (first + offset, component)
                    else:
                        expr = expr.replace(var, f'({float(default)!r})')
                if inputs:
                    self.drive(loc, i, expr, inputs)
        output = uv.outputs[0]
        wraps = self.mat.get('oras_wrap', (2, 2) * 3)[unit * 2:unit * 2 + 2]
        image.extension = ('EXTEND', 'CLIP', 'REPEAT', 'MIRROR')[wraps[0]]
        if 3 in wraps and wraps[0] != wraps[1]:
            image.extension = 'REPEAT'
            axis = list(wraps).index(3)
            split = self.node('SeparateXYZ', at=(-3880, y))
            fold = self.node('Math', at=(-3880, y - 190))
            fold.operation = 'PINGPONG'
            fold.inputs[1].default_value = 1
            join = self.node('CombineXYZ', at=(-3670, y))
            self.tree.links.new(output, split.inputs[0])
            self.tree.links.new(split.outputs[axis], fold.inputs[0])
            self.tree.links.new(fold.outputs[0], join.inputs[axis])
            self.tree.links.new(split.outputs[1 - axis], join.inputs[1 - axis])
            output = join.outputs[0]
        self.tree.links.new(output, image.inputs[0])
        return output

    def image(self, image, unit):
        return image

    def filter_coords(self, unit, image, coords):
        return coords

    def texture(self, unit, node, y):
        coords = self.coords(unit, node, y)
        if coords is not None:
            filtered = self.filter_coords(unit, node, coords)
            if filtered is not coords:
                self.tree.links.new(filtered, node.inputs[0])
        node.location = (-3400, y)
        pair = node.outputs[0], node.outputs[1]
        target = 13 + 2 * unit
        if target not in self.channels:
            return pair, 1
        names = self.channels[target][1]
        images = {img.get('oras_name', img.name): img for img in bpy.data.images if not img.get('oras_raw_source')}
        if len(names) > 128:
            self.warnings.add("Only the first 128 texture choices are previewed per sampler")
        for i, name in enumerate(names[:128]):
            if node.get('oras_name') == name:
                continue
            alt = self.node('TexImage', f'ORAS {unit} • {name}', (-3400, y - (i + 1) * 340))
            alt['oras_swap'], alt['oras_name'] = unit, name
            alt.interpolation, alt.extension = node.interpolation, node.extension
            alt.image = self.image(images.get(name), unit)
            if not alt.image:
                self.warnings.add("Some texture swaps need additional images. Import the matching pack")
            if coords is not None:
                self.tree.links.new(self.filter_coords(unit, alt, coords), alt.inputs[0])
            result = []
            for j in range(2):
                mix = self.node('MixRGB', f'Sampler {unit} choice {i} • {"Alpha" if j else "RGB"}',
                                (-3050 + j * 230, y - i * 340))
                self.drive(mix.inputs[0], -1, f'1 if floor(idx)=={i} else 0', {'idx': (target, 0)})
                self.tree.links.new(pair[j], mix.inputs[1])
                self.tree.links.new(alt.outputs[j], mix.inputs[2])
                result.append(mix.outputs[0])
            pair = tuple(result)
        return pair, min(len(names), 128) + 1

    def color(self, target, default):
        if target in self.cache:
            return self.cache[target]
        rgba = self.colors.get(str(target), default)
        label = anim.COLORS.get(target, str(target))
        rgb = self.node('RGB', label).outputs[0]
        alpha = self.node('Value', label + ' alpha').outputs[0]
        rgb.default_value = rgba
        alpha.default_value = rgba[3]
        if target in self.channels:
            for i in range(3):
                self.drive(rgb, i, 'x', {'x': (target, i)})
            self.drive(alpha, -1, 'x', {'x': (target, 3)})
        self.cache[target] = rgb, alpha
        return rgb, alpha

    def math(self, operation, *args):
        n = self.node('VectorMath')
        n.operation = operation
        for i, arg in enumerate(args):
            if isinstance(arg, (float, int)):
                n.inputs[i].default_value = (arg,) * 3
            else:
                self.tree.links.new(arg, n.inputs[i])
        return n.outputs[1 if operation == 'DOT_PRODUCT' else 0]

    def operand(self, sources, src, operand, alpha):
        color, opacity = sources.get(src, sources[1])
        component = operand >> 1
        if component == 0:
            x = opacity if alpha else color
        elif component == 1 and not alpha:
            x = opacity
        else:
            pick = self.node('SeparateXYZ')
            self.tree.links.new(color, pick.inputs[0])
            x = pick.outputs[component - 1 if alpha else min(2, (component >> 1) - 1)]
        return self.math('SUBTRACT', 1, x) if operand & 1 else x

    def combine(self, sources, values, alpha):
        src, op, mode, _, shift = values
        if alpha:
            src, op, mode, shift = src >> 16, op >> 12, mode >> 16, shift >> 16
        mode &= 15
        factor = 1 << (shift & 3)
        args = [self.operand(sources, (src >> (i * 4)) & 15, (op >> (i * 4)) & (7 if alpha else 15), alpha)
                for i in range(1 if not mode else 3 if mode in (4, 8, 9) else 2)]
        m = self.math
        if not mode and factor == 1:
            return self.quantize(args[0])
        a = args[0]
        if mode in (1, 2, 5):
            a = m({1: 'MULTIPLY', 2: 'ADD', 5: 'SUBTRACT'}[mode], a, args[1])
        elif mode == 3:
            a = m('SUBTRACT', m('ADD', a, args[1]), .5)
        elif mode == 4:
            a = m('ADD', m('MULTIPLY', a, args[2]), m('MULTIPLY', args[1], m('SUBTRACT', 1, args[2])))
        elif mode in (6, 7):
            a = m('DOT_PRODUCT', m('SUBTRACT', m('MULTIPLY', a, 2), 1),
                  m('SUBTRACT', m('MULTIPLY', args[1], 2), 1))
        elif mode == 8:
            a = m('ADD', m('MULTIPLY', a, args[1]), args[2])
        elif mode == 9:
            a = m('MULTIPLY', m('MINIMUM', m('ADD', a, args[1]), 1), args[2])
        elif mode:
            self.warnings.add("Unknown combiner mode approximated with its first input")
        a = self.quantize(a)
        if factor != 1:
            a = m('MULTIPLY', a, factor)
        return m('MAXIMUM', 0, m('MINIMUM', a, 1))

    def alpha_test(self, alpha, tev):
        test = tev.get('alpha', 0)
        if test & 1:
            fn, ref = (test >> 4) & 7, ((test >> 8) & 255) / 255
            n = self.node('Math', 'PICA Alpha Test')
            if fn < 2:
                n.operation = 'ADD'
                n.inputs[0].default_value, n.inputs[1].default_value = fn, 0
            else:
                n.operation = ('COMPARE', 'COMPARE', 'LESS_THAN', 'GREATER_THAN',
                               'GREATER_THAN', 'LESS_THAN')[fn - 2]
                self.tree.links.new(alpha, n.inputs[0])
                n.inputs[1].default_value, n.inputs[2].default_value = ref, .5 / 255
            alpha = n.outputs[0]
            if fn in (3, 5, 7):
                alpha = self.math('SUBTRACT', 1, alpha)
        return alpha

    def quantize(self, value):
        return value

    def run(self):
        bsdf = next((n for n in self.tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if not bsdf:
            self.warnings.add("Material preview needs a Principled BSDF")
            return
        mat = self.mat
        tev = json.loads(mat.get('oras_tev', '{}')) if mat.get('oras_use_tev', True) else {}
        units = {n['oras_unit']: n for n in self.tree.nodes if n.type == 'TEX_IMAGE' and 'oras_unit' in n}
        sources = {}
        y = 1000
        for i, node in sorted(units.items()):
            sources[i + 3], used = self.texture(i, node, y)
            y -= max(520, used * 360)
        for channel in sorted(self.channels.keys() & anim.COLORS.keys()):
            self.color(channel, [1] * 4)
        primary = self.color(9, [1] * 4)
        result = sources.get(3, primary)
        if tev:
            vertex = self.node('VertexColor')
            vertex.layer_name = 'Color'
            sources.update({0: (vertex.outputs[0], vertex.outputs[1]), 1: primary,
                            2: self.color(10, [0, 0, 0, 1]), 13: self.color('Buffer', _rgba(tev['buffer']))})
            for i, values in enumerate(tev['stages']):
                self.stage, self.row = i, 0
                target = ((tev['constants'] >> (4 * i)) & 15) + 1
                sources[14] = self.color(target if target <= 6 else f'Stage {i}', _rgba(values[3]))
                sources[15] = result
                combined = tuple(self.combine(sources, values, j) for j in range(2))
                if 1 <= i <= 4:
                    sources[13] = tuple(result[j] if tev['update'] & (1 << (7 + i + j * 4)) else sources[13][j]
                                        for j in range(2))
                result = combined
        if 9 in self.channels and 3 in sources and (not tev or all((v[0] & 0xFFF) in (3, 15)
                                                                    for v in tev['stages'])):
            result = tuple(self.math('MULTIPLY', a, b) for a, b in zip(result, primary))
        self.tree.links.new(result[0], bsdf.inputs['Base Color'])
        if mat.get('oras_cutout', True) or 9 in self.channels:
            alpha = result[1]
            alpha = self.alpha_test(alpha, tev)
            self.tree.links.new(alpha, bsdf.inputs['Alpha'])
        if 7 in self.channels:
            self.tree.links.new(self.color(7, [0, 0, 0, 1])[0], bsdf.inputs['Emission Color'])
            bsdf.inputs['Emission Strength'].default_value = 1
        mat['oras_preview'] = True


def build(mat, rig, warnings):
    if mat.get('oras_retail'):
        from . import retail
        if retail.apply(mat, rig, warnings):
            return
    Graph(mat, rig, warnings).run()
