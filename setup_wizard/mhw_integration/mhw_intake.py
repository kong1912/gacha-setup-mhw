"""MHW: Iceborne intake, stencil/prop deletion, eyeshadow removal, UV cleanup, and transform baking.

Pure Blender bpy + bmesh + mathutils (zero external pip dependencies).
"""

import os
import re
import tempfile
import bpy
import bmesh
from mathutils import Matrix


STENCIL_MESH_KEYWORDS = (
    "hairshadow",
    "effectmesh",
    "eyestar",
    "_ol",
    "damage",
    "_het",
    "_heta",
    "_fs",
)

PROP_MESH_KEYWORDS = (
    "weapon",
    "_pet",
    "pet_",
)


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


def _find_fbx_in_dir(directory):
    candidates = []
    for root, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d != "__MACOSX" and not d.startswith(".")]
        for fn in files:
            if fn.startswith("._") or fn.startswith("."):
                continue
            if fn.lower().endswith(".fbx"):
                full = os.path.join(root, fn)
                candidates.append((os.path.getsize(full), full))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def import_zzz_for_mhw(filepath, context=None, clear_scene_first=False):
    """Import a ZZZ character (.zip, .7z, folder, or .fbx) without Rigify conversion.

    Returns dict with armature, meshes, fbx_path, source_dir, bind_pose_restored.
    """
    if context is None:
        context = bpy.context
    _ensure_object_mode()

    if clear_scene_first:
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)

    resolved = os.path.abspath(bpy.path.abspath(filepath))
    fbx_path = None
    source_dir = None

    from setup_wizard.utils.archive_extractor import (
        is_archive_file,
        extract_character_archive,
        find_character_root_and_model,
    )

    if is_archive_file(resolved):
        source_dir, model_path = extract_character_archive(resolved)
        if model_path and model_path.lower().endswith(".fbx"):
            fbx_path = model_path
        elif source_dir:
            fbx_path = _find_fbx_in_dir(source_dir)
    elif os.path.isdir(resolved):
        source_dir = resolved
        fbx_path = _find_fbx_in_dir(resolved)
    elif os.path.isfile(resolved) and resolved.lower().endswith(".fbx"):
        fbx_path = resolved
        source_dir = os.path.dirname(resolved)
    else:
        raise ValueError(f"Unsupported ZZZ input path: {filepath}")

    if not fbx_path or not os.path.isfile(fbx_path):
        raise FileNotFoundError(f"No .fbx model found in {filepath}")

    before = set(bpy.data.objects)
    res = bpy.ops.import_scene.fbx(filepath=fbx_path)
    if res != {"FINISHED"}:
        raise RuntimeError(f"FBX import failed for {fbx_path}: {res}")

    imported = [o for o in bpy.data.objects if o not in before]
    armature = next((o for o in imported if o.type == "ARMATURE"), None)
    meshes = [o for o in imported if o.type == "MESH"]

    if armature:
        armature.animation_data_clear()

    # Reuse upstream ZZZ normal repair & BindPose recovery without destructive Rigify
    try:
        from setup_wizard.utils.zzz_normal_repairs import repair_lindverne_body_normals
        repair_lindverne_body_normals(imported)
    except Exception as exc:
        print(f"[MHW Intake] Notice in repair_lindverne_body_normals: {exc}")

    bind_restored = 0
    if armature:
        try:
            from setup_wizard.utils.zzz_bind_pose import restore_zzz_bind_pose
            bind_restored = restore_zzz_bind_pose(fbx_path, armature)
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

    if source_dir:
        try:
            from setup_wizard.import_order import set_active_character_directory
            set_active_character_directory(source_dir)
        except Exception:
            pass
        context.scene["mhw_source_dir"] = source_dir
        context.scene["setup_wizard_imported_fbx_path"] = fbx_path

    return {
        "armature": armature,
        "meshes": meshes,
        "fbx_path": fbx_path,
        "source_dir": source_dir,
        "bind_pose_restored": bind_restored,
    }


def _is_junk_mesh(obj, delete_weapons_and_pets=True):
    low = obj.name.lower()
    # Strictly protect our own generated MHW inverted-hull outline shells
    if low.startswith("mhw_outline_"):
        return False
    base = re.sub(r"\.\d{3}$", "", low)
    if (
        base == "outline"
        or base.endswith("_outline")
        or base.endswith("outline")
        or base.endswith("_ol")
        or re.search(r"(?:^|[_\s.-])outline(?:$|[_\s.\d])", base)
    ):
        return True
    if any(kw in low for kw in STENCIL_MESH_KEYWORDS):
        return True
    if re.search(r"(?:^|[_.\s])fx(?:$|[_.\s\d])", low):
        return True
    if delete_weapons_and_pets:
        if "weapon" in low or low.endswith("_pet") or "_pet." in low or low == "pet":
            return True
    return False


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

    # Also protect standard Bip001 core skeleton bones even when weights live on twist helpers
    core_bip_pattern = re.compile(
        r"^Bip001(?:\s+(?:Pelvis|Spine\d*|Neck|Head|[LR]\s+(?:Clavicle|UpperArm|Forearm|Hand|Thigh|Calf|Foot|Toe0|Finger\d+)))?$"
    )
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
        if _is_junk_mesh(obj, delete_weapons_and_pets=delete_weapons_and_pets):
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
        for uv in list(uvs):
            if uv.name != keep_name:
                uvs.remove(uv)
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
