"""MHW: Iceborne Mode scene properties for the gacha-setup MHW fork."""

import bpy
from bpy.props import BoolProperty, FloatProperty, PointerProperty, StringProperty
from bpy.types import PropertyGroup


def _on_enable_mhw_mode_update(self, context):
    """Auto-enforce disable_rigging when MHW: Iceborne Mode is toggled ON."""
    if self.enable_mhw_mode and context and getattr(context, "scene", None):
        rigger_props = getattr(context.scene, "character_rigger_props", None)
        if rigger_props is not None and hasattr(rigger_props, "disable_rigging"):
            rigger_props.disable_rigging = True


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
            "Hard-delete HairShadow, fx, EffectMesh, EyeStar, and non-character Weapon/PET meshes "
            "and prune their unweighted bones (instead of merely hiding them)"
        ),
        default=True,
    )

    strip_extra_uvs: BoolProperty(
        name="Strip Extra UVs to UV0",
        description="Remove UV1/UV2/UV3 layers so every mesh has exactly 1 UV map (UV0) for MOD3 export",
        default=True,
    )

    self_line_double_sided_cloth: BoolProperty(
        name="Self-Line Double-Sided Cloth (_Cull=0)",
        description=(
            "Duplicate open single-sheet cloth panels marked _Cull=0, flip normals, inset +0.5 mm, "
            "and assign a plain matte inner lining preserving 100% skin weights"
        ),
        default=True,
    )

    generate_realized_outlines: BoolProperty(
        name="Generate Realized MHW Outlines",
        description=(
            "Realize ZZZ Outlines / face_outlines Geometry Nodes via Realize Instances "
            "with face mask + blink exclusion, backface culling ON, and Mod3_Mesh_ShadowFlag = 17"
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
            "CH-04 / HelmFace anime-face bones first, then generate or run Sync Face Outline Weights"
        ),
        default=False,
    )

    lift_matcap_tights: BoolProperty(
        name="Lift Pitch-Black MatCap Tights",
        description="Automatically lift near-pitch-black MatCap-dependent tights albedo during MHW texture conversion",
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

    output_textures_dir: StringProperty(
        name="MHW Textures Output Dir",
        description="Target folder for converted MHW _BML / _NM / _RMT PNGs and texconv_manifest.json",
        default="",
        subtype="DIR_PATH",
    )

    skip_miyabi_arm_lower: BoolProperty(
        name="Skip Miyabi Right-Arm A-Pose Lowering",
        description=(
            "Prevent zzz_miyabi.py from lowering Miyabi's right arm into A-pose "
            "(MHW requires T-pose; keep right arm horizontal)"
        ),
        default=True,
    )


def register_mhw_props():
    bpy.utils.register_class(MHWModeProperties)
    bpy.types.Scene.mhw_mode_props = PointerProperty(type=MHWModeProperties)


def unregister_mhw_props():
    if hasattr(bpy.types.Scene, "mhw_mode_props"):
        del bpy.types.Scene.mhw_mode_props
    bpy.utils.unregister_class(MHWModeProperties)
