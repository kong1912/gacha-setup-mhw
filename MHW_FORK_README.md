# MHW: Iceborne Mode Guide

This fork of [PaoloESAN/gacha-setup](https://github.com/PaoloESAN/gacha-setup) (based on its commit `f2efa80`, v3.9.5, with the upstream v3.9.6 / main updates merged: New Silver Palace shader with Embers/Silk, face-rig fixes and v3.9.6 bug fixes) adds a switch called **MHW: Iceborne Mode**. It prepares a game character in Blender so it can be turned into a Monster Hunter World: Iceborne armor mod (`.mod3`). With the switch off, the add-on works exactly like the original.

**Status:** looked at in Blender 5.3.1 with 12 characters from 10 games. Three characters have been tested in game: Sparxie (Honkai: Star Rail), Chisa (Wuthering Waves, made with the buttons below), and Anna (Wuthering Waves, also made with the buttons). Anna's look and the rest of her movement passed; her long back-hair physics still needs tuning. The other games have not been seen in game.

Marks used below: `[measured]` = checked in files or Blender renders, `[untested]` = not checked in game.

- [What it does](#what-it-does)
- [Supported games](#supported-games)
- [Installation](#installation)
- [How to use it](#how-to-use-it)
- [What it does not do yet](#what-it-does-not-do-yet)
- [What was changed](#what-was-changed)
- [Test](#test)
- [Credits and license](#credits-and-license)

---

## What It Does

| Step | What happens |
|---|---|
| Import | Reads a `.zip`, `.7z`, folder, `.fbx` or `.uemodel`, works out the game from the material files, joins packs that come in several files, and clears the idle pose some packs are saved in. |
| Clean up | Deletes weapons, pets, shadow and effect layers, the game's own outline meshes, and bones nothing uses. MHW would draw those layers as solid grey or black shapes. |
| Split | Cuts characters that come as one single mesh into face, hair and body. |
| Line the cloth | Adds an inside to open coats and skirts, because MHW does not draw the back of a surface. |
| Outlines | Builds dark outlines with their own thickness for cloth, hair, skin, face and fingers. No outline on veils, lace, eyes, brows or lashes. The face outline follows the face shapes and has no parts inside the mouth. |
| Materials | Gives every material a matte shader with its colour picture. The picture's alpha is connected only on see-through or cut-out cloth. |
| Textures | Writes color, normal and roughness maps as PNG, plus a list of the exact `TexConv` settings to turn them into `.tex`. Silver Palace: optional **Bake Silver Palace Embers** (static `SP Embers` formula into BML + `_EMI.png`) and **Bake Toon Look** (Kajiya hair highlights painted into hair BML, warm ink outline from `PowerOutlineColor`). |
| Physics tags | Records source Hair/Clothes/Dress bone kinds as temporary `MHW_PHYS_KIND_*` tags so **Set Cloth and Hair Physics** uses them before guessing by position; tags are removed after physics is set. |
| Check | Writes a report: `FAIL` = something is wrong, `WARN` = look at it, `TODO` = normal, a later step does it. |

---

## Supported Games

| Game | Tested with (Blender only) | Handled specially |
|---|---|---|
| Genshin Impact | Anastasya | idle pose cleared, veils, effect meshes and eye stars removed |
| Honkai: Star Rail | Sparxie | cane, eye shadow and face mask removed |
| Honkai Impact 3rd | Elysia | bow, wings and effect meshes removed, idle pose cleared, 1.6x scale kept |
| Punishing: Gray Raven | Kurumi Tokisaki | packed normal maps, face shade removed |
| Zenless Zone Zero | Hoshimi Miyabi | baked eyelid shadow strips, matcap tights |
| Wuthering Waves | Chisa | `.uemodel`, one mesh cut into face / hair / body, normals flipped |
| Neverness to Everness | Elyms | `.uemodel`, one mesh cut into face / hair / body, normals flipped |
| Arknights: Endfield | Kay | effect parts removed, see-through jacket and tail |
| Honkai: Nexus Anima | Parayaya | idle pose cleared, face and eye masks removed |
| Silver Palace | Ashley, ALF, Cordelia, Red Rose | multiple `.uemodel` files joined, eye shine layers removed, bangs fade ignored, normals flipped |


The same game can name its parts differently for another character, so look at the result before you go on. Miliastra Wonderland, which the original add-on also supports, has not been tried with MHW: Iceborne Mode `[untested]`.

**Known limits**
- Extra props that belong to an outfit stay in (for example Kurumi's 1.8 m clock). Delete them by hand.
- Glass parts are removed (ALF).
- Kurumi's hair has black patches at the back of the head. They are in the pack's own picture.
- Some games color the inside of cloth from a second UV map that the packs leave out. The inside then gets the front's color.
- Most models have more than 255 bones, which is MHW's limit for one armor piece, so they must be split over several pieces later.

---

## Installation

This fork has no Releases page of its own, so make the add-on zip from the source:

```
git clone https://github.com/kong1912/gacha-setup-mhw
cd gacha-setup-mhw
git archive --format=zip -o gacha_setup_mhw.zip HEAD setup_wizard
```

Without git: press **Code > Download ZIP** on GitHub, unpack it, and zip only the `setup_wizard` folder. The zip must have `setup_wizard` at its top level.

Then, in Blender:

1. Open **Edit > Preferences > Add-ons > Install from Disk...** and pick `gacha_setup_mhw.zip`.
2. Turn on **Gacha Setup (MHW: Iceborne Fork)**. It uses the same folder name as the original Gacha Setup, so installing it replaces the original. All of the original's features are still in it.
3. In the 3D Viewport press **N**, open the **Gacha Setup** tab, and find the **MHW: Iceborne Pipeline** panel.

Tested in Blender **5.3.1** and **4.5.9** `[measured]`. For a full port use **4.5 LTS**: in 5.3 two buttons of the other add-ons fail (Create Full Body Collisions, angle limits).

---

## How to Use It

The most reliable way is to give the add-on the downloaded pack directly, because it reads the material files next to the model. Open the **Scripting** tab and paste this in the Python console, with your own paths:

```python
import bpy
bpy.ops.mhw_gacha.run_zzz_mhw_prep(
    filepath=r"C:\path\to\Character.zip",
    output_textures_dir=r"C:\path\to\mhw_textures",
    clear_scene_first=True,   # empties the open scene first
    report_output_path=r"C:\path\to\mhw_prep_report.json",
)
```

`run_zzz_mhw_prep` works for every game. It kept its old name so that existing scripts still run. The same lines work without a window through `blender -b --python your_script.py`.

In an empty scene **Run MHW Prep (any game)** asks for the model file (`.uemodel`, `.fbx`, `.zip` or `.7z`). You can also import a model first and then press it. Without the material files the add-on has to guess from names, so check the result more carefully. If **MHW Textures Output Dir** is empty, the textures go to `<source folder>/mhw_textures`.

**Single steps** (also buttons in the panel):

| Operator | Use |
|---|---|
| `mhw_gacha.delete_eyeshadow_strips` | Removes the eyelid shadow strips of Zenless Zone Zero faces |
| `mhw_gacha.self_line_cloth` | Builds the inside of open cloth |
| `mhw_gacha.generate_outlines` | Builds the outlines |
| `mhw_gacha.sync_face_outline_weights` | Copies the weights of the model to every outline and lining |
| `mhw_gacha.convert_textures` | Converts the textures |
| `mhw_gacha.audit_readiness` | Runs the check report |
| `mhw_gacha.make_face_shapes` | Wuthering Waves only: turns the character's own face shapes into the 17 shapes the MHW face plugin looks for, on the face and its outline |
| `mhw_gacha.set_up_eyes` | **Make Eyes Look Around**: splits the irises from the whites and lets them follow 20% of the game's eye bones. Use it after the face is on the helm skeleton with facial bones |
| `mhw_gacha.set_physics` | **Set Cloth and Hair Physics**: gives every CTC chain the settings of what it is (bangs, side hair, back hair, hair ribbon, chest, skirt, coat, sleeve, collar, tie, strap). Uses source physics tags when present, then removes them. With chains selected it changes only those; **Set Selected Chains As** picks the kind by hand |
| `mhw_gacha.clamp_collisions` | **Fix Rest Collisions**: shrinks (or removes) every CCL shape that intersects a cloth or hair chain joint at rest, keeping at least 0.5 cm clearance (minimum radius 1 cm). Run after creating collisions/chains; reports how many shapes changed |
| `mhw_gacha.tag_physics_from_source` | **Tag Physics From Source Collections**: marks source hair/cloth bones by kind before One-Click Convert (run automatically by Run MHW Prep) |
| `mhw_gacha.add_head_ball` | **Add Head Ball**: adds (or updates) the collision ball on `MhBone_004` that keeps the bangs out of the face, sized to the bangs |
| `mhw_gacha.check_my_mod` | **Check My Mod**: run it before exporting. Lists the mistakes that broke earlier ports (points without a bone, shiny materials, outlines drawn from both sides, parts without a game material, face shapes left on, a bent skeleton pose, leftover chain marks on hunter bones, bangs without a head ball, untouched physics, missing collision files) and how to fix each one. Changes nothing. If Modding Toolkit or MHW Model Editor is turned off it now says so instead of crashing |
| `mhw_gacha.add_bone_templates` | Adds the bone templates for Wuthering Waves, Genshin Impact, Honkai: Star Rail (also fits Nexus Anima) and Silver Palace to Modding Toolkit and picks the one whose names the active skeleton uses. When clothes hang below the feet it puts the soles on the floor and tells you which option to untick in One-Click Convert |

**After any weight change** (hunter skeleton, face bones, cloth chains) run **Sync Outline + Lining Weights**. Otherwise the outlines and linings slide through the cloth. If you will rig the face later, you can also turn on **Defer Face Outline** and build that outline at the end.

---

## What It Does Not Do Yet

It prepares the model; it does **not** make a mod you can install. These steps come after it:

1. Put the model on the hunter skeleton (T-pose, `MhBone_NNN` bones) and split it into armor pieces, one material per mesh.
2. Set up the face, for example through HelmFace.
3. Create the CTC chains and body collisions with Modding Toolkit, then press **Set Cloth and Hair Physics**, **Fix Rest Collisions** and **Add Head Ball**. Before One-Click Create Chain, select all bones in Pose Mode and press **Clear Mark**, or neck, arms and fingers get physics too.
4. Straighten the skeletons: in Pose Mode `A`, `Alt+G`, `Alt+R`, `Alt+S`. A bent bone is exported as a broken limb.
5. Export `.mod3`, `.mrl3` and `.tex`, for example with MHW Model Editor and Modding Toolkit.
6. Check the finished zip with `mod_verify.py` from [mhw-model-modding-skills](https://github.com/kong1912/mhw-model-modding-skills), then test it in game.

Do not use the add-on's own rigging (Rigify / ExpyKit) on a character meant for MHW. MHW: Iceborne Mode turns it off for you.

---

## What Was Changed

### Small guards in six existing files
The original behavior is unchanged unless `scene.mhw_mode_props.enable_mhw_mode` is `True`:
1. **`setup_wizard/__init__.py`** — Registers/unregisters `setup_wizard.mhw_integration` cleanly and identifies the fork in `bl_info`.
2. **`setup_wizard/ui/zzz_ui_setup_wizard_menu.py`** — Adds the **MHW: Iceborne Mode** checkbox directly in `Setup Settings` (auto-enforcing `disable_rigging = True` when enabled).
3. **`setup_wizard/genshin_import_character_model.py`** — Skips `reorient_armature_bones` and skips injecting a blank `UV1` layer when MHW Mode is ON.
4. **`setup_wizard/character_rig_setup/character_rigger_operator.py`** — Force-skips Rigify / ExpyKit / FaceRig conversion when MHW Mode is ON so the native game deform skeleton stays intact.
5. **`setup_wizard/character_custom_setups/profiles/zzz_miyabi.py`** — Skips `_lower_miyabi_right_hand` (A-pose lowering) and Rigify prop parking when MHW Mode is ON.
6. **`setup_wizard/misc_final_steps.py`** — Skips Lighting Panel, Kythera lighting, Bloom, and Finish Setup Rigify hooks inside `ZZZ_OT_FinishSetup` when MHW Mode is ON.

### New package `setup_wizard/mhw_integration/`
Pure Blender (`bpy` + `bmesh` + `numpy`) — **zero external `pip` / `PIL` dependencies**:
- **`mhw_props.py`** — `MHWModeProperties` (`scene.mhw_mode_props`) controlling cleanup, lining, per-surface outline thicknesses (`outline_thickness_cloth_mm=1.85`, `outline_thickness_hair_mm=1.85`, `outline_thickness_skin_mm=1.50`, `outline_thickness_face_mm=1.30`, `outline_thickness_fingers_mm=1.00`), `defer_face_outline`, tights lifting, optional MMD atlas override, and texture output dir.
- **`mhw_materials.py`** — One reader for the material files of all games. Recognises the game and says per material: colour picture, normal map and its green direction, solid / cut-out / see-through / light-or-shadow layer, visible from both sides, face / eye / hair / weapon.
- **`mhw_parts.py`** — Cleanup by material: deletes light, shadow and effect layers, placeholder parts and weapons; cuts one-mesh characters into face, hair and body; marks every face you can look through (`mhw_see_through`, measured in the picture's alpha).
- **`mhw_intake.py`** — Import of `.zip` / `.7z` / folder / `.fbx` / `.uemodel` (Unreal packs with several files are joined on one skeleton), clears the idle animation some packs are saved in, game-specific bind repairs from the base add-on (ZZZ, Punishing: Gray Raven, Endfield). Hard-deletes stencil/junk/Weapon/PET and ZZZ baked `"Outline"` / `*_Outline` / `*_OL` meshes (strictly protecting our generated `MHW_Outline_*` shells) + prunes unweighted bones (including `bn_outline*`), hard-deletes ZZZ floating upper-eyelid shadow strips via `classify_zzz_eyeshadow_faces` (in Edit Mode so all shape keys & custom normals survive), strips extra UVs down to `UV0`, and bakes root FBX transforms into armature bones, mesh vertices, custom split normals, and all shape keys.
- **`mhw_names.py`** — One set of name rules for all steps. Names are split into words, so "ear" no longer matches "gear". Real MHW finger bones are `MhBone_031-039, 041-046, 048-056, 058-063` `[measured on f_body052]` (`064-069` are hip bones).
- **`mhw_cloth_liner.py`** — Measures which cloth faces can be seen from behind (looking through veils and lace holes), whether the game draws them double-sided or not (an unlined one-sided skirt would show its ink outline from inside) and builds an inside for those, plus the rest of the same cloth chain when at least 10% of it shows. Faces with a solid layer already close behind (6 mm) are skipped. Hair is lined only when the game draws it double-sided. Inset `0.5 mm` along seam-welded normals, joined to the cloth at open edges, `100%` skin weights. Colour comes from the cloth's own texture through a 64 px palette (`MHW_Cloth_InnerLining_BML.png`); see-through cloth and hair keep their own picture.
- **`mhw_outlines.py`** — Exact metric smooth position-welded normal extrusion (`0.05 mm` quantization grid, `-0.25` dot guard, averaged boundary thicknesses — no Geometry Nodes `/20` scaling; method: [outlines-cel-shading.md](https://github.com/kong1912/mhw-model-modding-skills/blob/main/skills/mhw-textures-paint/reference/outlines-cel-shading.md)): Cloth & Hair `1.85 mm`, Skin `1.50 mm`, Face/Jawline `1.30 mm`, Fingers (`Finger`/`thumb_`/`index_`/`middle_`/`ring_`/`pinky_` weight `> 0.25`) `1.00 mm`. No ink on see-through faces, eyes, brows or lashes. Applies `create_face_outline_mask` + blink-morph (`> 0.15 mm`) + eye-socket/nose/mouth exclusions, flips winding (`use_backface_culling = True`), sets `Mod3_Mesh_ShadowFlag = 17` + `visible_shadow = False`, stores `mhw_parent_vert_idx` for exact weight syncing (used only while the source mesh is unchanged, otherwise nearest surface), and preserves `100%` skin weights (`<= 8` weights/vert).
- **`mhw_face_shapes.py`** — `mhw_gacha.make_face_shapes`: mixes the 17 plugin shapes from the Wuthering Waves ones. Boosts are measured per character, so a mouth that already opens wide is not stretched further.
- **`mhw_eyes.py`** — `mhw_gacha.set_up_eyes`: finds the round irises by shape, moves the whites back as far as the turning irises need (never the irises forward: they would be drawn over the eyelids), and weights them to `MhBone_315` / `MhBone_328`.
- **`mhw_physics.py`** — the two physics operators above. Works on the chains Modding Toolkit and MHW Model Editor made; the numbers per kind are in `KINDS` and come from one Wuthering Waves character tested in game.
- **`mhw_bone_templates.py`** — `mhw_gacha.add_bone_templates`: copies the Genshin Impact, Honkai: Star Rail and Wuthering Waves bone templates into Modding Toolkit's preset folder, picks the one that matches the active skeleton, and lifts clothes that hang below the feet.
- **`mhw_check.py`** — `mhw_gacha.check_my_mod`. `check_scene(scene)` returns `(level, what, how)` lines. It reads only the scene, not exported files, and cannot judge how far a blink closes. It checks the skeleton (weights on hunter bones, bone and vertex limits, head height, bent pose, leftover chain marks), materials and MRL3 entries, face shapes and eye weights, physics chains, collisions and the head ball.
- **`mhw_textures.py`** — Converts only materials that are still used:
  - Colour picture → `*_BML.png`. Opaque materials get alpha `255`; alpha-clipped ones (lace) are cut at the game's own cutoff (`*_Cut_BML`); blended ones keep their alpha (`*_Soft_BML`, `*_Eye_BML`). Black tights are brightened only on the leg pieces themselves (material with a socks matcap, weighted to the legs, near-black), with one straight curve. Optional MMD atlas override as before.
  - Normal map → `*_NM.png`, green-up like vanilla MHW `[measured: 41 of 42 vanilla maps]`. Unity games are green-up already and stay as they are; the Unreal games (Wuthering Waves, Neverness to Everness, Silver Palace) are green-down and get flipped `[measured]`. Punishing: Gray Raven keeps X in the alpha channel; that is recognised and unpacked. Blue is zeroed (`BC5_UNORM` stores only R and G).
  - RMT is flat and matte (`R = 255`, hair `230`, `G = 0`, `B = 0`). `B` is translucency in MHW, not AO. ZZZ `_M` / `_A` are cel masks and are not used unless `derive_rmt_from_mask=True`.
  - `MHW_Outline_BML/RMT` and `MHW_Cloth_InnerLining_BML/RMT` for the parts this add-on builds.
  - Writes `texconv_manifest.json` with exact `TexConv` flags, plus `bake_kythera_diffuse_albedo`.
- **`mhw_audit.py`** — Checks before export. `FAIL` = something is wrong, `WARN` = look at it, `TODO` = normal at this stage, a later build step does it (hunter bone names, one material per mesh, face shapes to bones). Also reports vertices without any bone, vertices tied to the root bone, and outlines or linings that no longer match their mesh.
- **`mhw_pipeline.py` & `mhw_ui.py`** — Registers the **MHW: Iceborne Pipeline** sidebar panel (`MHW_PT_IcebornePipeline`) and the 13 operators across the MHW package:
  - `bpy.ops.mhw_gacha.run_zzz_mhw_prep` *(Run MHW Prep; textures default to `<source>/mhw_textures`)*
  - `bpy.ops.mhw_gacha.delete_eyeshadow_strips`
  - `bpy.ops.mhw_gacha.self_line_cloth`
  - `bpy.ops.mhw_gacha.generate_outlines`
  - `bpy.ops.mhw_gacha.sync_face_outline_weights` *(copies weights to **every** outline and lining; run it after any weight change: face bones, retarget, cloth chains)*
  - `bpy.ops.mhw_gacha.convert_textures`
  - `bpy.ops.mhw_gacha.audit_readiness`
  - `bpy.ops.mhw_gacha.make_face_shapes` *(Wuthering Waves only)*
  - `bpy.ops.mhw_gacha.set_up_eyes` *(Make Eyes Look Around)*
  - `bpy.ops.mhw_gacha.set_physics` *(Set Cloth and Hair Physics / Set Selected Chains As)*
  - `bpy.ops.mhw_gacha.add_head_ball` *(Add Head Ball)*
  - `bpy.ops.mhw_gacha.check_my_mod` *(Check My Mod)*
  - `bpy.ops.mhw_gacha.add_bone_templates` *(Add Bone Templates to Modding Toolkit)*

---

## Test

```
blender -b --factory-startup --python-exit-code 1 --python tests/mhw_mode_blender.py
```

It uses a small made-up character, needs no game files, and prints `PASS mhw_mode`.

---

## Credits and License

- Original add-on: [PaoloESAN/gacha-setup](https://github.com/PaoloESAN/gacha-setup), itself based on [michael-gh1/Addons-And-Tools-For-Blender-miHoYo-Shaders](https://github.com/michael-gh1/Addons-And-Tools-For-Blender-miHoYo-Shaders). Everyone who worked on them is listed in the [README](README.md#license-and-attribution).
- MHW: Iceborne Mode: [kong1912](https://github.com/kong1912).
- License: GNU General Public License v3, the same as the original. See [LICENSE](LICENSE).

This repository contains no game models or textures. Use only files you are allowed to use, and respect the wishes of the people who made them.
