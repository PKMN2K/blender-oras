# SPDX-FileCopyrightText: 2026 Blender ORAS contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a standalone extension and optionally integrate the fork into a Windows distribution."""

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[2]
STARTUP = ROOT / 'scripts/startup'
PACKAGE = STARTUP / 'bl_operators/oras_bch'
SOURCE_HASH = '282b9bfc14065d6341c0d70d83992f80bde09d99e0099bff260c94bbec93803d'
DIST = 'Blender-ORAS-0.6.1/'
HELP = """Blender ORAS 0.6.1 | Unofficial Blender 4.5.17 LTS distribution for Windows x64
Extract the entire directory and start blender.exe. No extension is required.

Choose File > Import > Ultra Sun Assets for characters, Pokémon, scenery
and images. Select your plain .3ds or a numbered file in RomFS a/#/#/#.
Choose Battle or Overworld. Enter an archive ID, a range or all.
Use Ultra Sun Player for outfit controls. See ORAS-Guide.md for examples.

To draw a font, press N in the 3D Viewport and open ORAS > Grease Pencil
Font > New Font Sheet. Draw on frame 1, then choose Export Font (.ttf).

For StudioMDL files, open File > Import > Valve StudioMDL Data (.smd).
Select the reference model and any matching animation SMDs together.
For SPICA and Ohana3DS exports, choose Y Up if Automatic guesses wrong.
To add more clips, select the rig and import the animation SMDs.

Use File > Import > Nintendo 3DS ORAS. Select a model, texture pack and
motion pack together, or select an imported rig and add the companions later.
Choose Actions in the Action Editor. Set Motion Slot to 0 for all clips.
Press N in the 3D Viewport and open ORAS to edit facial and material keys.
Use ORAS > Omega Ruby Lighting to preview selected models, load a lighting
reference and switch the scene to Standard sRGB. See ORAS-Guide.md.
Use Export > ORAS Material Animation to write only the material companion.
Export > ORAS Keep Original Shaders updates bind positions in a model copy.
Select the mesh or armature. Open File > Export > Nintendo 3DS ORAS.
For an existing game asset, use File > Export > ORAS Replace Motion.
Select the original decompressed motion file and an occupied slot, then
save a separate copy. Check ORAS-Guide.md for supported layouts and limits.

Double-click Check-ORAS.cmd to test this installation with
generated scenes. Check the final result in each suite in ORAS-test.log.
Some tests deliberately exercise invalid inputs and log expected errors.

Modified startup scripts register the importer and exporter in the File menu.
The Blender executable and other bundled components are from the official ZIP.
The original license notices are included. The ORAS code is GPL-3.0-or-later.
Corresponding source and packaging script
https://github.com/PKMN2K/blender-oras/tree/oras-bch
Upstream archive and checksums
https://download.blender.org/release/Blender4.5/

This independent project has no affiliation with Blender Foundation, Nintendo,
Game Freak or The Pokemon Company. Runtime compatibility is experimental.
"""


def digest(source):
    h = sha256()
    for block in iter(lambda: source.read(1024 * 1024), b''):
        h.update(block)
    return h.hexdigest()


def extension(out):
    dest = out / 'ORAS-IO-0.6.1.zip'
    with ZipFile(dest, 'w', ZIP_DEFLATED) as z:
        for p in sorted(PACKAGE.glob('*.py')):
            z.write(p, p.name)
        z.write(Path(__file__).with_name('blender_manifest.toml'), 'blender_manifest.toml')
        z.write(ROOT / 'doc/license/GPL3-license.txt', 'LICENSE')
        z.write(ROOT / 'doc/oras.md', 'ORAS-Guide.md')
    print(dest, flush=True)


def windows(source, out):
    with source.open('rb') as f:
        if digest(f) != SOURCE_HASH:
            raise ValueError('Expected the official blender-4.5.17-windows-x64.zip')
    dest = out / 'Blender-ORAS-0.6.1-Windows-x64.zip'
    files = [STARTUP / 'bl_operators/__init__.py', STARTUP / 'bl_ui/space_topbar.py',
             *sorted(PACKAGE.glob('*.py'))]
    patches = {'4.5/scripts/startup/' + p.relative_to(STARTUP).as_posix(): p for p in files}
    with ZipFile(source) as src, ZipFile(dest, 'w', ZIP_DEFLATED, compresslevel=5) as dst:
        for info in src.infolist():
            name = info.filename.split('/', 1)[1]
            if not name or name in patches or '/__pycache__/' in name:
                continue
            if info.is_dir():
                dst.writestr(DIST + name, b'')
                continue
            with src.open(info) as f, dst.open(DIST + name, 'w') as g:
                shutil.copyfileobj(f, g, 1024 * 1024)
        for name, p in patches.items():
            dst.write(p, DIST + name)
        dst.writestr(DIST + 'portable/', b'')
        for test in sorted(Path(__file__).parent.glob('test_*.py')):
            dst.write(test, DIST + 'tests/' + test.name)
        cmd = Path(__file__).with_name('Check-ORAS.cmd').read_text()
        dst.writestr(DIST + 'Check-ORAS.cmd', cmd.replace('\n', '\r\n'))
        dst.writestr(DIST + 'START-HERE.txt', HELP)
        dst.write(ROOT / 'doc/oras.md', DIST + 'ORAS-Guide.md')
        dst.write(ROOT / 'doc/license/GPL3-license.txt', DIST + 'ORAS-LICENSE.txt')
    with ZipFile(dest) as z, ZipFile(source) as original:
        if z.testzip() or len(z.namelist()) != len(set(z.namelist())):
            raise RuntimeError('Corrupted Windows ZIP or duplicate entries')
        for name, p in patches.items():
            if z.read(DIST + name) != p.read_bytes():
                raise RuntimeError('Script mismatch in ' + name)
        with z.open(DIST + 'blender.exe') as a, original.open('blender-4.5.17-windows-x64/blender.exe') as b:
            if digest(a) != digest(b):
                raise RuntimeError('Windows executable mismatch')
    print(dest, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--windows', type=Path, help='Official Blender 4.5.17 Windows x64 ZIP')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    extension(args.out)
    if args.windows:
        windows(args.windows, args.out)
