# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Match SMD material names to local image files, with no material script execution."""

from pathlib import Path, PurePosixPath

import bpy

from . import export, import_model


FORMATS = ('.png', '.tga', '.bmp', '.jpg', '.jpeg', '.dds', '.tif', '.tiff', '.webp')


class Materials:
    def __init__(self, directory, load, pack):
        self.directory = Path(bpy.path.abspath(directory)).resolve() if directory else None
        self.load = load
        self.pack = pack
        self.names = export.Names()
        self.materials = {}
        self.images = {}
        self.missing = set()
        self.listings = {}

    def _files(self, root, folder):
        """Untrusted material strings may only name images below the chosen root."""
        if folder not in self.listings:
            lookup = {}
            try:
                if folder.resolve().is_relative_to(root) and folder.is_dir():
                    for path in sorted(folder.iterdir()):
                        if path.suffix.lower() in FORMATS and path.is_file() and path.resolve().is_relative_to(root):
                            lookup.setdefault(path.name.casefold(), path)
            except (ValueError, OSError):
                pass
            self.listings[folder] = lookup
        return self.listings[folder]

    def _find(self, root, ref, stem):
        if not self.load or not stem or not ref.name or ':' in ref.name:
            return None
        parent = ref.parent
        dirs = []
        if not parent.is_absolute() and '..' not in parent.parts and ':' not in str(parent):
            dirs.append(root / parent)
        dirs.extend(root / name for name in ('', 'textures', 'Textures', 'materials', 'Materials'))
        candidates = [ref.name] + [stem + ext for ext in FORMATS]
        for folder in dict.fromkeys(dirs):
            lookup = self._files(root, folder)
            for candidate in candidates:
                path = lookup.get(candidate.casefold())
                if path:
                    return path
        return None

    def get(self, label, base):
        root = self.directory or base.resolve()
        key = root, label
        if key in self.materials:
            return self.materials[key]
        ref = PurePosixPath(label.replace('\\', '/'))
        stem = ref.stem if ref.suffix.lower() in (*FORMATS, '.vmt', '.vtf') else ref.name
        stem = stem or 'Default'
        name = self.names(stem)
        mat = bpy.data.materials.new(stem)
        mat.use_nodes = True
        mat['oras_smd_material'] = label
        mat['oras_name'] = name
        mat['oras_cutout'] = True
        tex = mat.node_tree.nodes.new('ShaderNodeTexImage')
        tex.location = (-620, 260)
        tex.name, tex.label = 'ORAS Texture 0', label
        tex['oras_unit'], tex['oras_name'] = 0, export._label(stem)
        file = self._find(root, ref, stem)
        if file:
            if file not in self.images:
                image = bpy.data.images.load(str(file), check_existing=False)
                if not image.size[0] or not image.size[1]:
                    raise ValueError(f"Unable to read '{file.name}'")
                if self.pack:
                    image.pack()
                image['oras_name'] = tex['oras_name']
                self.images[file] = image
            import_model._link(mat, tex, self.images[file])
        elif self.load and label.casefold() not in {'no_material', 'default', 'null', 'null.bmp'}:
            self.missing.add(label)
        self.materials[key] = mat
        return mat
