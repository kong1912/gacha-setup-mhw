"""MHW: Iceborne intake for every supported game: import, stencil/prop deletion, UV cleanup, transform baking.

Pure Blender bpy + bmesh + mathutils (zero external pip dependencies).
"""

import os
import re
import bpy
from mathutils import Matrix

from .mhw_names import is_junk_mesh


def _ensure_object_mode():
    active = bpy.context.view_layer.objects.active
    if active is None and bpy.data.objects:
        bpy.context.view_layer.objects.active = bpy.data.objects[0]
        active = bpy.context.view_layer.objects.active
    if active is not None and active.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass


def _find_models(directory):
    """All model files of a folder, biggest first."""
    found = []
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d != "__MACOSX" and not d.startswith(".")]
        for fn in files:
            if not fn.startswith(".") and fn.lower().endswith((".fbx", ".uemodel")):
                full = os.path.join(root, fn)
                found.append((os.path.getsize(full), full))
    return [path for _, path in sorted(found, reverse=True)]


def _resolve_input(filepath):
    """``(model files, biggest first; folder with the textures and materials)`` of a .zip, .7z, folder or file."""
    from setup_wizard.utils.archive_extractor import extract_character_archive, is_archive_file

    path = os.path.abspath(bpy.path.abspath(filepath))
    if is_archive_file(path):
        path, _ = extract_character_archive(path)
    if os.path.isdir(path):
        models = _find_models(path)
        if not models:
            raise FileNotFoundError(f"No .fbx or .uemodel model found in {filepath}")
        return models, path
    if os.path.isfile(path) and path.lower().endswith((".fbx", ".uemodel")):
        folder = os.path.dirname(path)
        has_json = any(f.lower().endswith(".json") for _, _, files in os.walk(folder) for f in files)
        return [path], folder if has_json else os.path.dirname(folder)
    raise ValueError(f"Unsupported model path: {filepath}")


def _import_model(context, models, game, source_dir):
    """Import the character: one FBX, or all parts of an Unreal pack."""
    if models[0].lower().endswith(".fbx"):
        res = bpy.ops.import_scene.fbx(filepath=models[0])
        if res != {"FINISHED"}:
            raise RuntimeError(f"FBX import failed for {models[0]}: {res}")
        return [models[0]]

    from setup_wizard import genshin_import_character_model as upstream

    parts = [m for m in models if m.lower().endswith(".uemodel")]
    lod0 = [m for m in parts if not re.search(r"_lod[1-9]", os.path.basename(m), re.I)]
    parts = [m for m in lod0 or parts if not re.search(r"weapon", os.path.basename(m), re.I)] or parts
    if game == "WUTHERING_WAVES":  # extra files are other outfits, except for a few characters upstream knows
        upstream._import_wuwa_uemodels_with_profiles(context, source_dir, parts[0])
        return [parts[0]]
    for path in parts:
        upstream._import_wuwa_uemodel(context, path)
    return parts


def _clear_pose(context, armature):
    """Drop the idle animation some packs are saved in, so the model stands in the pose it was skinned in."""
    moved = 0
    armature.animation_data_clear()
    for pb in armature.pose.bones:
        if any(abs(pb.matrix_basis[r][c] - (r == c)) > 1e-4 for r in range(3) for c in range(4)):
            moved += 1
        pb.matrix_basis = Matrix.Identity(4)
    context.view_layer.update()
    return moved


def import_character_for_mhw(filepath, context=None, clear_scene_first=False):
    """Import a character of any supported game (.zip, .7z, folder, .fbx or .uemodel) with its game skeleton.

    Returns dict with armature, meshes, model_path, source_dir, game, bind_pose_restored, pose_bones_cleared.
    """
    from .mhw_materials import load_material_metadata
    from .mhw_parts import bind_rigid_meshes, game_of

    if context is None:
        context = bpy.context
    _ensure_object_mode()

    if clear_scene_first:
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)

    models, source_dir = _resolve_input(filepath)
    game = game_of(load_material_metadata(source_dir))
    before = set(bpy.data.objects)
    used_models = _import_model(context, models, game, source_dir)
    imported = [o for o in bpy.data.objects if o not in before]
    armatures = [o for o in imported if o.type == "ARMATURE"]
    if len(armatures) > 1:  # body, face, hair and hat each came with their own copy of the skeleton
        from setup_wizard.genshin_import_character_model import _merge_nte_secondary_armatures
        _merge_nte_secondary_armatures(context, imported)
        imported = [o for o in bpy.data.objects if o not in before]
        armatures = [o for o in imported if o.type == "ARMATURE"]
    armature = max(armatures, key=lambda a: len(a.data.bones), default=None)

    pose_cleared = bind_restored = 0
    rigid = []
    if armature:
        if game == "PUNISHING_GRAY_RAVEN":
            from setup_wizard.utils import pgr_bind_pose
            bind_restored = pgr_bind_pose.restore_pgr_bind_pose(models[0], imported)
            pgr_bind_pose.bind_unskinned_pgr_faces(imported)
            pgr_bind_pose.bind_unskinned_bianca_bands(imported)
        pose_cleared = _clear_pose(context, armature)
        if game == "ARKNIGHTS_ENDFIELD":
            from setup_wizard.utils.ake_skin_weights import bind_lod_accessories
            bind_lod_accessories(armature, imported)
        rigid = bind_rigid_meshes(armature, [o for o in imported if o.type == "MESH"])

    # Reuse upstream ZZZ normal repair & BindPose recovery without destructive Rigify
    if game in ("ZENLESS_ZONE_ZERO", "UNKNOWN") and models[0].lower().endswith(".fbx"):
        try:
            from setup_wizard.utils.zzz_normal_repairs import repair_lindverne_body_normals
            repair_lindverne_body_normals(imported)
        except Exception as exc:
            print(f"[MHW Intake] Notice in repair_lindverne_body_normals: {exc}")
        if armature:
            try:
                from setup_wizard.utils.zzz_bind_pose import restore_zzz_bind_pose
                bind_restored = restore_zzz_bind_pose(models[0], armature)
            except Exception as exc:
                print(f"[MHW Intake] Notice in restore_zzz_bind_pose: {exc}")

    # Clean up redundant root Empties wrapping the armature
    if armature and armature.parent and armature.parent.type == "EMPTY":
        parent_empty = armature.parent
        mw = armature.matrix_world.copy()
        armature.parent = None
        armature.matrix_world = mw
        if not parent_empty.children:
            bpy.data.objects.remove(parent_empty, do_unlink=True)

    try:
        from setup_wizard.import_order import set_active_character_directory
        set_active_character_directory(source_dir)
    except Exception:
        pass
    context.scene["mhw_source_dir"] = source_dir
    context.scene["setup_wizard_imported_fbx_path"] = models[0]

    return {
        "armature": armature,
        "meshes": [o for o in imported if o.type == "MESH"],
        "model_path": models[0],
        "model_files": used_models,
        "source_dir": source_dir,
        "game": game,
        "bind_pose_restored": bind_restored,
        "pose_bones_cleared": pose_cleared,
        "rigid_meshes_bound": rigid,
    }


# Old name, still used by scripts written for the Zenless Zone Zero version
import_zzz_for_mhw = import_character_for_mhw


# Body bones that stay even without weights (the weight often sits on twist helpers), in every naming style:
# "Bip001 L Hand", "Bip001_L_Hand", "Bip001-L-Hand", "Bip001LHand"
_CORE_BIP = re.compile(
    r"^Bip001(?:[\s_-]*(?:Pelvis|Spine\d*|Neck|Head|[LR][\s_-]*(?:Clavicle|UpperArm|Forearm|Hand|Thigh|Calf|Foot|"
    r"Toe0|Finger\d+)))?$"
)
# "Wrist_L", "Hip_R", "Head_M" (Star Rail, Nexus Anima) and Unreal's "hand_l", "thigh_r", "spine_01"
_CORE_PLAIN = re.compile(
    r"^(?:(?:pelvis|root|hip|spine\d*|chest|neck|head)(?:_\d+)?(?:_m)?|(?:scapula|shoulder|elbow|wrist|hip|knee|ankle|"
    r"toes|clavicle|upperarm|lowerarm|hand|thigh|calf|foot|ball|(?:thumb|index|middle|ring|pinky)(?:finger)?_?\d+)_[lr])$",
    re.I,
)


def prune_unused_bones(armature, meshes, extra_prefixes=("bn_weapon", "bn_katana", "bn_scabbard", "bn_pet", "bn_outline")):
    """Remove unweighted weapon/pet/duplicate (.001) bones while keeping all ancestors of weighted bones."""
    if armature is None or armature.type != "ARMATURE":
        return []
    _ensure_object_mode()

    used = set()
    for obj in meshes:
        if obj.type != "MESH" or not obj.data:
            continue
        vg_map = {vg.index: vg.name for vg in obj.vertex_groups}
        for v in obj.data.vertices:
            for g in v.groups:
                if g.weight > 1e-5:
                    nm = vg_map.get(g.group)
                    if nm:
                        used.add(nm)

    # Protect every bone that is used or is an ancestor of a used bone
    keep = set()
    for b in armature.data.bones:
        if b.name in used:
            cur = b
            while cur is not None:
                keep.add(cur.name)
                cur = cur.parent

    bip = any(b.name.startswith("Bip001") for b in armature.data.bones)
    core_bip_pattern = _CORE_BIP if bip else _CORE_PLAIN
    for b in armature.data.bones:
        if core_bip_pattern.match(b.name):
            cur = b
            while cur is not None:
                keep.add(cur.name)
                cur = cur.parent

    to_remove = []
    for b in armature.data.bones:
        if b.name in keep:
            continue
        low = b.name.lower()
        if (
            any(low.startswith(p) for p in extra_prefixes)
            or re.search(r"\.\d{3}$", b.name)
            or low.endswith("_root")
            or low.endswith("_b")
            or low in ("faceshadowpoint", "nuochai_other03", "root", "elbow_r")
            or "thigh_twis_o" in low
            or "r_uparmtwist" in low
        ):
            to_remove.append(b.name)

    if not to_remove:
        return []

    bpy.ops.object.select_all(action="DESELECT")
    armature.hide_set(False)
    armature.hide_viewport = False
    armature.select_set(True)
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode="EDIT")
    ebs = armature.data.edit_bones
    removed = []
    for bname in to_remove:
        eb = ebs.get(bname)
        if eb is None:
            continue
        for child in list(eb.children):
            child.use_connect = False
            child.parent = eb.parent
        ebs.remove(eb)
        removed.append(bname)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Strip matching empty vertex groups from remaining meshes
    removed_set = set(removed)
    for obj in meshes:
        if obj.type == "MESH":
            for vg in list(obj.vertex_groups):
                if vg.name in removed_set:
                    obj.vertex_groups.remove(vg)

    return removed


def delete_junk_and_stencil_meshes(armature=None, meshes=None, delete_weapons_and_pets=True):
    """Hard-delete stencil/junk/weapon/PET meshes (never merely hide them) and prune unused bones."""
    _ensure_object_mode()
    if meshes is None:
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if armature is None:
        armature = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)

    deleted_meshes = []
    remaining = []
    for obj in list(meshes):
        if obj.name not in bpy.data.objects:
            continue
        if is_junk_mesh(obj.name, props_too=delete_weapons_and_pets):
            deleted_meshes.append(obj.name)
            me = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)
        else:
            remaining.append(obj)

    pruned_bones = prune_unused_bones(armature, remaining) if delete_weapons_and_pets else []
    return {
        "deleted_meshes": deleted_meshes,
        "pruned_bones": pruned_bones,
        "remaining_meshes": remaining,
    }


def delete_zzz_eyeshadow_strips(face_objs=None):
    """Detect floating ZZZ upper-eyelid shadow overlay faces and hard-delete them preserving shape keys."""
    _ensure_object_mode()
    from setup_wizard.utils.zzz_eyeshadow_geometry import classify_zzz_eyeshadow_faces

    if face_objs is None:
        face_objs = [
            o for o in bpy.context.scene.objects
            if o.type == "MESH" and "face" in o.name.lower() and "shadow" not in o.name.lower()
            and not o.name.startswith("MHW_Outline_")
        ]

    total_deleted = 0
    per_mesh = {}
    for obj in face_objs:
        if obj.type != "MESH" or not obj.data:
            continue
        indices = classify_zzz_eyeshadow_faces(obj)
        if not indices:
            per_mesh[obj.name] = 0
            continue

        # Delete via Edit Mode so Blender preserves ALL shape keys and custom split normals cleanly
        bpy.ops.object.select_all(action="DESELECT")
        obj.hide_set(False)
        obj.hide_viewport = False
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj

        me = obj.data
        for p in me.polygons:
            p.select = False
        for e in me.edges:
            e.select = False
        for v in me.vertices:
            v.select = False
        for idx in indices:
            if 0 <= idx < len(me.polygons):
                me.polygons[idx].select = True

        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.mesh.delete(type="FACE")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.delete_loose()
        bpy.ops.object.mode_set(mode="OBJECT")

        me.update()
        per_mesh[obj.name] = len(indices)
        total_deleted += len(indices)

    return {
        "total_faces_deleted": total_deleted,
        "per_mesh": per_mesh,
    }


def strip_extra_uvs_to_uv0(meshes=None):
    """Ensure every active mesh has exactly 1 UV map named UV0 (required for MHW MOD3)."""
    _ensure_object_mode()
    if meshes is None:
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]

    stripped_counts = {}
    for obj in meshes:
        if obj.type != "MESH" or not obj.data:
            continue
        uvs = obj.data.uv_layers
        if len(uvs) == 0:
            stripped_counts[obj.name] = 0
            continue
        # Prefer existing UV0 or UVMap, otherwise index 0
        keep_uv = uvs.get("UV0") or uvs.get("UVMap") or uvs[0]
        keep_name = keep_uv.name
        removed = 0
        # Collect names first: in Blender 4.5 removing a layer invalidates the other references.
        for uv_name in [uv.name for uv in uvs if uv.name != keep_name]:
            uvs.remove(uvs[uv_name])
            removed += 1
        uvs[0].name = "UV0"
        uvs.active_index = 0
        stripped_counts[obj.name] = removed
    return stripped_counts


def bake_root_transforms_preserve_shapekeys(armature, meshes):
    """Bake non-identity world transforms into armature bones, mesh vertices, custom normals, AND all shape keys."""
    _ensure_object_mode()
    if armature is None:
        return False

    bpy.context.view_layer.update()
    ident = Matrix.Identity(4)

    def _is_identity(m, eps=1e-5):
        return all(abs(m[r][c] - ident[r][c]) < eps for r in range(4) for c in range(4))

    arm_mw = armature.matrix_world.copy()
    mesh_mws = [(obj, obj.matrix_world.copy(), obj.parent) for obj in meshes if obj.type == "MESH" and obj.data]
    needs_bake = (not _is_identity(arm_mw)) or any(not _is_identity(mw) for _, mw, _ in mesh_mws)
    if not needs_bake:
        return False

    # 1. Transform armature edit bones into world space and reset armature matrix_world FIRST
    for obj, _, _ in mesh_mws:
        obj.parent = None
    bpy.context.view_layer.update()

    if not _is_identity(arm_mw):
        bpy.ops.object.select_all(action="DESELECT")
        armature.select_set(True)
        bpy.context.view_layer.objects.active = armature
        bpy.ops.object.mode_set(mode="EDIT")
        armature.data.transform(arm_mw)
        bpy.ops.object.mode_set(mode="OBJECT")
        armature.matrix_world = Matrix.Identity(4)
        bpy.context.view_layer.update()

    # 2. Bake every mesh into world space (vertices, custom normals, AND all shape keys)
    for obj, mw, was_parent in mesh_mws:
        me = obj.data
        if not _is_identity(mw):
            rot3 = mw.to_3x3().normalized()
            saved_cn = [rot3 @ cn.vector for cn in me.corner_normals] if me.has_custom_normals else None
            if me.shape_keys and me.shape_keys.key_blocks:
                # Transform all shape keys explicitly (me.transform does not update non-basis keys reliably)
                for kb in me.shape_keys.key_blocks:
                    for p in kb.data:
                        p.co = mw @ p.co
                for v in me.vertices:
                    v.co = mw @ v.co
                if saved_cn is not None:
                    me.normals_split_custom_set(saved_cn)
            else:
                me.transform(mw)
            me.update()
        obj.matrix_world = Matrix.Identity(4)
        if was_parent == armature:
            obj.parent = armature
            obj.matrix_parent_inverse = Matrix.Identity(4)

    bpy.context.view_layer.update()
    return True
