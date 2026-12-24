# Gacha Setup — MHW: Iceborne Fork (`mhw-workflow`)

A surgical local fork of [`PaoloESAN/gacha-setup`](https://github.com/PaoloESAN/gacha-setup) (branched from `f2efa80`, v3.9.5) adding a toggleable **MHW: Iceborne Mode** for Zenless Zone Zero (and future multi-game) `.mod3` character modding while keeping 100% of upstream Blender Eevee / Rigify functionality intact when **MHW: Iceborne Mode** is OFF.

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
- **`mhw_intake.py`** — Archive/FBX intake (`extract_character_archive` + `import_scene.fbx` + `restore_zzz_bind_pose`), hard-deletes stencil/junk/Weapon/PET and ZZZ baked `"Outline"` / `*_Outline` / `*_OL` meshes (strictly protecting our generated `MHW_Outline_*` shells) + prunes unweighted bones (including `bn_outline*`), hard-deletes ZZZ floating upper-eyelid shadow strips via `classify_zzz_eyeshadow_faces` (in Edit Mode so all shape keys & custom normals survive), strips extra UVs down to `UV0`, and bakes root FBX transforms into armature bones, mesh vertices, custom split normals, and all shape keys.
- **`mhw_cloth_liner.py`** — Parses Unity `_Cull == 0.0` double-sided flags via `load_zzz_material_jsons`, duplicates open single-sheet coat/cape polygons, reverses winding, insets `+0.5 mm` inward, assigns a plain matte dark-teal lining (`MHW_Cloth_InnerLining`, avoiding mirrored outer emblems), and preserves `100%` skin weights.
- **`mhw_outlines.py`** — Exact metric smooth position-welded normal extrusion (`0.05 mm` quantization grid, `-0.25` dot guard, averaged boundary thicknesses — zero GN `/20` scaling) per `skills/skills/mhw-textures-paint/reference/outlines-cel-shading.md` (§1–§5): Cloth & Hair `1.85 mm`, Skin `1.50 mm`, Face/Jawline `1.30 mm`, Fingers (`Finger`/`thumb_`/`index_`/`middle_`/`ring_`/`pinky_` weight `> 0.25`) `1.00 mm`. Applies `create_face_outline_mask` + blink-morph (`> 0.15 mm`) + eye-socket/nose/mouth exclusions, flips winding (`use_backface_culling = True`), sets `Mod3_Mesh_ShadowFlag = 17` + `visible_shadow = False`, stores `mhw_parent_vert_idx` for exact `O(V)` post-CH-04 weight syncing (`sync_outline_weights_from_source`, with `BVHTree`/`KDTree` fallback), and preserves `100%` skin weights (`<= 8` weights/vert).
- **`mhw_textures.py`** — Parses HJT per-material JSONs and Dispenser combined `*.materials.json`, converts:
  - `_D` → `*_BML.png` (flattens opaque-shader bang soft-alpha masks to `255`; lifts near-pitch-black `Eff_Matcap_Socks` tights albedo, or applies an optional zero-bake Official MMD atlas override like `tex/髮.png`).
  - `_N` → `*_NM.png` (Green flip `255 - G` OpenGL→DirectX **`[untested]`** in-game against a vanilla MHW `_NM`; zeroes ZZZ AO-packed Blue channel in source PNG, though `BC5_UNORM` stores only R and G).
  - `_M`/`_A` → `*_RMT.png` (linear RMT with matte `R = 230` / `0.90` roughness enforced on hair materials).
  - Emits `texconv_manifest.json` with exact `TexConv` flags (`-f BC7_UNORM_SRGB -srgb` for BML, `-f BC5_UNORM` for NM, `-f BC7_UNORM` for RMT), plus `bake_kythera_diffuse_albedo` (tapping `Light Accumulation.inputs['Diffuse Light']` → `ShaderNodeEmission` for non-black Cycles EMIT baking).
- **`mhw_audit.py`** — Pre-flight `.mod3` readiness auditor checking bone count (`<= 255`), non-`MhBone_` names, `.001` duplicates, `_HN` WuWa traps, weights/vertex (`<= 8`), UV count (`== 1`), loose verts, custom normals `> 90°`, leftover junk meshes (including ZZZ baked `"Outline"` / `*_Outline` / `*_OL` while protecting `MHW_Outline_*`), asymmetric L/R arm pose angles, `0`-weight primary limb bones, breast-parented cloth chains, spine-parented skirt chains, and physics fork roots.
- **`mhw_pipeline.py` & `mhw_ui.py`** — Registers the **MHW: Iceborne Pipeline** sidebar panel (`MHW_PT_IcebornePipeline`) and 7 operators:
  - `bpy.ops.mhw_gacha.run_zzz_mhw_prep`
  - `bpy.ops.mhw_gacha.delete_eyeshadow_strips`
  - `bpy.ops.mhw_gacha.self_line_cloth`
  - `bpy.ops.mhw_gacha.generate_outlines`
  - `bpy.ops.mhw_gacha.sync_face_outline_weights` *(run after CH-04 / `build_face.py` anime-face weighting, or enable `defer_face_outline` during prep)*
  - `bpy.ops.mhw_gacha.convert_textures`
  - `bpy.ops.mhw_gacha.audit_readiness`

---

## 2. Installation & Tested Blender Version

- **Tested Environment:** Verified `[measured]` in headless **Blender `5.3.1`** (`blender -b --factory-startup`) with `MHW_Model_Editor-main` and `skills/scripts/mod_verify.py`. Other Blender versions (e.g. `4.5.9` / `5.2`) and in-game MHW visuals/physics remain **`[untested]`**.

1. Package or locate `dist/gacha_setup_mhw.zip` (top-level folder inside zip is `setup_wizard/`).
2. In Blender: **Edit → Preferences → Add-ons → Install from Disk...** → select `gacha_setup_mhw.zip`.
3. Enable **Anime: Gacha Setup (MHW: Iceborne Fork)**.
4. Open the 3D Viewport sidebar (`N`) → **Gacha Setup** tab → expand **MHW: Iceborne Pipeline** (or toggle **MHW: Iceborne Mode** inside ZZZ **Setup Settings**).
5. **CH-04 / HelmFace Ordering Rule:** If rigging CH-04 anime-face bones (`build_face.py`) after prep, either enable **Defer Face Outline** before prep or run **Sync Face Outline Weights** (`bpy.ops.mhw_gacha.sync_face_outline_weights`) right after face weighting so the face outline follows all newly weighted brow/lid/mouth-corner bones in exact lockstep.

---

## 3. Headless (`blender -b`) Usage Example

```python
import bpy

# Enable the forked add-on (or ensure setup_wizard is on sys.path and registered)
bpy.ops.mhw_gacha.run_zzz_mhw_prep(
    "EXEC_DEFAULT",
    filepath=r"C:\Users\ACER\Downloads\Miyabi - Default.zip",
    output_textures_dir=r"C:\path\to\mhw_textures",
    mmd_atlas_override_path="",  # Optional: path to Official MMD tex/髮.png
    clear_scene_first=True,
    bake_root_transforms=True,
    report_output_path=r"C:\path\to\mhw_prep_summary.json",
)
```

For headless `.mod3` export via `MHW_Model_Editor-main`, always disable `showConsole` before calling `bpy.ops.mhw_mod3.export_mhw_mod3`, map bones to `MhBone_NNN` (via `Modding-Toolkit-main` or scripted retarget), split multi-material meshes to 1 material per submesh, and validate the finished zip with `skills/scripts/mod_verify.py`.
