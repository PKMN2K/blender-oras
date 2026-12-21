<!--
Keep this document short & concise,
linking to external resources instead of including content in-line.
See 'release/text/readme.html' for the end user read-me.
-->

Blender ORAS
============

This fork of Blender 4.5.17 LTS adds built-in ORAS import and export commands.

- **File → Import → Ultra Sun Assets** imports players, trainers, Pokémon and forms, props, scenery, interface images and skeletal Actions. **Ultra Sun Player** offers outfit and palette controls. [Asset import guide](doc/oras.md#import-ultra-sun-assets)
- **3D Viewport → N → ORAS → Grease Pencil Font** creates an editable font sheet and exports drawn glyphs as a TrueType font. [Font guide](doc/oras.md#draw-a-font)
- **File → Import → Valve StudioMDL Data (.smd)** reads a reference model and matching animations together. It also adds skeletal clips to a selected armature. [SMD settings and examples](doc/oras.md#import-smd-files)
- **File → Import → Nintendo 3DS ORAS** opens a model and its texture and motion packs together. You can also select a rig and import its companions later.
- **File → Export → Nintendo 3DS ORAS** writes models, textures, skeletal Actions and material animations as BCH v33 or Gen 6 resources.
- **3D Viewport → N → ORAS** adds keyable material tracks for facial expressions, texture swaps, UVs and colors.
- **File → Export → ORAS Material Animation** writes a companion BCH or updates material slots in a copy of an existing pack.
- **File → Export → ORAS Keep Original Shaders** edits bind positions in an original model copy, preserving its shader data. Blender previews the PICA combiners with approximate lighting.
- **File → Export → ORAS Replace Motion** edits an occupied skeletal animation slot in a copy of a BCH, BS, PB, PK, MM or raw GF1 file.

[Installation, import, motion replacement, format limits and tests](doc/oras.md) ·
[Source](scripts/startup/bl_operators/oras_bch) · [Packaging](tools/oras)

In-game compatibility is experimental. Use a backup of the original decompressed pack.

Blender
=======

Blender is the free and open source 3D creation suite.
It supports the entirety of the 3D pipeline—modeling, rigging, animation, simulation, rendering, compositing,
motion tracking and video editing.

![Blender screenshot](https://code.blender.org/wp-content/uploads/2018/12/springrg.jpg "Blender screenshot")

Project Pages
-------------

- [Main Website](http://www.blender.org)
- [Reference Manual](https://docs.blender.org/manual/en/latest/index.html)
- [User Community](https://www.blender.org/community/)

Development
-----------

- [Build Instructions](https://developer.blender.org/docs/handbook/building_blender/)
- [Code Review & Bug Tracker](https://projects.blender.org)
- [Developer Forum](https://devtalk.blender.org)
- [Developer Documentation](https://developer.blender.org/docs/)


License
-------

Blender as a whole is licensed under the GNU General Public License, Version 3.
Individual files may have a different but compatible license.

See [blender.org/about/license](https://www.blender.org/about/license) for details.
