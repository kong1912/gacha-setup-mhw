"""Headless- and UI-callable Blender operators for the MHW: Iceborne pipeline (every supported game)."""

import json
import os
import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty
from bpy.types import Operator


def _get_props(context):
    return getattr(context.scene, "mhw_mode_props", None)


class MHW_OT_DeleteEyeshadowStrips(Operator):
    """Detect and hard-delete ZZZ floating upper-eyelid shadow overlay strips (preserves shape keys)"""
    bl_idname = "mhw_gacha.delete_eyeshadow_strips"
    bl_label = "Delete ZZZ Eyeshadow Strips"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from setup_wizard.mhw_integration.mhw_intake import delete_zzz_eyeshadow_strips
        res = delete_zzz_eyeshadow_strips()
        self.report({"INFO"}, f"Deleted {res['total_faces_deleted']} ZZZ eyeshadow strip face(s).")
        return {"FINISHED"}


class MHW_OT_SelfLineCloth(Operator):
    """Build the inside of open double-sided cloth (coat, skirt) in the colour of the cloth itself"""
    bl_idname = "mhw_gacha.self_line_cloth"
    bl_label = "Line Open Cloth"
    bl_options = {"REGISTER", "UNDO"}

    source_dir: StringProperty(name="Source Dir", default="", subtype="DIR_PATH")
    inset_mm: FloatProperty(name="Inset (mm)", default=0.5, min=0.1, max=3.0)

    def execute(self, context):
        from setup_wizard.mhw_integration.mhw_cloth_liner import self_line_double_sided_cloth
        sdir = self.source_dir or context.scene.get("mhw_source_dir", "")
        res = self_line_double_sided_cloth(source_dir=sdir, inset_mm=self.inset_mm)
        self.report(
            {"INFO"},
            f"Created {len(res['created_linings'])} lining mesh(es) ({res['total_lining_triangles']} tris).",
        )
        return {"FINISHED"}


class MHW_OT_GenerateOutlines(Operator):
    """Generate exact metric per-surface MHW inverted-hull cel-outlines preserving 100% skin weights"""
    bl_idname = "mhw_gacha.generate_outlines"
    bl_label = "Generate MHW Outlines"
    bl_options = {"REGISTER", "UNDO"}

    thickness_cloth_mm: FloatProperty(name="Cloth (mm)", default=1.85, min=0.2, max=5.0)
    thickness_hair_mm: FloatProperty(name="Hair (mm)", default=1.85, min=0.2, max=5.0)
    thickness_skin_mm: FloatProperty(name="Skin (mm)", default=1.50, min=0.2, max=5.0)
    thickness_face_mm: FloatProperty(name="Face (mm)", default=1.30, min=0.2, max=5.0)
    thickness_fingers_mm: FloatProperty(name="Fingers (mm)", default=1.00, min=0.2, max=5.0)
    include_face: BoolProperty(name="Include Face Outlines", default=True)

    def execute(self, context):
        from setup_wizard.mhw_integration.mhw_outlines import generate_mhw_outlines
        props = _get_props(context)

        def _pick(op_prop, scene_prop):
            if self.properties.is_property_set(op_prop):
                return getattr(self, op_prop)
            if props is not None and hasattr(props, scene_prop):
                return getattr(props, scene_prop)
            return getattr(self, op_prop)

        include_face = self.include_face
        if not self.properties.is_property_set("include_face") and props is not None:
            include_face = not bool(getattr(props, "defer_face_outline", False))

        res = generate_mhw_outlines(
            thickness_cloth_mm=_pick("thickness_cloth_mm", "outline_thickness_cloth_mm"),
            thickness_hair_mm=_pick("thickness_hair_mm", "outline_thickness_hair_mm"),
            thickness_skin_mm=_pick("thickness_skin_mm", "outline_thickness_skin_mm"),
            thickness_face_mm=_pick("thickness_face_mm", "outline_thickness_face_mm"),
            thickness_fingers_mm=_pick("thickness_fingers_mm", "outline_thickness_fingers_mm"),
            include_face=include_face,
        )
        self.report(
            {"INFO"},
            f"Generated {len(res['created_outlines'])} MHW outline mesh(es) ({res['total_outline_triangles']} tris).",
        )
        return {"FINISHED"}


class MHW_OT_SyncFaceOutlineWeights(Operator):
    """Copy the weights of every mesh onto its outline and lining. Run it after any weight change (face bones, retarget, cloth)"""
    bl_idname = "mhw_gacha.sync_face_outline_weights"
    bl_label = "Sync Outline and Lining Weights"
    bl_options = {"REGISTER", "UNDO"}

    only_faces: BoolProperty(name="Only Faces", default=False)
    source_face_name: StringProperty(
        name="Source Face Mesh (Optional)",
        description="Optional exact source face mesh name; leave empty to sync every outline and lining",
        default="",
    )
    outline_mesh_name: StringProperty(
        name="Outline Mesh (Optional)",
        description="Optional exact outline mesh name; leave empty to auto-match",
        default="",
    )

    def execute(self, context):
        from setup_wizard.mhw_integration.mhw_outlines import (
            sync_outline_weights_from_source,
            sync_all_shell_weights,
        )
        if self.source_face_name and self.outline_mesh_name:
            src = bpy.data.objects.get(self.source_face_name)
            ol = bpy.data.objects.get(self.outline_mesh_name)
            if src is None or ol is None:
                self.report({"ERROR"}, f"Could not find meshes '{self.source_face_name}' and '{self.outline_mesh_name}'.")
                return {"CANCELLED"}
            results = [sync_outline_weights_from_source(src, ol)]
        else:
            results = sync_all_shell_weights(context=context, only_faces=self.only_faces)

        if not results:
            self.report({"WARNING"}, "No outline or lining found to sync.")
            return {"CANCELLED"}

        context.scene["mhw_face_outline_sync_json"] = json.dumps(results, default=str)
        total_v = sum(r["vertices_synced"] for r in results)
        max_err = max(r["max_abs_weight_diff"] for r in results)
        self.report(
            {"INFO"},
            f"Synced {len(results)} outline / lining mesh(es) ({total_v} verts, max_diff={max_err:.6f}).",
        )
        return {"FINISHED"}


class MHW_OT_ConvertTextures(Operator):
    """Convert the game's textures into MHW _BML / _NM / _RMT PNGs + texconv_manifest.json"""
    bl_idname = "mhw_gacha.convert_textures"
    bl_label = "Convert MHW Textures"
    bl_options = {"REGISTER"}

    source_dir: StringProperty(name="Source Dir", default="", subtype="DIR_PATH")
    output_dir: StringProperty(name="Output Dir", default="", subtype="DIR_PATH")
    mmd_atlas_override_path: StringProperty(name="MMD Atlas Override", default="", subtype="FILE_PATH")

    def execute(self, context):
        try:
            from setup_wizard.mhw_integration import mhw_textures
        except ImportError as exc:
            self.report({"ERROR"}, f"Could not load the MHW textures module: {exc}")
            return {"CANCELLED"}

        props = _get_props(context)
        sdir = self.source_dir or context.scene.get("mhw_source_dir", "")
        odir = self.output_dir or (props.output_textures_dir if props else "") or (
            os.path.join(sdir, "mhw_textures") if sdir else ""
        )
        mmd_override = self.mmd_atlas_override_path or (props.mmd_atlas_override_path if props else "")
        lift = props.lift_matcap_tights if props else True

        if not sdir or not os.path.isdir(sdir):
            self.report({"ERROR"}, f"Valid source_dir required (got '{sdir}').")
            return {"CANCELLED"}

        res = mhw_textures.convert_character_textures(
            source_dir=sdir,
            out_dir=odir,
            lift_matcap_tights=lift,
            meshes=[o for o in context.scene.objects if o.type == "MESH"],
            mmd_atlas_override_path=mmd_override or None,
            bake_sp_embers=(props.bake_sp_embers if props else True),
            bake_toon_look=(props.bake_toon_look if props else True),
        )
        context.scene["mhw_textures_result_json"] = json.dumps(res, default=str)
        self.report({"INFO"}, f"Converted {len(res.get('manifest_entries', []))} MHW texture(s) into {odir}.")
        return {"FINISHED"}


class MHW_OT_AuditReadiness(Operator):
    """Audit active meshes and armature against MHW: Iceborne MOD3 limits and known rig traps"""
    bl_idname = "mhw_gacha.audit_readiness"
    bl_label = "Run MHW Readiness Audit"
    bl_options = {"REGISTER"}

    report_output_path: StringProperty(name="Optional JSON Output", default="", subtype="FILE_PATH")

    def execute(self, context):
        try:
            from setup_wizard.mhw_integration import mhw_audit
        except ImportError as exc:
            self.report({"ERROR"}, f"Could not load the MHW audit module: {exc}")
            return {"CANCELLED"}

        report = mhw_audit.audit_mhw_readiness()
        context.scene["mhw_audit_report_json"] = json.dumps(report, default=str)
        if self.report_output_path:
            os.makedirs(os.path.dirname(os.path.abspath(self.report_output_path)), exist_ok=True)
            with open(self.report_output_path, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2, default=str)
        summary = mhw_audit.format_audit_report(report)
        print(summary)
        self.report({"INFO"}, summary.splitlines()[0] if summary else "MHW audit complete.")
        return {"FINISHED"}


class MHW_OT_RunZZZMHWPrep(Operator):
    """One-click MHW: Iceborne preparation for a character of any supported game (import, cleanup, lining, outlines, textures, audit)"""
    bl_idname = "mhw_gacha.run_zzz_mhw_prep"
    bl_label = "Run MHW Prep"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(
        name="Model / Archive / Folder",
        description="Optional .zip, .7z, folder, .fbx or .uemodel to import (leave empty to prep already-imported scene)",
        default="",
        subtype="FILE_PATH",
    )
    source_dir: StringProperty(name="Source Dir (for JSON/Textures)", default="", subtype="DIR_PATH")
    output_textures_dir: StringProperty(name="Output Textures Dir", default="", subtype="DIR_PATH")
    mmd_atlas_override_path: StringProperty(name="MMD Atlas Override", default="", subtype="FILE_PATH")
    clear_scene_first: BoolProperty(name="Clear Scene Before Import", default=False)
    bake_root_transforms: BoolProperty(name="Bake Root Transforms", default=True)
    report_output_path: StringProperty(name="Summary JSON Path", default="", subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.uemodel;*.fbx;*.zip;*.7z", options={"HIDDEN"})

    def invoke(self, context, event):
        # Nothing to prepare yet: ask for the model instead of doing nothing
        if not self.filepath and not any(o.type == "ARMATURE" for o in context.scene.objects):
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        from setup_wizard.mhw_integration.mhw_intake import (
            import_character_for_mhw,
            delete_junk_and_stencil_meshes,
            delete_zzz_eyeshadow_strips,
            strip_extra_uvs_to_uv0,
            bake_root_transforms_preserve_shapekeys,
        )
        from setup_wizard.mhw_integration.mhw_cloth_liner import self_line_double_sided_cloth
        from setup_wizard.mhw_integration.mhw_outlines import generate_mhw_outlines
        from setup_wizard.mhw_integration.mhw_materials import GAME_LABELS, load_material_metadata
        from setup_wizard.mhw_integration.mhw_names import is_generated_shell
        from setup_wizard.mhw_integration.mhw_parts import (
            delete_hidden_layers,
            game_of,
            split_combined_meshes,
            mark_see_through_faces,
            set_up_base_materials,
        )

        props = _get_props(context)
        if props is not None:
            props.enable_mhw_mode = True
        rigger_props = getattr(context.scene, "character_rigger_props", None)
        if rigger_props is not None and hasattr(rigger_props, "disable_rigging"):
            rigger_props.disable_rigging = True

        summary = {}
        armature = None
        meshes = None
        sdir = self.source_dir or context.scene.get("mhw_source_dir", "")

        # 1. Optional Intake
        if self.filepath:
            intake = import_character_for_mhw(
                self.filepath,
                context=context,
                clear_scene_first=self.clear_scene_first,
            )
            armature = intake["armature"]
            meshes = intake["meshes"]
            sdir = sdir or intake["source_dir"] or ""
            summary["intake"] = {
                "fbx_path": intake["model_path"],
                "model_files": intake["model_files"],
                "source_dir": sdir,
                "imported_mesh_count": len(meshes),
                "bind_pose_restored": intake["bind_pose_restored"],
                "pose_bones_cleared": intake["pose_bones_cleared"],
                "rigid_meshes_bound": intake["rigid_meshes_bound"],
            }
        else:
            armature = next((o for o in context.scene.objects if o.type == "ARMATURE"), None)
            # Outlines and linings of an earlier run are rebuilt below, never used as input
            meshes = [o for o in context.scene.objects if o.type == "MESH" and not is_generated_shell(o.name)]

        metadata = load_material_metadata(sdir) if sdir and os.path.isdir(sdir) else {}
        game = game_of(metadata)
        summary["game"] = GAME_LABELS[game]

        # 2. Hard-delete stencils/junk/props + prune unused bones
        if props is None or props.delete_stencils_and_props:
            meshes, hidden = delete_hidden_layers(meshes, metadata)
            clean = delete_junk_and_stencil_meshes(armature=armature, meshes=meshes, delete_weapons_and_pets=True)
            meshes = clean["remaining_meshes"]
            summary["cleanup"] = {
                "deleted_meshes": clean["deleted_meshes"],
                "deleted_layers": hidden,
                "pruned_bones_count": len(clean["pruned_bones"]),
                "remaining_mesh_count": len(meshes),
            }

        # 3. Bake non-identity FBX root transforms into vertices + shape keys
        if self.bake_root_transforms and armature is not None:
            summary["transforms_baked"] = bake_root_transforms_preserve_shapekeys(armature, meshes)

        # Face, hair and body apart, and a note on every face you can look through
        meshes, summary["split_meshes"] = split_combined_meshes(meshes, metadata)
        summary["see_through"] = mark_see_through_faces(meshes, metadata)
        summary["materials"] = set_up_base_materials(meshes, metadata)
        # Tag source hair/cloth bones by kind before later conversion to MhBone_* (Phase 5 physics helper)
        if armature is not None:
            try:
                from setup_wizard.mhw_integration.mhw_physics import tag_physics_kinds
                summary["physics_tags"] = tag_physics_kinds(armature, meshes)
            except Exception as exc:
                summary["physics_tags"] = {"skipped": str(exc)}

        # 4. Delete ZZZ upper-eyelid shadow overlay strips (other games keep them in a material of their own)
        if (props is None or props.delete_eyeshadow_strips) and game in ("ZENLESS_ZONE_ZERO", "UNKNOWN"):
            summary["eyeshadow_removal"] = delete_zzz_eyeshadow_strips(
                [o for o in meshes if "face" in o.name.lower()]
            )

        # 5. Strip extra UVs to 1 clean UV0
        if props is None or props.strip_extra_uvs:
            summary["uv_strip"] = strip_extra_uvs_to_uv0(meshes)

        # Enforce backface culling ON on all base materials for honest MHW preview
        for obj in meshes:
            for slot in obj.material_slots:
                if slot.material:
                    slot.material.use_backface_culling = True

        # 6. Self-line double-sided (_Cull=0) open cloth
        if props is None or props.self_line_double_sided_cloth:
            summary["cloth_lining"] = self_line_double_sided_cloth(source_dir=sdir, meshes=meshes, inset_mm=0.5)

        # 7. Generate exact metric per-surface MHW inverted-hull outlines
        if props is None or props.generate_realized_outlines:
            include_face = not bool(getattr(props, "defer_face_outline", False)) if props else True
            summary["outlines"] = generate_mhw_outlines(
                meshes=meshes,
                thickness_cloth_mm=(props.outline_thickness_cloth_mm if props else 1.85),
                thickness_hair_mm=(props.outline_thickness_hair_mm if props else 1.85),
                thickness_skin_mm=(props.outline_thickness_skin_mm if props else 1.50),
                thickness_face_mm=(props.outline_thickness_face_mm if props else 1.30),
                thickness_fingers_mm=(props.outline_thickness_fingers_mm if props else 1.00),
                include_face=include_face,
            )

        # 8. Convert MHW textures (when mhw_textures is present & source_dir exists)
        odir = self.output_textures_dir or (props.output_textures_dir if props else "")
        if not odir and sdir:
            odir = os.path.join(sdir, "mhw_textures")
        mmd_override = self.mmd_atlas_override_path or (props.mmd_atlas_override_path if props else "")
        if sdir and os.path.isdir(sdir) and odir:
            try:
                from setup_wizard.mhw_integration import mhw_textures
                summary["textures"] = mhw_textures.convert_character_textures(
                    source_dir=sdir,
                    out_dir=odir,
                    lift_matcap_tights=(props.lift_matcap_tights if props else True),
                    meshes=[o for o in context.scene.objects if o.type == "MESH"],
                    mmd_atlas_override_path=mmd_override or None,
                    bake_sp_embers=(props.bake_sp_embers if props else True),
                    bake_toon_look=(props.bake_toon_look if props else True),
                )
                summary["textures"]["output_dir"] = os.path.abspath(odir)
            except ImportError as exc:
                summary["textures"] = {"skipped": f"could not load the MHW textures module: {exc}"}
        else:
            summary["textures"] = {"skipped": "no source directory with material files"}

        # 9. Run MHW Readiness Audit (when mhw_audit is present)
        try:
            from setup_wizard.mhw_integration import mhw_audit
            all_active_meshes = [o for o in context.scene.objects if o.type == "MESH"]
            summary["audit"] = mhw_audit.audit_mhw_readiness(armature=armature, meshes=all_active_meshes)
        except ImportError as exc:
            summary["audit"] = {"skipped": f"could not load the MHW audit module: {exc}"}

        context.scene["mhw_prep_summary_json"] = json.dumps(summary, default=str)
        if self.report_output_path:
            os.makedirs(os.path.dirname(os.path.abspath(self.report_output_path)), exist_ok=True)
            with open(self.report_output_path, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, default=str)

        if game == "UNKNOWN":
            self.report({"WARNING"}, "MHW prep finished, but found no material files, so the parts are not sorted and "
                                     "have no pictures. Start with an empty scene and let this button import the model.")
            return {"FINISHED"}
        self.report({"INFO"}, f"MHW: Iceborne prep completed ({summary['game']}).")
        return {"FINISHED"}


CLASSES = (
    MHW_OT_DeleteEyeshadowStrips,
    MHW_OT_SelfLineCloth,
    MHW_OT_GenerateOutlines,
    MHW_OT_SyncFaceOutlineWeights,
    MHW_OT_ConvertTextures,
    MHW_OT_AuditReadiness,
    MHW_OT_RunZZZMHWPrep,
)


def register_mhw_operators():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister_mhw_operators():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
