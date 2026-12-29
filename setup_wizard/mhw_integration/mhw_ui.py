"""Blender N-Panel UI for MHW: Iceborne Mode inside the Gacha Setup sidebar."""

import bpy
from bpy.types import Panel


class MHW_PT_IcebornePipeline(Panel):
    bl_label = "MHW: Iceborne Pipeline"
    bl_idname = "MHW_PT_IcebornePipeline"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Gacha Setup"
    bl_order = 5

    def draw(self, context):
        layout = self.layout
        props = getattr(context.scene, "mhw_mode_props", None)
        if props is None:
            layout.label(text="MHW properties not registered.", icon="ERROR")
            return

        header_box = layout.box()
        header_box.prop(props, "enable_mhw_mode", icon="MOD_ARMATURE")

        col = layout.column(align=True)
        col.operator("mhw_gacha.run_zzz_mhw_prep", text="Run MHW Prep (any game)", icon="PLAY")
        col.operator("mhw_gacha.make_face_shapes", text="Make MHW Face Shapes", icon="SHAPEKEY_DATA")
        col.operator("mhw_gacha.set_up_eyes", text="Make Eyes Look Around", icon="HIDE_OFF")

        phys = layout.column(align=True)
        phys.label(text="Before One-Click Convert (optional):", icon="PHYSICS")
        phys.operator("mhw_gacha.tag_physics_from_source", text="Tag Physics From Source Collections", icon="GROUP_VERTEX")
        phys.label(text="After creating the CTC chains:", icon="PHYSICS")
        phys.operator("mhw_gacha.set_physics", text="Set Cloth and Hair Physics", icon="FORCE_WIND").kind = "AUTO"
        phys.operator_menu_enum("mhw_gacha.set_physics", "kind", text="Set Selected Chains As", icon="RESTRICT_SELECT_OFF")
        phys.operator("mhw_gacha.add_head_ball", text="Add Head Ball", icon="MESH_UVSPHERE")
        phys.operator("mhw_gacha.clamp_collisions", text="Fix Rest Collisions", icon="SHADERFX")

        layout.separator()
        layout.operator("mhw_gacha.check_my_mod", text="Check My Mod", icon="VIEWZOOM")
        col.operator("mhw_gacha.add_bone_templates", text="Add Bone Templates to Modding Toolkit", icon="BONE_DATA")

        opts = layout.box()
        opts.label(text="MHW Prep Options", icon="PREFERENCES")
        opts.prop(props, "delete_eyeshadow_strips")
        opts.prop(props, "delete_stencils_and_props")
        opts.prop(props, "strip_extra_uvs")
        opts.prop(props, "self_line_double_sided_cloth")
        opts.prop(props, "generate_realized_outlines")
        if props.generate_realized_outlines:
            tbox = opts.box()
            tbox.label(text="Per-Surface Outline Thickness (mm)", icon="DRIVER_DISTANCE")
            tbox.prop(props, "outline_thickness_cloth_mm")
            tbox.prop(props, "outline_thickness_hair_mm")
            tbox.prop(props, "outline_thickness_skin_mm")
            tbox.prop(props, "outline_thickness_face_mm")
            tbox.prop(props, "outline_thickness_fingers_mm")
            tbox.prop(props, "defer_face_outline")
            note = tbox.column(align=True)
            note.scale_y = 0.85
            note.label(text="If rigging CH-04 anime face bones afterwards,", icon="INFO")
            note.label(text="run Sync Outline + Lining Weights or defer face outline.")
        opts.prop(props, "lift_matcap_tights")
        opts.prop(props, "mmd_atlas_override_path")
        opts.prop(props, "bake_sp_embers")
        opts.prop(props, "bake_toon_look")
        opts.prop(props, "output_textures_dir")

        steps = layout.box()
        steps.label(text="Individual MHW Steps", icon="TOOL_SETTINGS")
        scol = steps.column(align=True)
        scol.operator("mhw_gacha.delete_eyeshadow_strips", text="Delete ZZZ Eyeshadow Strips", icon="X")
        scol.operator("mhw_gacha.self_line_cloth", text="Line Open Cloth", icon="MOD_SOLIDIFY")
        scol.operator("mhw_gacha.generate_outlines", text="Generate MHW Outlines", icon="GEOMETRY_NODES")
        scol.operator("mhw_gacha.sync_face_outline_weights", text="Sync Outline + Lining Weights", icon="GROUP_VERTEX")
        scol.operator("mhw_gacha.convert_textures", text="Convert MHW Textures", icon="TEXTURE")
        scol.operator("mhw_gacha.audit_readiness", text="Run MHW Readiness Audit", icon="CHECKMARK")


def register_mhw_ui():
    bpy.utils.register_class(MHW_PT_IcebornePipeline)


def unregister_mhw_ui():
    bpy.utils.unregister_class(MHW_PT_IcebornePipeline)
