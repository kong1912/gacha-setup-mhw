# Gacha Setup — MHW: Iceborne Fork (`mhw-workflow`)

A surgical local fork of [`PaoloESAN/gacha-setup`](https://github.com/PaoloESAN/gacha-setup) (branched from `f2efa80`, v3.9.5) adding a toggleable **MHW: Iceborne Mode** for `.mod3` character modding from **every game the base add-on supports** (see section 1b) while keeping 100% of upstream Blender Eevee / Rigify functionality intact when **MHW: Iceborne Mode** is OFF.

---

## 1. What Was Changed

### Minimal Surgical Upstream Guards (6 Existing Files)
All upstream behavior is completely unchanged unless `scene.mhw_mode_props.enable_mhw_mode` is `True`:
1. **`setup_wizard/__init__.py`** — Registers/unregisters `setup_wizard.mhw_integration` cleanly and identifies the fork in `bl_info`.
2. **`setup_wizard/ui/zzz_ui_setup_wizard_menu.py`** — Adds the **MHW: Iceborne Mode** checkbox directly in `Setup Settings` (auto-enforcing `disable_rigging = True` when enabled).
3. **`setup_wizard/genshin_import_character_model.py`** — Skips `reorient_armature_bones` and skips injecting a blank `UV1` layer when MHW Mode is ON.
4. **`setup_wizard/character_rig_setup/character_rigger_operator.py`** — Force-skips Rigify / ExpyKit / FaceRig conversion when MHW Mode is ON so the native game deform skeleton stays intact.
5. **`setup_wizard/character_custom_setups/profiles/zzz_miyabi.py`** — Skips `_lower_miyabi_right_hand` (A-pose lowering) and Rigify prop parking when MHW Mode is ON.
6. **`setup_wizard/misc_final_steps.py`** — Skips Lighting Panel, Kythera lighting, Bloom, and Finish Setup Rigify hooks inside `ZZZ_OT_FinishSetup` when MHW Mode is ON.

### New Self-Contained Package (`setup_wizard/mhw_integration/`)
Pure Blender (`bpy` + `bmesh` + `numpy`) — **zero external `pip` / `PIL` dependencies**:
- **`mhw_props.py`** — `MHWModeProperties` (`scene.mhw_mode_props`) controlling cleanup, lining, per-surface outline thicknesses (`outline_thickness_cloth_mm=1.85`, `outline_thickness_hair_mm=1.85`, `outline_thickness_skin_mm=1.50`, `outline_thickness_face_mm=1.30`, `outline_thickness_fingers_mm=1.00`), `defer_face_outline`, tights lifting, optional MMD atlas override, and texture output dir.
- **`mhw_materials.py`** — One reader for the material files of all games. Recognises the game and says per material: colour picture, normal map and its green direction, solid / cut-out / see-through / light-or-shadow layer, visible from both sides, face / eye / hair / weapon.
- **`mhw_parts.py`** — Cleanup by material: deletes light, shadow and effect layers, placeholder parts and weapons; cuts one-mesh characters into face, hair and body; marks every face you can look through (`mhw_see_through`, measured in the picture's alpha).
- **`mhw_intake.py`** — Import of `.zip` / `.7z` / folder / `.fbx` / `.uemodel` (Unreal packs with several files are joined on one skeleton), clears the idle animation some packs are saved in, game-specific bind repairs from the base add-on (ZZZ, Punishing: Gray Raven, Endfield). Hard-deletes stencil/junk/Weapon/PET and ZZZ baked `"Outline"` / `*_Outline` / `*_OL` meshes (strictly protecting our generated `MHW_Outline_*` shells) + prunes unweighted bones (including `bn_outline*`), hard-deletes ZZZ floating upper-eyelid shadow strips via `classify_zzz_eyeshadow_faces` (in Edit Mode so all shape keys & custom normals survive), strips extra UVs down to `UV0`, and bakes root FBX transforms into armature bones, mesh vertices, custom split normals, and all shape keys.
- **`mhw_names.py`** — One set of name rules for all steps. Names are split into words, so "ear" no longer matches "gear". Real MHW finger bones are `MhBone_031-039, 041-046, 048-056, 058-063` `[measured on f_body052]` (`064-069` are hip bones).
- **`mhw_cloth_liner.py`** — Measures which cloth faces can be seen from behind (looking through veils and lace holes), whether the game draws them double-sided or not (an unlined one-sided skirt would show its ink outline from inside) and builds an inside for those, plus the rest of the same cloth chain when at least 10% of it shows. Faces with a solid layer already close behind (6 mm) are skipped. Hair is lined only when the game draws it double-sided. Inset `0.5 mm` along seam-welded normals, joined to the cloth at open edges, `100%` skin weights. Colour comes from the cloth's own texture through a 64 px palette (`MHW_Cloth_InnerLining_BML.png`); see-through cloth and hair keep their own picture.
- **`mhw_outlines.py`** — Exact metric smooth position-welded normal extrusion (`0.05 mm` quantization grid, `-0.25` dot guard, averaged boundary thicknesses — zero GN `/20` scaling) per `skills/skills/mhw-textures-paint/reference/outlines-cel-shading.md` (§1–§5): Cloth & Hair `1.85 mm`, Skin `1.50 mm`, Face/Jawline `1.30 mm`, Fingers (`Finger`/`thumb_`/`index_`/`middle_`/`ring_`/`pinky_` weight `> 0.25`) `1.00 mm`. No ink on see-through faces, eyes, brows or lashes. Applies `create_face_outline_mask` + blink-morph (`> 0.15 mm`) + eye-socket/nose/mouth exclusions, flips winding (`use_backface_culling = True`), sets `Mod3_Mesh_ShadowFlag = 17` + `visible_shadow = False`, stores `mhw_parent_vert_idx` for exact weight syncing (used only while the source mesh is unchanged, otherwise nearest surface), and preserves `100%` skin weights (`<= 8` weights/vert).
- **`mhw_textures.py`** — Converts only materials that are still used:
  - Colour picture → `*_BML.png`. Opaque materials get alpha `255`; alpha-clipped ones (lace) are cut at the game's own cutoff (`*_Cut_BML`); blended ones keep their alpha (`*_Soft_BML`, `*_Eye_BML`). Black tights are brightened only on the leg pieces themselves (material with a socks matcap, weighted to the legs, near-black), with one straight curve. Optional MMD atlas override as before.
  - Normal map → `*_NM.png`, green-up like vanilla MHW `[measured: 41 of 42 vanilla maps]`. Unity games are green-up already and stay as they are; the Unreal games (Wuthering Waves, Neverness to Everness, Silver Palace) are green-down and get flipped `[measured]`. Punishing: Gray Raven keeps X in the alpha channel; that is recognised and unpacked. Blue is zeroed (`BC5_UNORM` stores only R and G).
  - RMT is flat and matte (`R = 255`, hair `230`, `G = 0`, `B = 0`). `B` is translucency in MHW, not AO. ZZZ `_M` / `_A` are cel masks and are not used unless `derive_rmt_from_mask=True`.
  - `MHW_Outline_BML/RMT` and `MHW_Cloth_InnerLining_BML/RMT` for the parts this add-on builds.
  - Writes `texconv_manifest.json` with exact `TexConv` flags, plus `bake_kythera_diffuse_albedo`.
- **`mhw_audit.py`** — Checks before export. `FAIL` = something is wrong, `WARN` = look at it, `TODO` = normal at this stage, a later build step does it (hunter bone names, one material per mesh, face shapes to bones). Also reports vertices without any bone, vertices tied to the root bone, and outlines or linings that no longer match their mesh.
- **`mhw_pipeline.py` & `mhw_ui.py`** — Registers the **MHW: Iceborne Pipeline** sidebar panel (`MHW_PT_IcebornePipeline`) and 7 operators:
  - `bpy.ops.mhw_gacha.run_zzz_mhw_prep`
  - `bpy.ops.mhw_gacha.delete_eyeshadow_strips`
  - `bpy.ops.mhw_gacha.self_line_cloth`
  - `bpy.ops.mhw_gacha.generate_outlines`
  - `bpy.ops.mhw_gacha.sync_face_outline_weights` *(copies weights to **every** outline and lining; run it after any weight change: face bones, retarget, cloth chains)*
  - `bpy.ops.mhw_gacha.convert_textures`
  - `bpy.ops.mhw_gacha.audit_readiness`

---

## 1b. Supported Games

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
| Silver Palace | Ashley, ALF, Cordelia | 4 `.uemodel` files joined, eye shine layers removed, bangs fade ignored, normals flipped |

Known limits: extra props that belong to an outfit (Kurumi's 1.8 m clock) stay and must be deleted by hand; Kurumi's hair has black patches at the back of the head that are in the pack's own picture; glass (ALF) is removed; cloth inside that the game takes from a second UV map gets the front's colour because packs come without that map.

---

## 2. Installation & Tested Blender Version

- **Tested Environment:** Verified `[measured]` in headless **Blender `5.3.1`** (`blender -b --factory-startup`) with `MHW_Model_Editor-main` and `skills/scripts/mod_verify.py`. Other Blender versions (e.g. `4.5.9` / `5.2`) and in-game MHW visuals/physics remain **`[untested]`**.

1. Package or locate `dist/gacha_setup_mhw.zip` (top-level folder inside zip is `setup_wizard/`).
2. In Blender: **Edit → Preferences → Add-ons → Install from Disk...** → select `gacha_setup_mhw.zip`.
3. Enable **Anime: Gacha Setup (MHW: Iceborne Fork)**.
4. Open the 3D Viewport sidebar (`N`) → **Gacha Setup** tab → expand **MHW: Iceborne Pipeline** (or toggle **MHW: Iceborne Mode** inside ZZZ **Setup Settings**). The panel works for every game.
5. **CH-04 / HelmFace Ordering Rule:** If rigging CH-04 anime-face bones (`build_face.py`) after prep, either enable **Defer Face Outline** before prep or run **Sync Outline + Lining Weights** (`bpy.ops.mhw_gacha.sync_face_outline_weights`) right after face weighting so the face outline follows all newly weighted brow/lid/mouth-corner bones in exact lockstep.

---

## 3. Headless (`blender -b`) Usage Example

```python
import bpy

# Enable the forked add-on (or ensure setup_wizard is on sys.path and registered)
bpy.ops.mhw_gacha.run_zzz_mhw_prep(
    "EXEC_DEFAULT",
    filepath=r"C:\path\to\Miyabi - Default.zip",
    output_textures_dir=r"C:\path\to\mhw_textures",
    mmd_atlas_override_path="",  # Optional: path to Official MMD tex/髮.png
    clear_scene_first=True,
    bake_root_transforms=True,
    report_output_path=r"C:\path\to\mhw_prep_summary.json",
)
```

For headless `.mod3` export via `MHW_Model_Editor-main`, always disable `showConsole` before calling `bpy.ops.mhw_mod3.export_mhw_mod3`, map bones to `MhBone_NNN` (via `Modding-Toolkit-main` or scripted retarget), split multi-material meshes to 1 material per submesh, and validate the finished zip with `skills/scripts/mod_verify.py`.


---

## 4. What This Add-on Does Not Do Yet

It prepares the model in Blender; it does **not** produce a mod zip. Still separate steps: hunter skeleton (T-pose + `MhBone` weights), splitting into armor pieces and materials, HelmFace face, cloth physics, `.mod3` / `.mrl3` / `.tex` export, and `mod_verify.py`.

Nothing from this add-on has been seen in game yet `[untested]`. Looked at in Blender renders of the 12 characters above, one to three per game; other characters of the same game may name things differently.

## 5. Test

```
blender -b --factory-startup --python-exit-code 1 --python tests/mhw_mode_blender.py
```
Uses a small made-up character, needs no game files, prints `PASS mhw_mode`.
