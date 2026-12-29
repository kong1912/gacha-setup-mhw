"""MHW: Iceborne ``.mod3`` readiness pre-flight auditor for Blender.

Pure Blender (``bpy`` / ``bmesh``) + ``numpy`` + Python standard library.
Designed for integration into ``setup_wizard/mhw_integration/mhw_audit.py``
of the ``PaoloESAN/gacha-setup`` MHW fork.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import bmesh
import bpy
import numpy as np

from .mhw_names import has_word, is_generated_shell, is_junk_mesh, mhbone_id
from .mhw_outlines import shell_matches_source

# MHW hard engine caps (verified in mhw-toolchain & mhw-physics)
MHW_MAX_BONES_PER_MOD3 = 255
MHW_MAX_WEIGHTS_PER_VERT = 8
MHW_MAX_VERTS_PER_SUBMESH = 65535

# Physics / cloth bone patterns for Miyabi-class rig trap checks
CLOTH_CHAIN_PATTERNS = ("majia", "coat", "jacket", "cape", "haori", "furisode", "ribbon", "cloth", "sash")
SKIRT_CHAIN_PATTERNS = ("skirt", "q_")
BREAST_BONE_PATTERNS = ("chest_l", "chest_r", "breast", "boob", "胸", "乳")
SPINE_BONE_PATTERNS = ("spine", "上半身")
PHYSICS_BONE_PATTERNS = (
    "hair", "skirt", "majia", "furisode", "sleeve", "pds_", "ld_",
    "ctr_", "ribbon", "cape", "coat", "tail", "tassel", "chain", "cloth", "q_",
)


def _ensure_object_mode() -> None:
    if bpy.context.view_layer.objects.active is None and bpy.data.objects:
        bpy.context.view_layer.objects.active = bpy.data.objects[0]
    try:
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    except RuntimeError:
        pass


def _is_physics_bone_name(name: str) -> bool:
    nl = name.lower()
    if nl.startswith("bip001") or nl.startswith("mhbone_"):
        return False
    return any(k in nl for k in PHYSICS_BONE_PATTERNS) or has_word(name, ("ear",))


def _find_bone_by_candidates(bone_map: Dict[str, Any], candidates: Sequence[str]) -> Optional[str]:
    lower_map = {k.lower().strip(): k for k in bone_map.keys()}
    for cand in candidates:
        hit = lower_map.get(cand.lower())
        if hit:
            return hit
    return None


def _measure_arm_drop_angles(armature: bpy.types.Object) -> Dict[str, Any]:
    """Detect A-pose vs T-pose arm drop angles and L/R asymmetry (e.g. Miyabi 49.55° vs 0.48°)."""
    bones = armature.data.bones
    mw = armature.matrix_world

    l_ua = _find_bone_by_candidates(bones, ("Bip001 L UpperArm", "MhBone_006", "左腕", "upperarm_l", "UpperArm_L"))
    l_fa = _find_bone_by_candidates(bones, ("Bip001 L Forearm", "MhBone_007", "左ひじ", "lowerarm_l", "Forearm_L"))
    r_ua = _find_bone_by_candidates(bones, ("Bip001 R UpperArm", "MhBone_010", "右腕", "upperarm_r", "UpperArm_R"))
    r_fa = _find_bone_by_candidates(bones, ("Bip001 R Forearm", "MhBone_011", "右ひじ", "lowerarm_r", "Forearm_R"))

    def _drop_deg(b0: Optional[str], b1: Optional[str]) -> Optional[float]:
        if not b0 or not b1:
            return None
        p0 = mw @ bones[b0].head_local
        p1 = mw @ bones[b1].head_local
        v = p1 - p0
        horiz = math.hypot(v.x, v.y)
        if horiz < 1e-6:
            return None
        return round(math.degrees(math.atan2(-v.z, horiz)), 2)

    l_deg = _drop_deg(l_ua, l_fa)
    r_deg = _drop_deg(r_ua, r_fa)
    asymmetry = round(abs(l_deg - r_deg), 2) if (l_deg is not None and r_deg is not None) else None

    return {
        "left_bones": [l_ua, l_fa],
        "right_bones": [r_ua, r_fa],
        "left_arm_drop_deg": l_deg,
        "right_arm_drop_deg": r_deg,
        "asymmetry_deg": asymmetry,
        "is_asymmetric": bool(asymmetry is not None and asymmetry > 10.0),
    }


def audit_mhw_readiness(
    armature: Optional[bpy.types.Object] = None,
    meshes: Optional[Sequence[bpy.types.Object]] = None,
    exclude_junk_from_counts: bool = False,
) -> Dict[str, Any]:
    """Run a comprehensive MHW: Iceborne ``.mod3`` pre-flight readiness audit.

    Returns a structured dict with ``status`` (``PASS`` / ``TODO`` / ``WARN`` / ``FAIL``; TODO means
    nothing is wrong, only later build steps are open), ``blockers``, ``todo``, ``warnings``, ``bone_audit``, ``skinning_audit``, ``mesh_audit``,
    and ``rig_traps``.
    """
    _ensure_object_mode()

    if armature is None:
        arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
        armature = max(arms, key=lambda a: len(a.data.bones)) if arms else None

    if meshes is None:
        all_scene_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    else:
        all_scene_meshes = [o for o in meshes if o is not None and o.type == "MESH"]

    junk_meshes = [o.name for o in all_scene_meshes if is_junk_mesh(o.name)]
    active_meshes = (
        [o for o in all_scene_meshes if o.name not in junk_meshes]
        if exclude_junk_from_counts
        else list(all_scene_meshes)
    )

    blockers: List[str] = []
    todo: List[str] = []  # normal after prep: later build steps take care of these
    warnings: List[str] = []

    # ------------------------------------------------------------------
    # 1. Mesh, Topology, UV, Custom Normal & Shape Key Audit
    # ------------------------------------------------------------------
    per_mesh: List[Dict[str, Any]] = []
    total_verts = 0
    total_tris = 0
    total_loose_verts = 0
    total_gt90 = 0
    total_loops = 0
    meshes_not_1_uv: List[Dict[str, Any]] = []
    multi_material_meshes: List[Dict[str, Any]] = []
    shape_key_meshes: List[Dict[str, Any]] = []
    meshes_over_65535_verts: List[str] = []

    for obj in active_meshes:
        me = obj.data
        nv = len(me.vertices)
        nt = sum(max(0, len(p.vertices) - 2) for p in me.polygons)
        total_verts += nv
        total_tris += nt

        bm = bmesh.new()
        bm.from_mesh(me)
        loose_v = sum(1 for v in bm.verts if len(v.link_edges) == 0)
        nm_edges = sum(1 for e in bm.edges if not e.is_manifold)
        multi_edges = sum(1 for e in bm.edges if len(e.link_faces) > 2)
        bm.free()
        total_loose_verts += loose_v

        # Custom split normals > 90 deg vs vertex normals (vectorized numpy)
        gt90 = 0
        n_loops = len(me.loops)
        total_loops += n_loops
        if n_loops > 0:
            try:
                cn_flat = np.empty(n_loops * 3, dtype=np.float32)
                me.corner_normals.foreach_get("vector", cn_flat)
                cn_arr = cn_flat.reshape((n_loops, 3))

                vn_flat = np.empty(nv * 3, dtype=np.float32)
                me.vertex_normals.foreach_get("vector", vn_flat)
                vn_arr = vn_flat.reshape((nv, 3))

                loop_vidx = np.empty(n_loops, dtype=np.int32)
                me.loops.foreach_get("vertex_index", loop_vidx)
                vn_per_loop = vn_arr[loop_vidx]

                dots = np.sum(cn_arr * vn_per_loop, axis=1)
                c_len = np.linalg.norm(cn_arr, axis=1)
                v_len = np.linalg.norm(vn_per_loop, axis=1)
                gt90 = int(np.sum((c_len > 1e-6) & (v_len > 1e-6) & (dots < 0.0)))
            except Exception:
                gt90 = 0
        total_gt90 += gt90

        uv_names = [uv.name for uv in me.uv_layers]
        uv_cnt = len(uv_names)
        if uv_cnt != 1:
            meshes_not_1_uv.append({"mesh": obj.name, "uv_count": uv_cnt, "uv_names": uv_names})

        mat_names = [m.name if m else "<None>" for m in me.materials]
        if len(mat_names) > 1:
            multi_material_meshes.append({"mesh": obj.name, "material_count": len(mat_names), "materials": mat_names})

        sk_cnt = (len(me.shape_keys.key_blocks) - 1) if (me.shape_keys and me.shape_keys.key_blocks) else 0
        if sk_cnt > 0:
            shape_key_meshes.append({"mesh": obj.name, "shape_key_count": sk_cnt})

        if nv > MHW_MAX_VERTS_PER_SUBMESH:
            meshes_over_65535_verts.append(obj.name)

        per_mesh.append({
            "name": obj.name,
            "verts": nv,
            "tris": nt,
            "uv_count": uv_cnt,
            "uv_names": uv_names,
            "loose_verts": loose_v,
            "non_manifold_edges": nm_edges,
            "multi_face_edges": multi_edges,
            "has_custom_normals": bool(getattr(me, "has_custom_normals", False)),
            "custom_normal_gt90": gt90,
            "custom_normal_gt90_pct": round((gt90 / n_loops) * 100.0, 4) if n_loops else 0.0,
            "shape_key_count": sk_cnt,
            "material_count": len(mat_names),
            "materials": mat_names,
        })

    gt90_pct = round((total_gt90 / total_loops) * 100.0, 4) if total_loops else 0.0

    # ------------------------------------------------------------------
    # 2. Bone & Skinning Audit
    # ------------------------------------------------------------------
    bone_names_set = {b.name for b in armature.data.bones} if armature else set()
    bone_vert_counts: Dict[str, int] = defaultdict(int)
    max_w_per_v = 0
    over_8 = 0
    over_4 = 0
    unnorm = 0
    zero_w = 0
    empty_vgs: List[str] = []
    missing_bone_vgs: List[str] = []

    for obj in active_meshes:
        vgn = {vg.index: vg.name for vg in obj.vertex_groups}
        used_in_obj = set()
        for v in obj.data.vertices:
            nz = [g for g in v.groups
                  if g.weight > 1e-5 and not vgn.get(g.group, "").startswith("MHW_PHYS_KIND_")]
            c = len(nz)
            if c > max_w_per_v:
                max_w_per_v = c
            if c > MHW_MAX_WEIGHTS_PER_VERT:
                over_8 += 1
            if c > 4:
                over_4 += 1
            if c == 0:
                zero_w += 1
            else:
                wsum = sum(g.weight for g in nz)
                if abs(wsum - 1.0) > 0.02:
                    unnorm += 1
                for g in nz:
                    nm = vgn.get(g.group)
                    if nm:
                        used_in_obj.add(nm)
                        if nm in bone_names_set:
                            bone_vert_counts[nm] += 1
        for vg in obj.vertex_groups:
            if vg.name.startswith("MHW_PHYS_KIND_"):
                continue  # temporary Phase-5 source physics kind tags, removed by Set Physics
            if vg.name not in used_in_obj:
                empty_vgs.append(f"{obj.name}:{vg.name}")
            if armature and vg.name not in bone_names_set:
                missing_bone_vgs.append(f"{obj.name}:{vg.name}")

    root_names = {b.name for b in armature.data.bones if b.parent is None or mhbone_id(b.name) == 0} if armature else set()
    root_weights: Dict[str, int] = {}
    stale_shells: List[str] = []
    for obj in active_meshes:
        ids = {vg.index for vg in obj.vertex_groups if vg.name in root_names}
        n = sum(1 for v in obj.data.vertices if any(g.group in ids and g.weight > 1e-5 for g in v.groups)) if ids else 0
        if n:
            root_weights[obj.name] = n
        if is_generated_shell(obj.name) and not shell_matches_source(obj):
            stale_shells.append(obj.name)

    total_bones = len(armature.data.bones) if armature else 0
    weighted_bones = len(bone_vert_counts)
    non_mhbone = sorted([b.name for b in armature.data.bones if not re.match(r"^MhBone_\d{3}$", b.name)]) if armature else []
    dup_001_bones = sorted([b.name for b in armature.data.bones if b.name.endswith(".001")]) if armature else []
    trailing_ws_bones = sorted([b.name for b in armature.data.bones if b.name != b.name.strip()]) if armature else []
    non_ascii_bones = sorted([b.name for b in armature.data.bones if not b.name.isascii()]) if armature else []
    unweighted_bones = sorted([b.name for b in armature.data.bones if bone_vert_counts.get(b.name, 0) == 0]) if armature else []

    # ------------------------------------------------------------------
    # 3. Pose & Miyabi-Class Rig Traps
    # ------------------------------------------------------------------
    arm_pose = _measure_arm_drop_angles(armature) if armature else {}
    zero_weight_main_limbs: List[Dict[str, Any]] = []
    breast_parented_cloth: List[Dict[str, str]] = []
    spine_parented_skirts: List[Dict[str, str]] = []
    physics_fork_roots: List[Dict[str, Any]] = []
    zero_length_spans: List[Dict[str, Any]] = []

    if armature:
        mw = armature.matrix_world
        for b in armature.data.bones:
            nl = b.name.lower()
            pn = b.parent.name if b.parent else ""
            pnl = pn.lower()
            vc = bone_vert_counts.get(b.name, 0)

            # Check 0-weight primary limb bones with weighted twist/adv/fix children
            if (
                any(k in nl for k in ("upperarm", "forearm", "calf", "thigh"))
                and not any(k in nl for k in ("twist", "twis", "adv", "fix"))
                and vc == 0
            ):
                weighted_ch = [c.name for c in b.children if bone_vert_counts.get(c.name, 0) > 0]
                if weighted_ch:
                    zero_weight_main_limbs.append({"bone": b.name, "weighted_children": weighted_ch})

            # Breast-parented cloth chains (e.g. MaJia1_01 under Chest_R)
            if any(k in nl for k in CLOTH_CHAIN_PATTERNS) and any(k in pnl for k in BREAST_BONE_PATTERNS):
                breast_parented_cloth.append({"bone": b.name, "parent": pn})

            # Spine-parented skirt chains (e.g. Skirt1_01 under Bip001 Spine)
            if any(nl.startswith(k) for k in SKIRT_CHAIN_PATTERNS) and any(k in pnl for k in SPINE_BONE_PATTERNS):
                spine_parented_skirts.append({"bone": b.name, "parent": pn})

            # Physics fork roots (physics bone with >=2 physics children)
            if _is_physics_bone_name(b.name) or any(k in nl for k in ("sleeve", "bone015")):
                phys_ch = [c.name for c in b.children if _is_physics_bone_name(c.name)]
                if len(phys_ch) >= 2:
                    physics_fork_roots.append({"bone": b.name, "physics_children": phys_ch})

            # Coincident zero-length parent span on weighted bones
            if b.parent and vc > 0:
                span_mm = ((mw @ b.head_local) - (mw @ b.parent.head_local)).length * 1000.0
                if span_mm <= 0.5:
                    zero_length_spans.append({
                        "bone": b.name,
                        "parent": pn,
                        "span_mm": round(span_mm, 3),
                        "weighted_verts": vc,
                    })

    # ------------------------------------------------------------------
    # 4. Classify Hard Blockers vs Warnings
    # ------------------------------------------------------------------
    if total_bones > MHW_MAX_BONES_PER_MOD3:
        blockers.append(f"Bone count {total_bones} exceeds the 255 bones one piece can hold: split it over armor pieces.")
    if len(non_mhbone) > 0:
        todo.append(f"Move the weights to the hunter skeleton: {len(non_mhbone)} bone(s) are not named MhBone_NNN yet.")
    if over_8 > 0:
        blockers.append(f"{over_8} vertex/vertices exceed MHW 8-weight limit (max={max_w_per_v}).")
    if total_loose_verts > 0:
        blockers.append(f"{total_loose_verts} loose vertex/vertices found (rejected by MOD3 pre-export check).")
    if meshes_over_65535_verts:
        blockers.append(f"Submesh(es) exceed 65,535-vertex MOD3 cap: {meshes_over_65535_verts}.")
    if any(m["uv_count"] == 0 for m in meshes_not_1_uv):
        zero_uv = [m["mesh"] for m in meshes_not_1_uv if m["uv_count"] == 0]
        blockers.append(f"Mesh(es) have 0 UV maps: {zero_uv}.")
    if junk_meshes:
        blockers.append(f"{len(junk_meshes)} leftover junk/stencil/prop mesh(es) present: {junk_meshes}.")
    if multi_material_meshes:
        todo.append(f"Split {len(multi_material_meshes)} mesh(es) with several materials into one material each: {[m['mesh'] for m in multi_material_meshes]}.")

    if any(m["uv_count"] > 1 for m in meshes_not_1_uv):
        extra_uv = [f"{m['mesh']}({m['uv_count']})" for m in meshes_not_1_uv if m["uv_count"] > 1]
        warnings.append(f"Meshes with >1 UV map (strip to UV0): {', '.join(extra_uv)}.")
    if shape_key_meshes:
        todo.append(f"Turn the face shapes of {[m['mesh'] for m in shape_key_meshes]} into face bones, then clear the shape keys.")
    if unnorm > 0:
        warnings.append(f"{unnorm} vertex/vertices have unnormalized weights (|sum-1| > 0.02).")
    if empty_vgs:
        todo.append(f"Remove {len(empty_vgs)} empty vertex group(s).")
    if dup_001_bones:
        warnings.append(f"{len(dup_001_bones)} duplicate '.001' bone(s) found: {dup_001_bones}.")
    if trailing_ws_bones:
        warnings.append(f"{len(trailing_ws_bones)} bone(s) have trailing/leading whitespace: {trailing_ws_bones}.")
    if total_gt90 > 0:
        warnings.append(f"{total_gt90} loop corner normal(s) ({gt90_pct}%) diverge >90° from vertex normals.")
    if arm_pose.get("is_asymmetric"):
        warnings.append(
            f"Asymmetric arm rest pose: L={arm_pose['left_arm_drop_deg']}° vs R={arm_pose['right_arm_drop_deg']}° "
            f"(Δ={arm_pose['asymmetry_deg']}°); raise only the A-pose arm to T-pose."
        )
    if zero_weight_main_limbs:
        warnings.append(
            f"{len(zero_weight_main_limbs)} primary limb bone(s) have 0 direct weights (fold Twist/Adv/fix children): "
            f"{[x['bone'] for x in zero_weight_main_limbs]}."
        )
    if breast_parented_cloth:
        warnings.append(f"Breast-parented cloth chain(s): {breast_parented_cloth}.")
    if spine_parented_skirts:
        warnings.append(f"{len(spine_parented_skirts)} skirt chain(s) parented under Spine instead of Pelvis.")
    if physics_fork_roots:
        warnings.append(f"{len(physics_fork_roots)} physics fork root(s) need splitting for linear CTC chains: {[x['bone'] for x in physics_fork_roots]}.")
    if zero_length_spans:
        warnings.append(f"{len(zero_length_spans)} weighted bone(s) have <=0.5 mm parent span: {[x['bone'] for x in zero_length_spans]}.")

    if zero_w > 0:
        blockers.append(f"{zero_w} vertex/vertices follow no bone at all.")
    if root_weights:
        warnings.append(
            "Vertices tied to the root bone (they can stay behind when an animation moves the root): "
            + ", ".join(f"{n} on {m}" for m, n in root_weights.items()) + "."
        )
    if stale_shells:
        warnings.append(f"Outline/lining no longer matches its mesh, run Sync or rebuild: {stale_shells}.")

    status = "FAIL" if blockers else ("WARN" if warnings else ("TODO" if todo else "PASS"))

    return {
        "status": status,
        "blockers_count": len(blockers),
        "warnings_count": len(warnings),
        "todo_count": len(todo),
        "blockers": blockers,
        "todo": todo,
        "warnings": warnings,
        "bone_audit": {
            "armature_name": armature.name if armature else None,
            "total_bones": total_bones,
            "weighted_bones": weighted_bones,
            "exceeds_255_cap": total_bones > MHW_MAX_BONES_PER_MOD3,
            "non_mhbone_count": len(non_mhbone),
            "non_mhbone_sample": non_mhbone[:15],
            "duplicate_001_bones": dup_001_bones,
            "trailing_whitespace_bones": trailing_ws_bones,
            "non_ascii_bones_count": len(non_ascii_bones),
            "unweighted_bones_count": len(unweighted_bones),
        },
        "skinning_audit": {
            "max_weights_per_vertex": max_w_per_v,
            "verts_over_8_weights": over_8,
            "verts_over_4_weights": over_4,
            "unnormalized_weight_verts": unnorm,
            "unweighted_verts": zero_w,
            "empty_vertex_groups_count": len(empty_vgs),
            "empty_vertex_groups_sample": empty_vgs[:15],
            "root_bone_verts": root_weights,
            "missing_bone_vgroups_count": len(missing_bone_vgs),
            "missing_bone_vgroups_sample": missing_bone_vgs[:15],
        },
        "mesh_audit": {
            "mesh_count": len(active_meshes),
            "total_vertices": total_verts,
            "total_triangles": total_tris,
            "total_loose_vertices": total_loose_verts,
            "total_custom_normal_gt90": total_gt90,
            "custom_normal_gt90_pct": gt90_pct,
            "meshes_not_1_uv": meshes_not_1_uv,
            "multi_material_meshes": multi_material_meshes,
            "shape_key_meshes": shape_key_meshes,
            "meshes_over_65535_verts": meshes_over_65535_verts,
            "leftover_junk_meshes": junk_meshes,
            "per_mesh": per_mesh,
        },
        "rig_traps": {
            "arm_pose": arm_pose,
            "zero_weight_main_limb_bones": zero_weight_main_limbs,
            "breast_parented_cloth_chains": breast_parented_cloth,
            "spine_parented_skirt_chains": spine_parented_skirts,
            "physics_fork_roots": physics_fork_roots,
            "zero_length_parent_spans": zero_length_spans,
        },
    }


def format_audit_report(audit: Dict[str, Any]) -> str:
    """Format an ``audit_mhw_readiness`` dict as a concise human-readable report."""
    ba = audit["bone_audit"]
    sa = audit["skinning_audit"]
    ma = audit["mesh_audit"]
    rt = audit["rig_traps"]
    ap = rt.get("arm_pose") or {}

    lines = [
        f"=== MHW: Iceborne Readiness Audit: {audit['status']} ===",
        f"Armature: {ba['armature_name']} | Bones: {ba['total_bones']} ({ba['weighted_bones']} weighted, cap=255) | Non-MhBone: {ba['non_mhbone_count']}",
        f"Meshes: {ma['mesh_count']} | Verts: {ma['total_vertices']:,} | Tris: {ma['total_triangles']:,} | Loose verts: {ma['total_loose_vertices']} | Split normals >90°: {ma['total_custom_normal_gt90']} ({ma['custom_normal_gt90_pct']}%)",
        f"Skinning: max {sa['max_weights_per_vertex']} w/v (>8: {sa['verts_over_8_weights']}, >4: {sa['verts_over_4_weights']}) | Unnormalized: {sa['unnormalized_weight_verts']} | Empty VGs: {sa['empty_vertex_groups_count']}",
        f"Arm Pose: L={ap.get('left_arm_drop_deg')}° vs R={ap.get('right_arm_drop_deg')}° (asymmetric={ap.get('is_asymmetric')})",
        f"Rig Traps: 0-weight limbs={len(rt['zero_weight_main_limb_bones'])}, breast-cloth={len(rt['breast_parented_cloth_chains'])}, spine-skirts={len(rt['spine_parented_skirt_chains'])}, fork-roots={len(rt['physics_fork_roots'])}, dup-.001={len(ba['duplicate_001_bones'])}",
    ]
    if audit["blockers"]:
        lines.append(f"\nBLOCKERS ({len(audit['blockers'])}):")
        for b in audit["blockers"]:
            lines.append(f"  [FAIL] {b}")
    if audit["todo"]:
        lines.append(f"\nSTILL TO DO BEFORE EXPORT ({len(audit['todo'])}):")
        for t in audit["todo"]:
            lines.append(f"  [TODO] {t}")
    if audit["warnings"]:
        lines.append(f"\nWARNINGS ({len(audit['warnings'])}):")
        for w in audit["warnings"]:
            lines.append(f"  [WARN] {w}")
    return "\n".join(lines)
