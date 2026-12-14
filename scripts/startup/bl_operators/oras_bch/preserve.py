# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Edit bind positions inside a byte copy of an original BCH or BinLinker model."""

from hashlib import sha256
from struct import unpack_from, error

import numpy as np
from mathutils import Matrix, Vector

from . import import_model, read_assets, read_pica


def topology(mesh):
    ids = mesh.attributes.get("oras_source_vertex")
    if not ids or ids.domain != 'POINT' or ids.data_type != 'INT':
        raise ValueError("Reimport the original model to restore source vertex IDs")
    digest = sha256()
    for field, key in ((ids.data, 'value'), (mesh.loops, 'vertex_index'), (mesh.polygons, 'loop_total')):
        values = np.empty(len(field), dtype=np.int32)
        field.foreach_get(key, values)
        digest.update(len(field).to_bytes(4, 'little'))
        digest.update(values.tobytes())
    return digest.hexdigest()


def _blocks(blob):
    if blob[:4] == b'BCH\0':
        yield 0, blob
        return
    if blob[:2] not in read_assets.CONTAINERS:
        raise ValueError("Use the decompressed model as the original file")
    count = unpack_from('<H', blob, 2)[0]
    starts = unpack_from(f'<{count + 1}I', blob, 4)
    if starts[0] < count * 4 + 8 or starts[-1] > len(blob) or tuple(sorted(starts)) != starts:
        raise ValueError("Invalid model container")
    for a, b in zip(starts, starts[1:]):
        if blob[a:a + 4] == b'BCH\0':
            yield a, blob[a:b]


def _write(h, base, model, obj, out, edits):
    mesh = obj.data
    if topology(mesh) != obj.get('oras_topology'):
        raise ValueError(f"Topology changed on '{obj.name}'. Keep the original triangles and vertices")
    if obj.matrix_world != Matrix.Identity(4):
        raise ValueError("Move vertices in Edit Mode. Keep object and rig transforms unchanged")
    spec = model.meshes[obj['oras_batch']]
    start, stride, fields, shift = read_pica._layout(h.data, spec.stream)
    layout = next((d for key, _, d in fields if key == 0), None)
    if not layout or not layout[3]:
        raise ValueError("This model has no writable position buffer")
    offset, dtype, width, factor = layout
    count = len(spec.attributes[0])
    if width < 3 or not any(h.uint(i) <= start and start + count * stride <= h.uint(i) + h.uint(i + 24)
                            for i in (20, 24)):
        raise ValueError("Position range is outside the raw data sections")
    scale = obj['oras_scale']
    if scale <= 0:
        raise ValueError("Invalid import scale")
    # Rebuild the same split-vertex lookup as the importer. Rigid positions
    # are stored in joint space. Smooth positions are stored in model space.
    world = import_model.rest_matrices(model.bones, scale)
    lookup = {}
    for triangles, palette, kind in spec.parts:
        for idx in triangles.ravel():
            index = int(idx)
            weights = import_model._weights(spec.attributes, index, palette)
            lookup[index, weights, kind] = None
    if len(lookup) != len(mesh.vertices):
        raise ValueError("Vertex count differs from the original model")
    ids = mesh.attributes['oras_source_vertex'].data
    for j, (i, weights, kind) in enumerate(lookup):
        if ids[j].value != i:
            raise ValueError("Source vertex order changed")
        transform = world[weights[0][0]] if kind == 2 and weights else import_model.TO_BLENDER
        initial = transform @ (Vector(spec.attributes[0][i]) * scale)
        point = mesh.vertices[j].co
        delta = point - initial
        pos = base + start + i * stride + offset
        previous = bytes(out[pos:pos + 3 * dtype.itemsize])
        if delta.length_squared:
            move = transform.to_3x3().inverted() @ delta
            raw = np.frombuffer(previous, dtype=dtype).astype(np.float64) + np.array(move) / (scale * factor)
            if dtype.kind in 'iu':
                raw = np.rint(raw)
                bounds = np.iinfo(dtype)
                if np.any(raw < bounds.min) or np.any(raw > bounds.max):
                    raise ValueError("A vertex is outside the original packed range. Reduce the edit")
            if not np.isfinite(raw).all() or np.max(np.abs(raw)) > np.finfo(np.float32).max:
                raise ValueError("Invalid position")
            updated = raw.astype(dtype).tobytes()
        else:
            updated = previous
        if pos in edits and edits[pos] != updated:
            raise ValueError("Overlapping source vertices have conflicting edits")
        edits[pos] = updated


def patch(blob, objects):
    if not objects or any(not o.get('oras_source_hash') for o in objects):
        raise ValueError("Select meshes imported from the original ORAS model")
    if len(blob) > read_assets.LIMIT:
        raise ValueError("Use an extracted model under 128 MiB")
    out = bytearray(blob)
    edits = {}
    try:
        blocks = {sha256(block).hexdigest(): (base, block) for base, block in _blocks(blob)}
        models = {}
        for obj in objects:
            digest = obj['oras_source_hash']
            if digest not in blocks:
                raise ValueError(f"'{obj.name}' does not match the original BCH. Reimport that model")
            key = digest, obj['oras_address']
            if key not in models:
                base, block = blocks[digest]
                h = read_assets.H3D(block)
                if key[1] not in h.entries(0):
                    raise ValueError("Unknown source model")
                models[key] = h, base, h.model(key[1])
            _write(*models[key], obj, out, edits)
    except (KeyError, IndexError, error) as exc:
        raise ValueError("Invalid original model data") from exc
    changes = 0
    for pos, data in edits.items():
        if data != blob[pos:pos + len(data)]:
            out[pos:pos + len(data)] = data
            changes += 1
    return changes, bytes(out)
