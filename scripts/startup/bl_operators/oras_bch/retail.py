# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lighting preview for the ORAS material families. This graph is never exported."""

import json
from hashlib import sha256

import bpy
import numpy as np

from . import light_table, material_anim, shader


FAMILIES = {'1@PokePack': 'POKEMON', '0@PokePack': 'POKEMON', '0@BattleChar': 'TRAINER',
            '0@FieldChar': 'FIELD', '0@DefaultShader': 'PROP'}
# World-space directions in Blender axes, after undoing the game camera.
SUN = (.11027, .32371, .93964)
# Blender shader camera coordinates, with -Z pointing back towards the viewer.
PORTRAIT = (-.365, .825, -.432)
KEYS = {'TRAINER': (.707107, .707107, 0), 'FIELD': (0, -.707107, .707107),
        'PROP': (0, 0, 1), 'POKEMON': SUN}


def assign_table(mat, channels):
    # Keep the original words with the material, independently of the preview
    # cache. A missing G or B sampler on FieldChar means "reuse red".
    mat['oras_reflection'] = json.dumps(channels, separators=(',', ':'))


def table_image(resource):
    key = sha256(resource.encode()).hexdigest()
    image = next((i for i in bpy.data.images if i.get('oras_reflection_key') == key), None)
    if image:
        return image
    sets = json.loads(resource)
    values = np.ones((2, 256, 4), dtype=np.float32)
    for channel, item in enumerate(sets):
        _, words = item or sets[0]
        values[:, :, channel] = np.array([light_table.decode(i) for i in words]).T
    image = bpy.data.images.new('ORAS LUT ' + key[:12], 256, 2, alpha=True, float_buffer=True, is_data=True)
    image['oras_reflection_key'] = key
    image.alpha_mode = 'CHANNEL_PACKED'
    image.pixels.foreach_set(values.ravel())
    image.pack()
    return image


def automatic(mat):
    legacy = {'Battle': 'TRAINER', 'Field': 'FIELD', 'Mount': 'POKEMON', 'Pokémon': 'POKEMON'}
    return FAMILIES.get(mat.get('oras_shader')) or legacy.get(mat.get('oras_lighting'))


def profile(mat):
    explicit = mat.get('oras_retail_family', 'AUTO')
    return automatic(mat) if explicit == 'AUTO' else explicit


def portrait(mat):
    """A front-lit inspection view for authored models without native light tables."""
    if profile(mat) != 'POKEMON':
        return False
    view = mat.get('oras_pokemon_view', 'AUTO')
    if view != 'AUTO':
        return view == 'PORTRAIT'
    return (mat.get('oras_shader') == '1@PokePack' and not mat.get('oras_retail_uv') and
            'oras_light_direction' not in mat and
            (not mat.get('oras_reflection') or bool(mat.get('oras_light_reference'))))


def clear(mat):
    """Remove only the preview layer and the drivers it owns."""
    tree = mat.node_tree
    output = None
    for node in list(tree.nodes):
        if node.get('oras_light_node'):
            anim = tree.animation_data
            if anim:
                prefix = node.path_from_id() + '.'
                for fc in list(anim.drivers):
                    if fc.data_path.startswith(prefix):
                        anim.drivers.remove(fc)
            tree.nodes.remove(node)
        elif node.get('oras_previous_output'):
            output = node
            del node['oras_previous_output']
    if output:
        output.is_active_output = True
    for key in ('oras_retail', 'oras_light_status'):
        if key in mat:
            del mat[key]


def apply(mat, rig, warnings):
    family = profile(mat)
    if not family or not mat.use_nodes or not mat.node_tree:
        return False
    tree = mat.node_tree
    clear(mat)
    output = next((n for n in tree.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output), None)
    if output:
        output['oras_previous_output'] = True
    try:
        Preview(mat, rig, warnings).run(family)
        mat['oras_retail'] = True
    except Exception:
        clear(mat)
        raise
    return True


def display(scene, restore=False):
    settings = scene.view_settings
    if restore:
        if 'oras_previous_display' in scene:
            saved = json.loads(scene['oras_previous_display'])
            settings.view_transform, settings.look, settings.exposure, settings.gamma, settings.use_curve_mapping = saved[:5]
            scene.display_settings.display_device, scene.render.dither_intensity = saved[5:]
            del scene['oras_previous_display']
        return
    if 'oras_previous_display' not in scene:
        scene['oras_previous_display'] = json.dumps([
            settings.view_transform, settings.look, settings.exposure, settings.gamma,
            settings.use_curve_mapping, scene.display_settings.display_device, scene.render.dither_intensity])
    scene.display_settings.display_device = 'sRGB'
    settings.view_transform = 'Standard'
    settings.look = 'None'
    settings.exposure, settings.gamma, settings.use_curve_mapping = 0, 1, False
    scene.render.dither_intensity = 0


class Preview(shader.Graph):
    tag = 'oras_light_node'

    def put(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        else:
            socket.default_value = value

    def scalar(self, op, *args, clamp=False):
        n = self.node('Math')
        n.operation, n.use_clamp = op, clamp
        for i, a in enumerate(args):
            self.put(n.inputs[i], a)
        return n.outputs[0]

    def vector(self, *args):
        n = self.node('CombineXYZ')
        for i, arg in enumerate(args):
            self.put(n.inputs[i], arg)
        return n.outputs[0]

    def split(self, value):
        n = self.node('SeparateXYZ')
        self.put(n.inputs[0], value)
        return n.outputs

    def transform(self, value, src, dst):
        n = self.node('VectorTransform')
        n.vector_type, n.convert_from, n.convert_to = 'NORMAL', src, dst
        self.put(n.inputs[0], value)
        return n.outputs[0]

    def quantize(self, value):
        # Each combiner rounds before applying its scale, even for pass-through.
        m = self.math
        rounded = m('FLOOR', m('ADD', m('MULTIPLY', value, 255), .5))
        return m('MULTIPLY', m('MINIMUM', m('MAXIMUM', rounded, 0), 255), 1 / 255)

    def transfer(self, value, encode=False):
        """Piecewise sRGB transfer. TEV performs arithmetic on display bytes."""
        s = self.scalar
        out = []
        for a in self.split(value):
            if encode:
                high = s('MULTIPLY_ADD', s('POWER', s('MAXIMUM', a, 0), 1 / 2.4), 1.055, -.055)
                low, threshold = s('MULTIPLY', a, 12.92), .0031308
            else:
                high = s('POWER', s('MULTIPLY_ADD', a, 1 / 1.055, .055 / 1.055), 2.4)
                low, threshold = s('MULTIPLY', a, 1 / 12.92), .04045
            out.append(s('MULTIPLY_ADD', s('GREATER_THAN', a, threshold), s('SUBTRACT', high, low), low))
        return self.vector(*out)

    def image(self, source, unit):
        # A packed copy lets the sampler interpolate encoded bytes directly,
        # without changing the working image, its alpha mode or the BCH export.
        if not source or not source.packed_file or source.is_dirty:
            return source
        # PokePack converts the base texture at upload, before filtering. The
        # shadow, normal and other families' samplers retain their own precision.
        rgb565 = (unit == 0 and self.family == 'POKEMON' and
                  self.mat.get('oras_shader') == '1@PokePack' and not source.is_float)
        if not rgb565 and source.colorspace_settings.is_data and source.alpha_mode == 'CHANNEL_PACKED':
            return source
        digest = self.key(source) + (':565' if rgb565 else '')
        cached = next((img for img in bpy.data.images if img.get('oras_raw_source') == source
                       and img.get('oras_raw_key') == digest), None)
        if cached:
            return cached
        img = source.copy()
        img.use_fake_user = False
        img.name = 'ORAS sampler ' + source.name
        if 'oras_name' in img:
            del img['oras_name']
        img['oras_raw_source'] = source
        img['oras_raw_key'] = digest
        img.colorspace_settings.name = 'Non-Color'
        img.alpha_mode = 'CHANNEL_PACKED'
        if rgb565:
            pixels = np.empty(len(img.pixels), dtype=np.float32)
            img.pixels.foreach_get(pixels)
            rgb = pixels.reshape(-1, 4)[:, :3]
            drop = np.array([3, 2, 3], dtype=np.uint8)
            high = np.rint(rgb * 255).astype(np.uint8) >> drop
            # Expand 5/6-bit samples by replicating the most significant bits.
            rgb[:] = ((high << drop) | (high >> (8 - 2 * drop))) * np.float32(1 / 255)
            img.pixels.foreach_set(pixels)
            img.update()
            img.pack()
        return img

    @staticmethod
    def key(source):
        return sha256(source.packed_file.data).hexdigest()

    def coords(self, unit, image, y):
        if self.family == 'TRAINER' and unit == 1 and 'hlight' in image.get('oras_name', '').lower():
            normal = self.transform(self.normal, 'WORLD', 'CAMERA')
            uv = self.math('ADD', self.math('MULTIPLY', normal, .5), .5)
            self.put(image.inputs[0], uv)
            image.extension = 'EXTEND'
            return uv
        if self.native and not self.use_original_uv(unit):
            coords = super().coords(unit, image, y)
            if (self.mat.get('oras_retail_uv') or
                    (self.mat.get('oras_lighting') == 'Mount' and unit != 0)):
                # The importer stores 1 - V in the working mesh. Retail lookup
                # uses the opposite row order to custom Blender-authored packs.
                flip = self.node('VectorMath', f'ORAS V {unit}', (-3630, y))
                flip.operation = 'MULTIPLY_ADD'
                self.put(flip.inputs[0], coords)
                flip.inputs[1].default_value = (1, -1, 1)
                flip.inputs[2].default_value = (0, 1, 0)
                coords = flip.outputs[0]
                self.put(image.inputs[0], coords)
            return coords
        return image.inputs[0].links[0].from_socket if image.inputs[0].is_linked else None

    def filter_coords(self, unit, image, coords):
        # A folded mirror axis still uses REPEAT so that the other axis can
        # tile. Keep linear filtering inside the mirrored edge texels. Each
        # animated texture can have different dimensions.
        wraps = tuple(self.mat.get('oras_wrap', ())[2 * unit:2 * unit + 2])
        if (wraps not in ((3, 2), (2, 3)) or not image.image or
                image.interpolation != 'Linear' or image.extension != 'REPEAT' or
                self.use_original_uv(unit)):
            return coords
        axis = wraps.index(3)
        size = image.image.size[axis]
        if not size:
            return coords
        half = .5 / size
        clamp = self.node('Clamp', 'ORAS mirror edge ' + str(unit))
        clamp.inputs['Min'].default_value = half
        clamp.inputs['Max'].default_value = 1 - half
        uv = list(self.split(coords))
        self.put(clamp.inputs[0], uv[axis])
        uv[axis] = clamp.outputs[0]
        return self.vector(*uv)

    def use_original_uv(self, unit):
        # On previously authored rigs this link can contain an animated face
        # atlas, an axis correction or a custom projection. Keep it live.
        return (not self.native or 'oras_uv' not in self.mat or
                (self.mat.get('oras_bind_normal') and
                 not any(i in self.channels for i in range(19 + 3 * unit, 22 + 3 * unit))) or
                (self.mat.get('oras_lighting') and
                 (unit == 0 or self.family == 'FIELD') and
                 not any(i in self.channels for i in range(19 + 3 * unit, 22 + 3 * unit))))

    def samplers(self, units):
        sources = {}
        y = 1000
        for unit, original in sorted(units.items()):
            n = self.node('TexImage', f'ORAS light sampler {unit}')
            n.image = self.image(original.image, unit)
            n['oras_name'] = original.get('oras_name', original.label)
            n.extension, n.interpolation = original.extension, original.interpolation
            if self.use_original_uv(unit) and original.inputs[0].is_linked:
                self.put(n.inputs[0], original.inputs[0].links[0].from_socket)
            (rgb, alpha), used = self.texture(unit, n, y)
            if n.image and not n.image.colorspace_settings.is_data:
                rgb = self.transfer(rgb, True)
            sources[unit + 3] = rgb, alpha
            y -= max(520, used * 360)
        return sources

    def response(self, x):
        s, m = self.scalar, self.math
        data = self.mat.get('oras_reflection')
        if portrait(self.mat) and data and self.mat.get('oras_portrait_shadow'):
            # The atlas border and the surrounding skin share a shadow band.
            # Keep the face's own gloss and the other source tables intact.
            tables = json.loads(data)
            tables[0] = json.loads(self.mat['oras_portrait_shadow'])
            data = json.dumps(tables, separators=(',', ':'))
        if not data:
            self.mat['oras_light_status'] = 'Estimated curve'
            self.warnings.add("Some surfaces use an estimated curve. Load a matching lighting reference for original tables")
            shade = s('MULTIPLY_ADD', x, 64, .5, clamp=True)
            boost = s('MULTIPLY', .2, s('POWER', s('MAXIMUM', x, 0), 4))
            if self.family == 'FIELD':
                return self.vector(shade, shade, shade)
            return self.vector(shade, boost, s('MULTIPLY_ADD', x, .5, .5, clamp=True))
        scaled = s('MULTIPLY', x, 128)
        index = s('MINIMUM', s('MAXIMUM', s('FLOOR', scaled), -128), 127)
        delta = s('SUBTRACT', scaled, index)
        unsigned = s('MULTIPLY_ADD', s('LESS_THAN', index, 0), 256, index)
        u = s('MULTIPLY_ADD', unsigned, 1 / 256, .5 / 256)
        image = table_image(data)
        rows = []
        for v, label in ((.25, 'Intercept'), (.75, 'Slope')):
            n = self.node('TexImage', 'ORAS LUT ' + label)
            n.image, n.interpolation, n.extension = image, 'Closest', 'EXTEND'
            self.put(n.inputs[0], self.vector(u, v, 0))
            rows.append(n.outputs[0])
        return m('MAXIMUM', 0, m('MINIMUM', 1, m('ADD', rows[0], m('MULTIPLY', rows[1], delta))))

    def contact(self, dot, shade):
        # Some authored skins have a soft visibility mask with a separate
        # underside fill weight. Apply these to the shadow band only.
        s = self.scalar
        visibility = self.node('Attribute', 'ORAS visibility mask')
        visibility.attribute_name = 'Visibility'
        fill = self.node('Attribute', 'ORAS underside fill')
        fill.attribute_name = 'Belly'
        light = s('MULTIPLY_ADD', dot, .045, .256)
        limit = s('MULTIPLY_ADD', visibility.outputs['Fac'], .49, light)
        band = s('MULTIPLY_ADD', limit, 20, -9.5, clamp=True)
        shadow = s('MINIMUM', shade, band)
        return s('MULTIPLY_ADD', fill.outputs['Fac'], s('SUBTRACT', band, shadow), shadow, clamp=True)

    def illuminate(self, sources, units):
        s, m = self.scalar, self.math
        kind = self.family
        self.stage, self.row = -2, 0
        self.mat['oras_light_status'] = 'Material tables' if kind != 'PROP' else 'Field diffuse'
        key = self.node('CombineXYZ', 'ORAS Key', (-2710, 1090))
        direction = (self.mat.get('oras_portrait_direction', PORTRAIT) if self.portrait
                     else self.mat.get('oras_light_direction', KEYS[kind]))
        for i, value in enumerate(direction):
            key.inputs[i].default_value = value
        key = m('NORMALIZE', key.outputs[0])
        if self.portrait:
            key = self.transform(key, 'CAMERA', 'WORLD')
        normal = self.normal
        if kind == 'POKEMON' and 2 in units and units[2].image and (
                self.mat.get('oras_shader') == '1@PokePack' or
                units[2].image.name.lower().split('.')[0].endswith(('nor', '_normal', '_nrm'))):
            # Object-space XYZ, not a tangent-space bump map. Rotate the light
            # into the rest frame and preserve the length of the filtered texel.
            x, y, z = self.split(m('SUBTRACT', m('MULTIPLY', sources[5][0], 2), 1))
            normal = self.vector(x, s('MULTIPLY', -1, z), y)
            key = self.transform(key, 'WORLD', 'OBJECT')
            if self.mat.get('oras_rest_normal') or self.mat.get('oras_bind_normal'):
                rest = self.node('Attribute', 'ORAS rest normal')
                rest.attribute_name = 'BindNormal' if self.mat.get('oras_bind_normal') else 'ORAS_Rest'
                n = m('NORMALIZE', rest.outputs['Vector'])
                p = self.transform(self.normal, 'WORLD', 'OBJECT')
                mid = m('NORMALIZE', m('ADD', p, n))
                key = m('REFLECT', m('REFLECT', key, mid), n)
        dot = m('DOT_PRODUCT', normal, key)
        diffuse = s('MAXIMUM', dot, 0)
        if kind == 'PROP':
            # Route 101 daylight has a warmer key than its ambient term.
            lit = self.vector(*(s('MULTIPLY_ADD', diffuse, a / 255, b / 255, clamp=True)
                                for a, b in ((254, 254), (254, 254), (127, 203))))
            spec = self.vector(0, 0, 0)
        else:
            spec = self.response(dot)
            if self.portrait and self.mat.get('oras_shader') == '1@PokePack':
                # Reduce the additive gloss in the inspection view only.
                spec = m('MULTIPLY', spec, self.vector(1, .18, 1))
                if self.mat.get('oras_portrait_contact'):
                    shade, gloss, ramp = self.split(spec)
                    spec = self.vector(self.contact(dot, shade), gloss, ramp)
            diffuse = 0 if kind == 'FIELD' else diffuse
            ambient = {'FIELD': 254, 'TRAINER': 127, 'POKEMON': 0}[kind] / 255
            lit = s('MULTIPLY_ADD', diffuse, 254 / 255, ambient, clamp=True)
        return (lit, self.one), (spec, self.one)

    def stages(self, tev, sources):
        # RGB and alpha each use the previous stage. An updated buffer becomes
        # visible one stage later. Store it separately from the initial zero.
        pending = self.color('Buffer', shader._rgba(tev['buffer']))
        result = sources[13] = (self.zero, self.zero)
        for i, values in enumerate(tev['stages']):
            self.stage, self.row = i, 0
            target = ((tev['constants'] >> (4 * i)) & 15) + 1
            sources[14] = self.color(target if target <= 6 else f'Stage {i}', shader._rgba(values[3]))
            sources[15] = result
            result = tuple(self.combine(sources, values, j) for j in range(2))
            sources[13] = pending
            if i < 4:
                pending = tuple(result[j] if tev['update'] & (1 << (8 + i + 4 * j)) else pending[j]
                                for j in range(2))
        return result

    def run(self, family):
        mat, tree = self.mat, self.tree
        self.family = family
        self.portrait = portrait(mat)
        if not self.colors and mat.get('oras_reference_colors'):
            self.colors = json.loads(mat['oras_reference_colors'])
        self.stage = -3
        self.one, self.zero = self.node('Value', 'One').outputs[0], self.node('Value', 'Zero').outputs[0]
        self.one.default_value, self.zero.default_value = 1, 0
        self.normal = self.node('NewGeometry', 'ORAS surface normal').outputs['Normal']
        units = {n['oras_unit']: n for n in tree.nodes if n.type == 'TEX_IMAGE' and 'oras_unit' in n}
        self.native = bool(units)
        bsdf = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if not units and bsdf:
            base = bsdf.inputs['Base Color']
            if base.is_linked and base.links[0].from_node.type == 'TEX_IMAGE':
                units[0] = base.links[0].from_node
        sources = self.samplers(units)
        self.stage, self.row = -1, 0
        for channel in sorted(self.channels.keys() & material_anim.COLORS.keys()):
            self.color(channel, [1] * 4)
        if mat.get('oras_vertex_color'):
            vertex = self.node('VertexColor')
            vertex.layer_name = 'Color'
            mask = self.quantize(vertex.outputs[1])
            sources[0] = self.quantize(vertex.outputs[0]), mask
        else:
            sources[0] = self.one, self.one if family == 'PROP' else self.zero
        sources[1], sources[2] = self.illuminate(sources, units)
        tev = json.loads(mat.get('oras_tev') or mat.get('oras_reference_tev', '{}')) if self.native else {}
        if family == 'POKEMON' and mat.get('oras_shader') == '1@PokePack':
            # The primary alpha consumed by the additive edge stage is the
            # view-dependent rim term. Mesh alpha is unrelated to this term.
            power, scale = mat.get('oras_rim', (1.8, .4))
            if self.portrait:
                scale = min(scale, .01)
            forward = self.transform((0, 0, 1), 'CAMERA', 'WORLD')
            facing = self.scalar('ABSOLUTE', self.math('DOT_PRODUCT', forward, self.normal))
            edge = self.scalar('SUBTRACT', 1, facing, clamp=True)
            rim = self.scalar('MULTIPLY', scale, self.scalar('POWER', edge, power), clamp=True)
            sources[0] = sources[0][0], self.quantize(rim)
        has_lighting = any(((v[0] >> shift) & 15) in (1, 2) for v in tev.get('stages', ())
                           for shift in (0, 4, 8, 16, 20, 24))
        if has_lighting:
            rgb, alpha = self.stages(tev, sources)
        else:
            self.stage, self.row = 1, 0
            rgb, alpha = sources.get(4 if family == 'FIELD' and self.native else 3, (None, None))
            if rgb is None:
                slot = bsdf.inputs['Base Color'] if bsdf else None
                if slot and slot.is_linked:
                    rgb = self.transfer(slot.links[0].from_socket, True)
                else:
                    rgb = self.transfer(self.vector(*(slot.default_value[:3] if slot else mat.diffuse_color[:3])), True)
                alpha = self.one
            if bsdf and not self.native:
                source = bsdf.inputs['Alpha']
                alpha = source.links[0].from_socket if source.is_linked else self.one
            if family == 'PROP':
                rgb = self.quantize(self.math('MULTIPLY', rgb, sources[0][0]))
                rgb = self.quantize(self.math('MULTIPLY', rgb, sources[1][0]))
            else:
                shade, gloss, _ = self.split(sources[2][0])
                base = self.scalar('MULTIPLY_ADD', shade, .25, .75)
                rgb = self.quantize(self.math('MULTIPLY', rgb, self.scalar('MULTIPLY_ADD', gloss, base, base)))
            if 9 in self.channels:
                rgb, alpha = (self.math('MULTIPLY', a, b) for a, b in zip((rgb, alpha), self.color(9, [1] * 4)))
        self.stage, self.row = 6, 0
        rgb = self.transfer(rgb)
        if family == 'POKEMON' and 7 in self.channels:
            # TEV has no source for a keyframed material emission colour.
            # Add the authored glow to the lit surface in linear space.
            glow, _ = self.color(7, [0, 0, 0, 1])
            rgb = self.math('ADD', rgb, glow)
        emission = self.node('Emission', 'ORAS lit colour', (460, 490))
        self.put(emission.inputs[0], rgb)
        result = emission.outputs[0]
        if mat.get('oras_cutout') or 9 in self.channels or (not self.native and bsdf and bsdf.inputs['Alpha'].is_linked):
            alpha = self.alpha_test(alpha, tev)
            transparent = self.node('BsdfTransparent', at=(460, 260))
            mix = self.node('MixShader', 'ORAS visibility', (700, 490))
            for i, value in enumerate((alpha, transparent.outputs[0], result)):
                self.put(mix.inputs[i], value)
            result = mix.outputs[0]
        out = self.node('OutputMaterial', 'ORAS lighting', (945, 490))
        self.put(out.inputs['Surface'], result)
        out.is_active_output = True
