# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read text StudioMDL Data. No Blender state is touched while parsing."""

from collections import defaultdict
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
import re


MAX_BYTES = 128 * 1024 * 1024
MAX_BONES = 4096
MAX_ROWS = 2_000_000
_NODE = re.compile(r'(\d+)\s+(?:"((?:[^"\\]|\\.)*)"|([^\s"]+))\s+(-?\d+)')
_COMMENT = re.compile(r'(?:^|\s)(?://|;|#)')
_GROUPED = re.compile(r'[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?')


@dataclass(slots=True, frozen=True)
class Node:
    name: str
    parent: int


@dataclass(slots=True, frozen=True)
class Vertex:
    position: tuple
    normal: tuple
    uvs: tuple
    weights: tuple


@dataclass
class Document:
    path: Path
    version: int = 1
    nodes: dict = field(default_factory=dict)
    frames: dict = field(default_factory=dict)
    triangles: list = field(default_factory=list)

    @property
    def first_pose(self):
        return next(iter(self.frames.values()))


def _number(token):
    # Original Ohana3DS sometimes uses thousands separators, e.g. 1,024.000000.
    if ',' in token and _GROUPED.fullmatch(token):
        token = token.replace(',', '')
    value = float(token)
    if not isfinite(value) or abs(value) > 1e15:
        raise ValueError("Non-finite or out-of-range number")
    return value


def _weights(parent, pairs, nodes):
    combined = defaultdict(float)
    for index, value in pairs:
        if index not in nodes:
            raise ValueError(f"Unknown weight bone {index}")
        if value < 0:
            raise ValueError("Negative skin weight")
        if value:
            combined[index] += value
    total = sum(combined.values())
    # Explicit links take precedence if an exporter used a placeholder parent.
    if total < 1 - 1e-6:
        if parent in nodes:
            combined[parent] += 1 - total
        elif not combined:
            # Some classic Ohana files use the skeleton count as a placeholder.
            if parent != len(nodes) and not (parent == -1 and len(nodes) == 1):
                raise ValueError(f"Unknown rigid bone {parent}")
            combined[next(iter(nodes))] = 1
    total = sum(combined.values())
    return tuple((i, combined[i] / total) for i in sorted(combined))


def _vertex(line, version, nodes):
    fields = line.split()
    if len(fields) < 9:
        raise ValueError("Expected a triangle vertex with position, normal and UV")
    parent = int(fields[0])
    values = tuple(map(_number, fields[1:9]))
    pairs = []
    at = 9
    if len(fields) > at:
        links = int(fields[at])
        at += 1
        if not 0 <= links <= MAX_BONES or at + 2 * links > len(fields):
            raise ValueError("Invalid number of skin weights")
        for _ in range(links):
            pairs.append((int(fields[at]), _number(fields[at + 1])))
            at += 2
    uvs = [values[6:8]]
    if len(fields) > at:
        extra = int(fields[at])
        at += 1
        if version != 3 or not 0 <= extra <= 8 or at + extra * 2 != len(fields):
            raise ValueError("Unexpected vertex fields or invalid extra UV count")
        for _ in range(extra):
            uvs.append((_number(fields[at]), _number(fields[at + 1])))
            at += 2
    return Vertex(values[:3], values[3:6], tuple(uvs), _weights(parent, pairs, nodes))


def _ordered(nodes):
    """Parents precede children even when file IDs are noncontiguous or unordered."""
    result = {}
    for index in nodes:
        chain = {}
        while index != -1 and index not in result:
            if index in chain:
                raise ValueError(f"Cycle in the skeleton at bone {index}")
            if index not in nodes:
                raise ValueError(f"Missing parent bone {index}")
            chain[index] = nodes[index]
            index = nodes[index].parent
        for item in reversed(chain):
            result[item] = chain[item]
    return result


def _clean(line):
    line = line.strip()
    if not line or line.startswith(('//', ';', '#')):
        return ''
    # Keep comment punctuation in quoted names and material paths intact.
    match = _COMMENT.search(line, line.rfind('"') + 1)
    return line[:match.start()].rstrip() if match else line


def parse(path, raw):
    doc = Document(Path(path))
    number = 1
    try:
        if not raw or len(raw) > MAX_BYTES or b'\0' in raw:
            raise ValueError("Expected a text StudioMDL .smd file up to 128 MiB")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        section, seen, names, materials = None, [], set(), {}
        corners, label, pose = [], None, None
        rows = 0
        for number, line in enumerate(text.splitlines(), 1):
            if len(line) > 65536:
                raise ValueError("Line is too long")
            line = _clean(line)
            if not line:
                continue
            lower = line.casefold()
            if section is None:
                if not seen:
                    parts = lower.split()
                    if len(parts) != 2 or parts[0] != 'version' or parts[1] not in ('1', '3'):
                        raise ValueError("Expected text StudioMDL version 1 or 3")
                    doc.version = int(parts[1])
                    seen.append('version')
                    continue
                if lower == 'vertexanimation':
                    raise ValueError("VTA vertex animation is unsupported. Use skeletal SMD clips")
                if lower not in ('nodes', 'skeleton', 'triangles') or lower in seen:
                    raise ValueError(f"Unexpected section '{line[:60]}'")
                if len(seen) != ('version', 'nodes', 'skeleton', 'triangles').index(lower):
                    raise ValueError("Expected nodes, skeleton, then optional triangles")
                seen.append(lower)
                section = lower
                continue
            if lower == 'end':
                if section == 'nodes':
                    doc.nodes = _ordered(doc.nodes)
                if section == 'triangles' and label is not None:
                    raise ValueError("Incomplete triangle")
                section = None
                continue
            if section == 'nodes':
                match = _NODE.fullmatch(line)
                if not match:
                    raise ValueError("Expected bone ID, quoted name and parent ID")
                node_id, quoted, plain, parent = match.groups()
                index = int(node_id)
                name = (quoted if quoted is not None else plain).replace('\\"', '"')
                if not name or len(name.encode()) > 63:
                    raise ValueError("Bone names must use 1 to 63 UTF-8 bytes")
                if name in names or index in doc.nodes:
                    raise ValueError(f"Duplicate bone name or ID for '{name}'")
                if len(doc.nodes) >= MAX_BONES:
                    raise ValueError("Too many bones for an ORAS rig")
                names.add(name)
                doc.nodes[index] = Node(name, int(parent))
            elif section == 'skeleton':
                parts = line.split()
                if parts[0].casefold() == 'time':
                    if len(parts) != 2:
                        raise ValueError("Expected time and an integer frame number")
                    frame = int(parts[1])
                    if doc.frames and frame <= next(reversed(doc.frames)):
                        raise ValueError("Frame numbers must increase")
                    if len(doc.frames) >= 65536:
                        raise ValueError("Too many animation frames in one SMD")
                    pose = doc.frames[frame] = {}
                    continue
                if pose is None or len(parts) != 7:
                    raise ValueError("Expected time followed by bone ID, XYZ translation and XYZ angles")
                index = int(parts[0])
                if index not in doc.nodes or index in pose:
                    raise ValueError(f"Unknown or repeated pose bone {index}")
                pose[index] = tuple(map(_number, parts[1:]))
                rows += 1
            elif label is None:
                if not doc.nodes:
                    doc.nodes[0] = Node("Root", -1)
                token = line[1:-1] if line.startswith('"') and line.endswith('"') else line
                if len(token) > 1024:
                    raise ValueError("Material name is too long")
                token = token or "Default"
                label = materials.setdefault(token, token)
            else:
                corners.append(_vertex(line, doc.version, doc.nodes))
                rows += 1
                if len(corners) == 3:
                    doc.triangles.append((label, tuple(corners)))
                    corners, label = [], None
            if rows > MAX_ROWS or len(materials) > 4096:
                raise ValueError("Too many records in one SMD")
        if section:
            raise ValueError(f"Unterminated {section} section")
        if not doc.nodes or not doc.frames or not (doc.triangles or any(doc.frames.values())):
            raise ValueError("No usable SMD bind pose or animation")
        return doc
    except ValueError as exc:
        raise ValueError(f"{doc.path.name}, line {number}: {str(exc)[:180]}") from exc


def read_files(paths):
    total, docs = 0, []
    for path in paths:
        total += path.stat().st_size
        if total > MAX_BYTES:
            raise ValueError("Import SMD files in batches of at most 128 MiB")
        docs.append(parse(path, path.read_bytes()))
    return docs
