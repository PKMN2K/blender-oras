<!--
Keep this document short & concise,
linking to external resources instead of including content in-line.
See 'release/text/readme.html' for the end user read-me.
-->

Blender ORAS
============

This fork of Blender 4.5.17 LTS adds two built-in commands under **File → Export**.

- **Nintendo 3DS ORAS** exports models, base-color textures and skeletal Actions as BCH v33 or Gen 6 resources.
- **ORAS Replace Motion** edits an occupied skeletal animation slot in a copy of a BCH, BS, PB, PK, MM or raw GF1 file.

[Installation, motion replacement, format limits and tests](doc/oras.md) ·
[Exporter source](scripts/startup/bl_operators/oras_bch) · [Packaging](tools/oras)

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
