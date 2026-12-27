# Blender ORAS • 0.6.2

This unofficial Blender 4.5.17 LTS fork reads and writes Nintendo 3DS H3D resources and Gen 6 skeletal motions, facial texture animations and material tracks. The commands in **File → Import** and **File → Export** use Blender's built-in startup scripts. They run offline without a converter or SDK.

**Compatibility is experimental.** Tests cover binary decoding, pose values and generated containers. In-game playback, rendering, events, memory limits and compatibility with individual retail assets remain unverified. Keep the original extracted assets and backups of your project.

## Get started

- **Windows distribution** — Extract the entire ZIP to a writable folder, start `blender.exe` and open a copy of your scene. The original Blender executable is bundled with the fork's startup files. An empty portable folder keeps settings local.
- **Stock Blender 4.3 or 4.5** — In Edit → Preferences → Add-ons, open the menu at the upper right, choose Install from Disk and select `ORAS-IO-0.6.2.zip` intact. It replaces the previous ORAS extension under the same ID. Enable it if necessary. Choose only one installation method.
- **Source** — Build the `oras-bch` branch using Blender's normal build steps. No additional CMake options are needed. For development, copy the two modified startup scripts and the `oras_bch` package into the matching 4.5.17 installation's `4.5/scripts/startup` directory, retaining the relative paths.

## Import Ultra Sun assets

In Object Mode, choose **File → Import → Ultra Sun Assets**. Select your own unencrypted Ultra Sun image (`CTR-P-A2AA`) or any numbered file inside the extracted RomFS tree `a/#/#/#`. Keep the sibling archives in their original folders. The reader leaves the source unchanged. Choose a category in the file browser sidebar before importing. Press **N** if the sidebar is hidden.

### Characters

Choose **Players, Trainers & NPCs**, then **Battle** or **Overworld**. Enter `0` for the male player or `1` for the female player. An empty field selects the first record in that category. The search suggestions show internal model names alongside their IDs.

| Entries | Selection |
| --- | --- |
| `4` | One zero-based archive entry |
| `0,1,4-8` | Both players and any matching trainer records in the range |
| `tr0001` | Every record whose internal name contains this text |
| `all` | Every matching entry in the current category and version |

Battle has 128 human records and overworld has 188, counting both players in each. Repeated internal names may have different motion banks. The rig and mesh custom properties retain the source entry. Choose **Character Props** for balls, items and objects, **Overworld Pokémon** for field-specific characters, and **Clothing & Accessories** for individual wardrobe parts. An individual part may use a local attachment space, an untinted texture, or its own short rig.

For large selections, try **Rest Pose** or **First Loop** first. **All in Bank** can create thousands of Actions. **Grid Columns** and **Spacing** arrange the imports in the XY plane. Zero spacing keeps shared origins. Scale 1 preserves game units. Scale 0.01 gives a typical human a height near 1.5 Blender units. Use **Frame Selected** and **Material Preview** to see the packed textures. Turn on **Extra Textures** for additional masks and maps in individual character, part and Pokémon packages.

### Player options

**File → Import → Ultra Sun Player** provides the outfit controls. Choose the player and version, then set the hat, backpack, Z-Power Ring, skin, eyes and hair. Hat visibility also selects the hair geometry. Multi-part outfits share one armature and editable palette nodes.

| Player | Version | Bones with hat | Idle slot | Skeletal Actions in base bank |
| --- | --- | ---: | ---: | ---: |
| Male | Battle | 79 | 5 | 4 |
| Male | Overworld | 60 | 1 | 139 |
| Female | Battle | 82 | 5 | 4 |
| Female | Overworld | 61 | 1 | 141 |

### Pokémon, locations and images

| Category | How to choose |
| --- | --- |
| Pokémon & Forms | National Dex 1–807, or 808 for the egg. Start with form slot 0. Choose **Shiny** for the alternate textures. Form slots follow the model directory, including unused slots. |
| Battle Background | Entries 0–165 in `a/0/8/1`. The final two entries are lighting data. |
| Field Map | Map 0–335. **Include Terrain** follows the tile references to `a/0/8/6` and binds the map texture set. Game coordinates can be far from the origin. Increase viewport clip distance or lower the import scale. |
| Field Object | Choose a geometry entry in `a/0/8/6` and the map that supplies its textures. Some entries are empty. |
| Scenery Parts | Entries 0–17 in `a/1/6/6`. |
| Scene Asset and Effect Asset | Individual resources in `a/0/8/7` and `a/0/9/8`. These archives mix models, pictures, motions and unsupported event data. |
| Pokémon Pictures, Icons and Portraits | Zero-based image entries in `a/2/4/4`, `a/2/5/7` and `a/2/7/3`. Their numbering differs from the National Dex. |
| Interface Images | Choose a layout GARC and entry. For the opening player portraits use GARC 99, entry 1. Other examples are 67, 79 and 242. |
| Other GARC Entry | Use the three path digits and zero-based entry, for example GARC 174 and entry 4. |
| Loose File | Select an unpacked CM, PC, BG, GFL2 model pack, model, texture, v6 motion, FLIM or supported ALYT/SARC. A loose mesh needs its companion resources for a complete material. |

Images are packed into the file and placed on textured planes. Use the **Image Editor** to inspect or save one. An icon may contain multiple frames. Interface layouts are imported as separate textures.

### Motions and limits

Choose **First Loop**, **All in Bank**, **One Slot** or **Rest Pose**. The first loop option falls back to the first compatible clip or the rest pose. Slots start at 1 and count gaps. Pokémon have four separate banks. **Apply Travel to Origin** includes the movement channel when the rig has an Origin bone. **Set Scene to 30 fps** uses the game's time base. Otherwise the importer scales keys to the scene frame rate.

To add a separate skeletal bank, select a matching armature, choose the file or archive entry, then import. Existing active Actions are preserved. Bone names are checked, but identical names alone cannot guarantee a matching pose. Use **Dope Sheet → Action Editor** on the rig to switch Actions and adjust the playback range.

This is a visual asset importer. Base texture shading, cutouts and static face atlases approximate the game. The importer skips geometry-shader particle points, specialized shaders, material and visibility animation, camera and light tracks, audio and scripts. Map geometry excludes scripted NPC and event placement. Effect locators with a zero bind scale use a unit scale on that axis. The existing ORAS exporters target Gen 6. Ultra Sun export and ROM repacking are unsupported.


## Draw a font

1. Press **N** in the 3D Viewport. Under **ORAS → Grease Pencil Font**, choose **New Font Sheet**. Give the family a name. Game Latin includes 94 printable ASCII characters plus 32 accented letters and symbols. Custom accepts up to 512 distinct printable characters from the Unicode Basic Multilingual Plane. Paste any extra letters before creating the sheet. The exporter adds space automatically.
2. The sheet opens in its own scene. Keep the **Ink** object active and draw on frame 1. In a saved sheet, use **Draw Ink** to enter Draw Mode. Choose a solid round pen. Use the green line as the baseline, the dashed line for lowercase height and the solid upper line for capitals. Leave space below for descenders and above for accents. Keep the complete stroke inside its box.
3. The arrows move between cells. Click the middle letter to reframe it. **Find** accepts one character. **Sheet** shows the entire page and **Next Blank** finds an unfinished character. Write in any order. A stroke belongs to the box where you draw it.
4. Save the editable .blend. **Stroke weight** sets the uniform export thickness in ems. **Use pen pressure** scales that thickness by point radius relative to the median on this sheet. **Side spacing** and **Space width** are in thousandths of an em. **Use capitals for blank a–z** maps only undrawn lowercase letters to their capitals.
5. Choose **Export Font (.ttf)** or **File → Export → Grease Pencil Font**. Only characters with ink are exported. An empty sheet, a stroke crossing a cell boundary or ink beyond the safe area stops the export before replacing an existing file. Reduce weight if the ink is too close to an edge.

The TrueType font contains monochrome outlines. Overlapping strokes merge and rings preserve their holes. Export reads the raw points of visible layers at frame 1 in the sheet's local XY plane. Use drawn strokes for outlines. Material fills, holdouts, textures, modifiers, color, animated frames, ligatures, kerning pairs and script shaping are outside this workflow. Use the eraser to edit the actual lines. The guide labels, paper and other scene objects are excluded.

## Import SMD files

Choose **File → Import → Valve StudioMDL Data (.smd)** in Object Mode, or drop SMD files over the 3D Viewport. This importer is included in both the portable build and the extension.

1. Select the reference model and its matching animation files together. For example, select **body.smd**, **idle.smd** and **walk.smd**. Files with triangles become meshes. Each animation becomes an Action named after its file. The reference can include several frames of its own. Model parts can share one armature if their joint names, parent relationships and bind poses match. Import unrelated characters separately.
2. Leave **Armature** on **Automatic**. Models create a new rig. To add clips later, select an existing armature or a bound mesh and import just the animation files. The importer checks bone names and parents even if the numerical IDs differ. It keeps any active Action, which you can switch in **Dope Sheet → Action Editor**. Choose **Create New** for a separate rig. Without a model or selected rig the first pose supplies the rest pose.
3. If a model appears sideways, choose **3DS / SPICA / Ohana3DS • Y Up** or **Valve / Source • Z Up** and reimport. Automatic uses an imported rig’s orientation or common names such as **Origin**, **pm0001** and **ValveBiped**. The fallback is Z up. Y up flips V by default. Change **UV Origin** separately if a texture looks upside down. Scale affects the mesh and joint translations together. A previously imported rig keeps its scale.
4. Set **Source FPS** to the animation’s original rate. The default is 30. SMD frame numbers start at frame 1 in Blender with their spacing preserved. Disabling **Set Scene FPS** retimes the keys for the current scene rate. An existing active Action also keeps the scene rate unchanged.
5. Switch to Material Preview. **Find Textures** matches image names in the SMD directory, relative subfolders and nearby **textures** or **materials** folders. Use **Texture Folder** to supply a different root. Images are packed by default. A missing image leaves an editable material. For 3DS textures you can also select the rig and import a matching PT or texture BCH through **Nintendo 3DS ORAS**.
6. To export, select the armature, choose **File → Export → Nintendo 3DS ORAS**, and pick **Active Action** or **All Matching Actions**. Check the target skeleton, material names, shader reference, scale and texture dimensions. Use a matching original motion pack for slot replacement. SMD imports have no original BCH layout for **Keep Original Shaders**.

### Supported SMD data

- Text StudioMDL version 1, including rigid GoldSrc vertices and weighted Source vertices. Version 3 vertex records can contain extra UV pairs. Blender imports up to eight UV maps. The ORAS model writer keeps up to two UV sets and the strongest four skin weights per vertex.
- Model-space triangles, corner normals and UV seams, named materials, bone hierarchies and parent-local skeletal animation. Omitted joints hold their previous pose at a time marker. The importer accepts UTF-8 and Windows-1252 text.
- Loose PNG, TGA, BMP, JPEG, TIFF, DDS and WebP textures that Blender can decode. For Valve materials, supply a converted image with the same base name as the material.

This is an SMD importer. It does not read compiled MDL files, run QC or VMT scripts, decode VTF textures, import VTA vertex animation or write SMD. SMD does not supply ORAS shader programs, material animations or bone scale animation. Keep those companion assets separately. Models exported by SPICA can use texture names in place of the original material names. Check the names before attaching any facial tracks.

## Import a model and its companions

1. In Object Mode choose **File → Import → Nintendo 3DS ORAS**. In the file browser select one character's extracted model, matching texture pack and motion pack together. Use Ctrl-click for multiple files. File headers determine the layout, including when a PC package has a .bch or .bin filename.
2. Leave **Pack Textures**, **Skeletal Actions** and **Facial and Material Actions** enabled. A **Motion Slot** of 0 reads every occupied slot. Use 1 or higher to load a specific motion. Leave **Scale** at 1 for game units. If using another scale, use its reciprocal on export.
3. Switch to Material Preview to see the textures. Select the armature and use **Dope Sheet → Action Editor** to choose an Action. The first imported clip becomes active on a new rig. Adjust the playback end when changing to a longer Action. GF1 names use the source filename and the original one-based slot number.
4. Save the .blend. Images are packed and imported Actions have Fake User enabled. The original files stay unchanged. To import companions later, select the armature or a bound mesh and run the same command on the companion files. If an Action is already active, the importer leaves it active.

| Input | Editable result |
| --- | --- |
| BCH v33 or PC containing BCH | Meshes, UV sets, vertex colors, normals, named bones, vertex groups, armature modifiers and materials. Optional separate shadow models start hidden. |
| PT or BCH texture resources | Embedded images matched by the original texture names. Separate normal or alternate sampler images are retained as labeled nodes. |
| PB, PK, BS or raw GF1 | Indexed skeletal Actions, including sparse tables, linear keys and Hermite curves. Without a selected armature a raw GF1 skeleton can supply its own rig. |
| MM with BCH and GF1 | Field model, motion and an optional third BCH for animated materials. |
| BCH material animation, including PB/PK members and a nested BS companion bank | Editable rig properties with Action keys for the corresponding materials. |
| BCH skeletal animation | Named quaternion or Euler tracks for the included model or selected rig. |
| Nintendo LZ10 or LZ11 | Transparent decompression on import. Export and Replace Motion work with unpacked resources. |

Some PC files contain only a main model and shadow. Gray materials in that case indicate missing texture files. Select the rig and import the matching PT or texture BCH. Import one color variant at a time. Duplicate image names within a selection use the first matching image.

Use **Omega Ruby Lighting** to preview supported models in Material Preview or Rendered mode. **Imported Settings** records the shader reference, sampler names, wrap settings, material colours, texture stages and UV transformations for re-export. The exporter rebuilds draw calls and uses a simplified material. It does not reproduce all PICA effects, shader code or render layers. Export **Model Only** to keep external texture names when the images are unavailable.

Actions are sampled into editable local location, quaternion and scale curves. The importer checks the skeleton and parent relationships for GF1. A mismatch cancels the import. Use a matching rig with its original axes. **Set Scene to 30 fps** changes the current scene rate. Disable it to adapt Action timing to the existing rate. Select a single slot for large packs.

## Animate eyes, expressions and materials

1. Import the model with the matching texture and animation files. Choose Material Preview. Select the rig and switch Actions in the Action Editor. Skeletal and material clips with the same BCH name play together. GF1 companions pair by slot. Different durations use the skeletal Action range. Select a separate Action to play an unpaired clip.
2. To author a new channel select a skinned mesh and activate its material. Press **N → ORAS → Add ORAS Material Track** in the 3D Viewport. Choose the target. Blender inserts a key at the current frame on the rig. For a new material connect an Image Texture directly to the Principled BSDF Base Color first.
3. Scrub to another frame, change the property in the **ORAS** sidebar and press **I** over it. In the Graph Editor the curves appear in **ORAS Materials**. For a blink use **Constant** interpolation. For a scroll use **Linear**. Rotation uses radians. For **Texture 0**, enter Blender image names separated by commas in index order. Keep the images packed. Key integer indices starting at 0. The sidebar displays the current image name.
4. Choose **File → Export → ORAS Material Animation** for a standalone BCH, or use the combined BCH output with **Material Animations** enabled. **Active Action** and **All Matching Actions** sample keyed properties at 30 fps. **Scene Timeline** bakes only the skeleton. Raw GF1 carries the skeleton separately. For a new MM, a third BCH member carries the keyed materials.
5. To update existing material slots choose **Output → ORAS • Replace Material Slots** with an original decompressed BCH, PB, PK, BS or MM. Select the first target slot, leave **Match Original Duration** enabled, and save a new file. To edit both bones and materials in a pack, run **Replace Motion** first, then use its result as the original for the material pass. Use a different destination for each pass.

**Slot numbering** starts at 1. In standalone BCH or the third MM member it follows the material dictionary. In PB/PK it starts after the skeletal member. In BS it starts at the first entry of the nested second member. Empty members count as slots. A member holding multiple clips consumes consecutive slots. Verify the order against the target pack. Replacement retains the original name, loop flag and unaffected members. It re-encodes sampled keys in the edited clip, including pre-existing channels. Start from a clean copy to avoid accumulating unused data.

### Convert a face atlas

A rig Action with an integer property named **Expression** can be exported directly. Use the first cell for the bind UVs. Set **Columns** and **Rows** and enter the exact exported **Face Material** name if Blender cannot identify a single eye material. The default is a 4 × 2 atlas with zero-based cells in reading order from the upper left. The exporter writes a stepped H3D UV0 translation. This assumes the default unit-scale Maya UV transform and a single UV0 eye material. Disable **Convert Expression Keys** when keying UV0 offsets manually. Arbitrary Geometry Nodes, drivers and shader-node graphs are outside this conversion.

| H3D targets | Playback and export |
| --- | --- |
| UV0, UV1 and UV2 scale, rotation and offset | Animated Mapping nodes for three UV transform conventions. |
| Samplers 0, 1 and 2 | Stepped texture selection by name. Each sampler previews the first 128 names. |
| Six constants, emission, ambient, diffuse, two specular colors, three borders and blend color | Editable RGBA curves. Preview depends on the active combiners. Lighting, borders and blending can differ from hardware. |

## Preserve shaders while editing a model

**File → Export → ORAS Keep Original Shaders** makes a copy of an original decompressed model. Import it with this version, make small position edits in Edit Mode, return to Object Mode and select the imported meshes or their armature. Choose the same original file and save a separate copy. Blender checks the BCH fingerprint, vertex IDs, triangle order, transforms and storage range. Packed integer positions round to the nearest representable value. A no-edit export should match the original byte for byte.

Only bind positions change. Shader programs, GPU commands, materials, lighting tables, texture and animation data, normals, bounds and unrelated sections stay in place. Edits to UVs, weights, normals, other attributes and poses are ignored in this mode. Keep edits inside the original bounds. For topology changes use normal model export. For texture changes use a separate texture export.

## Omega Ruby lighting

**File → Import → Nintendo 3DS ORAS** enables **Preview PICA Combiners** and **Omega Ruby Lighting** by default. For a model stored separately from its images, select the model PC and its texture PT together. For an existing project, select a mesh or its armature and open **3D Viewport → N → ORAS → Omega Ruby Lighting**. Choose **Apply to Selected ORAS Models**. Switch to Material Preview or Rendered mode.

The preview creates an emission output for the computed surface colour. Scene lamps and the studio HDRI would otherwise light the model twice. The original output stays in the material. **Restore materials** reactivates it. Materials shared with unselected objects remain shared. Make a single-user copy first if those objects need different lighting. Reapply after replacing or painting a packed texture.

**Use Standard sRGB Display** applies to the whole scene. It sets Standard, the neutral look, zero exposure, unit gamma, no curves and no dithering. Disable this import option to keep your colour grading. For existing scenes, use **Standard sRGB** for the comparison and **Restore display** to return to the previous settings.

| Control | Preview |
|---|---|
| Pokémon portrait | Inspect a custom model under a light that follows the camera. Highlights and rim lighting are subdued. This is an artistic preview. |
| Pokémon near / far | Use the two directions measured in the opening battle. Standard PokePack materials decode object-space normal maps in game coordinates. Surfaces without a normal map use geometry normals. |
| Battle trainer | Use the character light, material shadow and gloss curves and the projected highlight texture when present. |
| Field character | Use the field colour sampler and the field lighting response. This keeps a projection placeholder out of the base colour. |
| Prop | Use a Route 101 daylight reference with diffuse, ambient and available vertex colours. Select this manually for ordinary textured props imported from GLB. |
| Restore materials | Remove the lighting nodes and their drivers. Keep the reference data for reuse. |

The panel shows the active material's lighting source. Adjust its **X**, **Y** and **Z** values to change the direction. Reapplying a preset resets the direction.

New imports and **Apply to Selected ORAS Models** use portrait lighting for custom `1@PokePack` materials with estimated or borrowed lighting and Blender-authored UVs. Materials with their own tables retain the battle light. To inspect either battle position, use **Pokémon near** or **Pokémon far**. Reapply the preview to older scenes to rebuild the nodes. Keyframed Pokémon emission is added to the lit colour in linear space.

Select the whole rig when loading a lighting reference. In portrait view, separate eye and mouth patches can share the body's shadow curve when their material stages and reference model match. Face animation and the original tables remain independent. On authored skins with a `BindNormal` vector attribute, the preview keeps the linked projections and uses that bind frame for normal maps. Portrait mode also reads paired `Visibility` and `Belly` float masks for contact shadows on these skins. An optional three-component material property `oras_portrait_direction` sets the default camera-space key for that surface.

### Preview texture precision

The opening battle uses RGB565 for the Pokémon base colour. On `1@PokePack` materials the preview reduces packed byte textures in slot 0 to five red, six green and five blue bits before filtering. It preserves alpha. Normal and shadow textures keep their original precision. This conversion runs on preview copies only. Save and pack any newly painted images before reapplying the preview. Existing scenes need the lighting applied again to rebuild the nodes.

For a texture mirrored on one axis and repeated on the other, the sampler limits the folded coordinate to the edge texel centres. This prevents colours from leaking across the mirror seam during linear filtering. Existing custom UV projections stay connected.

### Lighting references

Native materials can carry their own shadow, highlight and linear reflection tables. The reader resolves each set and sampler by name and decodes the signed lighting input into a 256-entry table with an intercept and slope in each entry. The preview retains full precision until the texture combiner rounds each channel to eight bits. It also reads the material's rim parameters where present.

If the panel says **Estimated curve**, select the rig and click **Load Lighting Reference**. Select a matching local BCH, PC, BIN or MM model with tables. Alternatively, choose a readable, unencrypted Omega Ruby image or a numbered file inside the extracted RomFS tree. For ROM input, the **Pokémon model archive index** selects a specific model in `a/0/0/8`. Leave it at zero for automatic selection. The loader only reads the requested files locally.

Automatic selection recognizes the names Pikachu, Clefairy, Lapras, Eevee and Mewtwo. For other custom Pokémon it compares the material stages with Mudkip and Torchic. Trainer and field presets use actor references from the respective archives. A borrowed response is an artistic match. Inspect the donor model and material in the panel. To change it, enable **Replace existing tables** in the reference picker. If a material is untagged, apply its family first. The reference is stored in the working material. The original model and the source ROM stay unchanged.

### Scope of the preview

The preview covers common PokePack, BattleChar, FieldChar and DefaultShader materials. Unknown effect programs retain the earlier combiner preview. Regular model export continues to use the source images and saved material settings. Borrowed preview data stays in Blender. Use **Keep Original Shaders** for position-only edits that must preserve the original rendering data.

The lighting response of a complete frame also depends on the camera, pose, scene light changes, shader-specific vertex processing, projected shadows, texture sampling, anti-aliasing and post-processing. The presets represent individual scenes. Posed normal maps track the change in the surface normal and approximate twist around that normal. Blender evaluates the rim across the surface, while the handheld interpolates vertex results. Test the final appearance on the target renderer.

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
| BCH • Model, Textures & Actions | Self-contained v33 H3D model, base-color textures and optional named skeletal and material tracks. Good for checking an export. |
| BCH • Model Only, Textures Only, Animations or Material Animations | Separate H3D resources. Use the same selection and names for separate model and texture exports. |
| GF1 • New Motion Pack | Raw indexed skeleton and motions for tools or a custom pack. |
| MM • Field Model & Motions | BCH and GF1 plus an optional material BCH. |
| PC • Model or PT • Textures | Minimal one-section wrapper around a BCH resource. |

New containers lack original game-specific metadata, shader binaries and companion tracks. **Replace Motion** is the preferred path for an existing slot. A combined BCH or a new GF1 pack by itself is insufficient to replace a full battle archive.

### Preparing a scene

- Use one armature, triangulatable geometry and up to four weights per vertex. The writer normalizes the strongest four, splits draws into palettes of at most 20 bones and uses 16-bit indices. Unweighted skinned vertices fall back to the first bone. Positions use (X, Z, −Y). Avoid shear and zero scale.
- Skinned meshes use bind geometry. Apply any needed topology modifiers to a copy first. Static mesh modifiers are optional. Vertex colors, split normals and up to two UV sets are written. Check the active render UV map.
- Connect an Image Texture directly to Principled BSDF Base Color or choose a constant color. Bake complex nodes first. Each side must be a power of two from 8 through 1024. Optional resizing affects only the exported copy. Choose RGBA8, RGB8, RGBA5551, RGB565, RGBA4, ETC1 or ETC1A4. ETC1A4 supports lossy RGB with 4-bit alpha. One mip level is written.
- **Imported Settings** uses each imported material's saved shader reference and original UV metadata. New materials default to `0@PokePack`. Pick another shader to override the imported settings and use standard base-color export. Check materials, cutouts and lighting in the intended renderer.
- **Active Action** and **All Matching Actions** bake individual Actions, isolating the NLA stack. The latter matches pose-bone paths or keyed ORAS properties. **Scene Timeline** evaluates the scene range including NLA and constraints. Sampling uses 30 frames per second with the endpoint included. A 30-frame interval has 31 samples. Keep cyclic endpoints consistent. Newly authored BCH clips can follow the Action's Cyclic setting. GF1 playback is controlled externally.
- Shape keys, visibility keys, particles, event editing, archive compression and ROM repacking are outside this exporter. Original companion sections are retained during GF1 replacement.

## Development and tests

On Windows double-click **Check-ORAS.cmd** in the extracted folder to run all six test suites with generated scenes. The log includes deliberately invalid inputs. Check each suite’s final status.

From the repository root, with the fork on the executable path, run

```sh
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_export.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_import.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_material.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_lighting.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_smd.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/oras/test_font.py
python3 tools/oras/package.py --out dist
```

For a Windows package, pass `--windows /path/to/blender-4.5.17-windows-x64.zip` to the packaging command. It checks the SHA-256 of the [upstream ZIP](https://download.blender.org/release/Blender4.5/), integrates the scripts, then checks CRCs, script contents and executable identity.

For independent validation, open a new BCH with [SPICA](https://github.com/gdkchan/SPICA) and inspect its model, texture, skeletal and material dictionaries. Use SPICA's GF1MotionPack reader on the raw GF1 section and [gf1motion](https://github.com/Drizz1le/gf1motion) on compatible PB/PK files. Compare decoded local matrices at each frame with the evaluated rig. Check that all unrelated motion slots and companion sections still match. [n3ds_importer](https://github.com/sxrmss/n3ds_importer) informed the texture and model work. Reader support varies by BCH version.

All tests in the repository generate their own data. The Ultra Sun reader uses the [SPICA GFL2 format implementation](https://github.com/gdkchan/SPICA/tree/master/SPICA/Formats/GFL2) as a reference. No commercial assets or game binaries are included. This independent project is unaffiliated with Blender Foundation, Nintendo, Game Freak and The Pokémon Company.
