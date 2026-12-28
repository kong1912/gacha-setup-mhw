"""MHW: Iceborne Mode scene properties for the gacha-setup MHW fork."""

import bpy
from bpy.props import BoolProperty, FloatProperty, PointerProperty, StringProperty
from bpy.types import PropertyGroup


def _on_enable_mhw_mode_update(self, context):
    """Auto-enforce disable_rigging when MHW mode is ON, and put it back when OFF."""
    scene = getattr(context, "scene", None) if context else None
    rigger_props = getattr(scene, "character_rigger_props", None) if scene else None
    if rigger_props is None or not hasattr(rigger_props, "disable_rigging"):
        return
    if self.enable_mhw_mode:
        if not scene.get("mhw_saved_disable_rigging_valid", False):
            scene["mhw_saved_disable_rigging"] = bool(rigger_props.disable_rigging)
            scene["mhw_saved_disable_rigging_valid"] = True
        rigger_props.disable_rigging = True
    elif scene.get("mhw_saved_disable_rigging_valid", False):
        rigger_props.disable_rigging = bool(scene.get("mhw_saved_disable_rigging", False))
        del scene["mhw_saved_disable_rigging_valid"]
        if "mhw_saved_disable_rigging" in scene:
            del scene["mhw_saved_disable_rigging"]


class MHWModeProperties(PropertyGroup):
    enable_mhw_mode: BoolProperty(
        name="MHW: Iceborne Mode",
        description=(
            "Preserve game deform skeleton for MHW: Iceborne (.mod3) export: "
            "forces Disable Rigging, skips blank UV1 injection, skips Rigify/Lighting Panel/Bloom, "
            "and enables MHW cleanup/liner/outline/texture operators"
        ),
        default=False,
        update=_on_enable_mhw_mode_update,
    )

    delete_eyeshadow_strips: BoolProperty(
        name="Delete ZZZ Eyeshadow Strips",
        description=(
            "Detect floating upper-eyelid shadow overlay strips via classify_zzz_eyeshadow_faces "
            "and hard-delete them so MHW opaque PL_Mt never draws a grey bar across the upper iris"
        ),
        default=True,
    )

    delete_stencils_and_props: BoolProperty(
        name="Delete Stencils & Weapon/PET Props",
        description=(
            "Hard-delete hair shadows, face masks, effect meshes and other light or shadow layers, plus weapons and "
            "pets, and prune their unweighted bones (instead of merely hiding them)"
        ),
        default=True,
    )

    strip_extra_uvs: BoolProperty(
        name="Strip Extra UVs to UV0",
        description="Remove UV1/UV2/UV3 layers so every mesh has exactly 1 UV map (UV0) for MOD3 export",
        default=True,
    )

    self_line_double_sided_cloth: BoolProperty(
        name="Line Open Cloth (coat, skirt)",
        description=(
            "Give coats and skirts that are one sheet thick an inside: only where the back can really be "
            "seen, in the cloth's own colour, following the same bones"
        ),
        default=True,
    )

    generate_realized_outlines: BoolProperty(
        name="Build Outlines",
        description=(
            "Build real outline meshes (flipped copy pushed out by the thickness below per surface), "
            "without eyes, eyelids, nose and mouth, and without shadows"
        ),
        default=True,
    )

    outline_thickness_cloth_mm: FloatProperty(
        name="Cloth Outline (mm)",
        description="Inverted-hull outline thickness for cloth & garments (MHW calibrated: 1.8-1.9 mm)",
        default=1.85,
        min=0.2,
        max=5.0,
        step=5,
        precision=2,
    )

    outline_thickness_hair_mm: FloatProperty(
        name="Hair / Headgear Outline (mm)",
        description="Inverted-hull outline thickness for hair & rigid headgear (MHW calibrated: 1.8-1.9 mm)",
        default=1.85,
        min=0.2,
        max=5.0,
        step=5,
        precision=2,
    )

    outline_thickness_skin_mm: FloatProperty(
        name="Skin Outline (mm)",
        description="Inverted-hull outline thickness for skin limbs, torso & neck (MHW calibrated: 1.5 mm)",
        default=1.50,
        min=0.2,
        max=5.0,
        step=5,
        precision=2,
    )

    outline_thickness_face_mm: FloatProperty(
        name="Face / Jawline Outline (mm)",
        description="Inverted-hull outline thickness for face & jawline contour (MHW calibrated: 1.3 mm)",
        default=1.30,
        min=0.2,
        max=5.0,
        step=5,
        precision=2,
    )

    outline_thickness_fingers_mm: FloatProperty(
        name="Fingers Outline (mm)",
        description="Inverted-hull outline thickness for fingers with bone weight > 0.25 (MHW calibrated: 1.0 mm)",
        default=1.00,
        min=0.2,
        max=5.0,
        step=5,
        precision=2,
    )

    defer_face_outline: BoolProperty(
        name="Defer Face Outline (for CH-04 Face Rig)",
        description=(
            "Skip generating MHW_Outline_* on face meshes during 1-click prep so you can rig "
            "CH-04 / HelmFace anime-face bones first, then generate it or run Sync Outline + Lining Weights"
        ),
        default=False,
    )

    lift_matcap_tights: BoolProperty(
        name="Brighten Black Tights",
        description="Brighten pitch-black tights a little (only the leg pieces that use a socks matcap), so the leg shape stays visible",
        default=True,
    )

    mmd_atlas_override_path: StringProperty(
        name="MMD Atlas Override (Optional)",
        description=(
            "Optional Official MMD texture atlas (e.g. tex/髮.png) to use as a zero-bake drop-in "
            "albedo replacement for matching 2048px UV atlases (shaded tights + opaque bangs)"
        ),
        default="",
        subtype="FILE_PATH",
    )

    bake_sp_embers: BoolProperty(
        name="Bake Silver Palace Embers (Fire)",
        description=(
            "Bake source Emissive Fire Mask + Fire Color 1/2/3 + Fire Strength + one frame of T_Lava_Noise "
            "into a separate static *_EMI glow texture for Silver Palace Body/Hat/Skin materials"
        ),
        default=True,
    )

    bake_toon_look: BoolProperty(
        name="Bake Toon Look (Hair Highlights, Warm Ink)",
        description=(
            "Paint static Kajiya hair highlight bands into hair BML from the source masks/colours and tint "
            "MHW outline ink with PowerOutlineColor (Silver Palace)"
        ),
        default=True,
    )

    output_textures_dir: StringProperty(
        name="MHW Textures Output Dir",
        description=(
            "Target folder for converted MHW _BML / _NM / _RMT PNGs and texconv_manifest.json "
            "(empty uses <source folder>/mhw_textures)"
        ),
        default="",
        subtype="DIR_PATH",
    )


def register_mhw_props():
    bpy.utils.register_class(MHWModeProperties)
    bpy.types.Scene.mhw_mode_props = PointerProperty(type=MHWModeProperties)


def unregister_mhw_props():
    if hasattr(bpy.types.Scene, "mhw_mode_props"):
        del bpy.types.Scene.mhw_mode_props
    bpy.utils.unregister_class(MHWModeProperties)
