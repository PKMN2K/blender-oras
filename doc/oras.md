# Blender ORAS • 0.2.0

This unofficial Blender 4.5.17 LTS fork reads and writes Nintendo 3DS H3D resources and Gen 6 skeletal motions. The commands in **File → Import** and **File → Export** use Blender's built-in startup scripts. They run offline without a converter or SDK.

**Compatibility is experimental.** Tests cover binary decoding, pose values and generated containers. In-game playback, rendering, events, memory limits and compatibility with individual retail assets remain unverified. Keep the original extracted assets and backups of your project.

## Get started

- **Windows distribution** — Extract the entire ZIP to a writable folder, start `blender.exe` and open a copy of your scene. The original Blender executable is bundled with the fork's startup files. An empty portable folder keeps settings local.
- **Stock Blender 4.3 or 4.5** — In Edit → Preferences → Add-ons, open the menu at the upper right, choose Install from Disk and select `ORAS-IO-0.2.0.zip` intact. It replaces the 0.1.0 extension under the same ID. Enable it if necessary. Choose only one installation method.
- **Source** — Build the `oras-bch` branch using Blender's normal build steps. No additional CMake options are needed. For development, copy the two modified startup scripts and the `oras_bch` package into the matching 4.5.17 installation's `4.5/scripts/startup` directory, retaining the relative paths.

## Import a model and its companions

1. In Object Mode choose **File → Import → Nintendo 3DS ORAS**. In the file browser select one character's extracted model, matching texture pack and motion pack together. Use Ctrl-click for multiple files. File headers determine the layout, including when a PC package has a .bch or .bin filename.
2. Leave **Pack Textures** and **Skeletal Actions** enabled. A **Motion Slot** of 0 reads every occupied slot. Use 1 or higher to load a specific motion. Leave **Scale** at 1 for game units. If using another scale, use its reciprocal on export.
3. Switch to Material Preview to see the textures. Select the armature and use **Dope Sheet → Action Editor** to choose an Action. The first imported clip becomes active on a new rig. Adjust the playback end when changing to a longer Action. GF1 names use the source filename and the original one-based slot number.
4. Save the .blend. Images are packed and imported Actions have Fake User enabled. The original files stay unchanged. To import companions later, select the armature or a bound mesh and run the same command on the companion files. If an Action is already active, the importer leaves it active.

| Input | Editable result |
| --- | --- |
| BCH v33 or PC containing BCH | Meshes, UV sets, vertex colors, normals, named bones, vertex groups, armature modifiers and materials. Optional separate shadow models start hidden. |
| PT or BCH texture resources | Embedded images matched by the original texture names. Separate normal or alternate sampler images are retained as labeled nodes. |
| PB, PK, BS or raw GF1 | Indexed skeletal Actions, including sparse tables, linear keys and Hermite curves. Without a selected armature a raw GF1 skeleton can supply its own rig. |
| MM with BCH and GF1 | Field model and motion together. |
| BCH skeletal animation | Named quaternion or Euler tracks for the included model or selected rig. |
| Nintendo LZ10 or LZ11 | Transparent decompression on import. Export and Replace Motion work with unpacked resources. |

Some PC files contain only a main model and shadow. Gray materials in that case indicate missing texture files. Select the rig and import the matching PT or texture BCH. Import one color variant at a time. Duplicate image names within a selection use the first matching image.

The material preview uses the primary sampler. The shader reference, three texture names, wrap settings and UV transformations are recorded for re-export through **Imported Settings**. The exporter rebuilds draw calls and uses a simplified material. It does not reproduce all PICA effects, shader code or render layers. Export **Model Only** to keep external texture names when the images are unavailable.

Actions are sampled into editable local location, quaternion and scale curves. The importer checks the skeleton and parent relationships for GF1. A mismatch cancels the import. Use a matching rig with its original axes. **Set Scene to 30 fps** changes the current scene rate. Disable it to adapt Action timing to the existing rate. Select a single slot for large packs.

## Replace a motion used by ORAS

1. Use a decompressed original motion resource for the exact character and game slot. A GARC, ROM or compressed file must first be unpacked separately. Keep its filename, archive index and original compression settings for reinsertion.
2. Select the matching armature in Object or Pose Mode. Keep its original ASCII bone names, parent relationships, scale and bind pose. Use the same rig for all Actions. Set **Scale** to convert Blender distances into the model's units. Check root motion and foot placement.
3. In the Action Editor make the intended Action active. Choose **File → Export → ORAS Replace Motion**. Set **Original Pack** to the extracted file. Choose **First Motion Slot** by the table in that file. Slot 1 means the first animation, including for GF1 where slot 0 holds the skeleton. Empty slots are rejected. The panel shows the format, bone count, slot count and duration. BCH also shows the clip name.
4. Leave **Match Original Duration** on to fit the Action to the original interval count. Choose **Active Action** for one replacement. For batches, choose **All Matching Actions** and filter by name. This overwrites consecutive occupied slots in alphabetical order. Use zero-padded names and check the sequence. The exporter will stop if the requested range contains an empty slot.
5. Write a **new file**. Inspect the result with a compatible reader. Reinsert it at the same index using your archive tools and test on a backup. Check the first pose, loop boundary, feet, camera timing and transition back to idle. Motion length changes do not retime companion events.

| Input to Replace Motion | What is written |
| --- | --- |
| BS, PB or PK with GF1 in section 0 | Edited GF1 in the original wrapper. Other sections, skeleton data, unedited clips and empty slots are retained. |
| MM with BCH in section 0 and GF1 in section 1 | Edited GF1 with the original model section retained. |
| Raw GF1 motion pack | Original skeleton and slot layout with replaced skeletal motion. |
| BCH v33 with named skeletal animations | Original names, order, loop settings, target bone lists and other resources. New H3D quaternion tracks are appended. Start from a clean original to avoid accumulating unused data. |

A file's contents determine the layout. Extracted files can use a `.bin` suffix. The exporter checks headers and refuses to overwrite the selected original. If the chosen file has no supported motion table, use the corresponding motion member of the archive.

GF1 uses its own skeleton, indexed clips, compact 3-bit channel types, Euler rotations, translations and scale. The writer keeps constant and rest channels compact, uses linear keys for animated values, switches from 8-bit to 16-bit frame indices for long Actions and rebuilds offsets and sizes. The template's rest transforms are used to map local motion into the target bone axes. Check world-space targets and IK in the game. A new raw pack uses the Origin subtree or adds an implicit Origin for a differently named root. Extra helper bones outside that subtree cannot carry movement.

## Export a new model or standalone resource

Select bound meshes or one armature with visible bound meshes, then use **File → Export → Nintendo 3DS ORAS**. With Selected Objects off, visible objects are considered. Specify the original model name and shader reference when targeting a particular slot.

| Output | Use |
| --- | --- |
| BCH • Model, Textures & Actions | Self-contained v33 H3D model, base-color textures and optional named skeletal tracks. Good for checking an export. |
| BCH • Model Only, Textures Only or Skeletal Animations | Separate H3D resources. Use the same selection and names for separate model and texture exports. |
| GF1 • New Motion Pack | Raw indexed skeleton and motions for tools or a custom pack. |
| MM • Field Model & Motions | Two sections containing BCH and GF1. |
| PC • Model or PT • Textures | Minimal one-section wrapper around a BCH resource. |

New containers lack original game-specific metadata, shader binaries and companion tracks. **Replace Motion** is the preferred path for an existing slot. A combined BCH or a new GF1 pack by itself is insufficient to replace a full battle archive.

### Preparing a scene

- Use one armature, triangulatable geometry and up to four weights per vertex. The writer normalizes the strongest four, splits draws into palettes of at most 20 bones and uses 16-bit indices. Unweighted skinned vertices fall back to the first bone. Positions use (X, Z, −Y). Avoid shear and zero scale.
- Skinned meshes use bind geometry. Apply any needed topology modifiers to a copy first. Static mesh modifiers are optional. Vertex colors, split normals and up to two UV sets are written. Check the active render UV map.
- Connect an Image Texture directly to Principled BSDF Base Color or choose a constant color. Bake complex nodes first. Each side must be a power of two from 8 through 1024. Optional resizing affects only the exported copy. Choose RGBA8, RGB8, RGBA5551, RGB565, RGBA4, ETC1 or ETC1A4. ETC1A4 supports lossy RGB with 4-bit alpha. One mip level is written.
- **Imported Settings** uses each imported material's saved shader reference and original UV metadata. New materials default to `0@PokePack`. Pick another shader to override the imported settings and use standard base-color export. Check materials, cutouts and lighting in the intended renderer.
- **Active Action** and **All Matching Actions** bake individual Actions, isolating the NLA stack. The latter matches pose-bone curves by name. **Scene Timeline** evaluates the scene range including NLA and constraints. Sampling uses 30 frames per second with the endpoint included. A 30-frame interval has 31 samples. Keep cyclic endpoints consistent. Newly authored BCH clips can follow the Action's Cyclic setting. GF1 playback is controlled externally.
- Only skeletal animation is authored. Shape keys, animated materials, eye texture changes, visibility keys, particles, event editing, archive compression and ROM repacking are outside this exporter. Original companion sections are retained during GF1 replacement.

## Development and tests

From the repository root, with the fork on the executable path, run

```sh
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_export.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_import.py
python3 tools/oras/package.py --out dist
```

For a Windows package, pass `--windows /path/to/blender-4.5.17-windows-x64.zip` to the packaging command. It checks the SHA-256 of the [upstream ZIP](https://download.blender.org/release/Blender4.5/), integrates the scripts, then checks CRCs, script contents and executable identity.

For independent validation, open a new BCH with [SPICA](https://github.com/gdkchan/SPICA) and inspect its model, texture and skeletal dictionaries. Use SPICA's GF1MotionPack reader on the raw GF1 section and [gf1motion](https://github.com/Drizz1le/gf1motion) on compatible PB/PK files. Compare decoded local matrices at each frame with the evaluated rig. Check that all unrelated motion slots and companion sections still match. [n3ds_importer](https://github.com/sxrmss/n3ds_importer) informed the texture and model work. Reader support varies by BCH version.

All tests in the repository generate their own data. No commercial assets or game binaries are included. This independent project is unaffiliated with Blender Foundation, Nintendo, Game Freak and The Pokémon Company.
