"""MHW: Iceborne single-sheet (_Cull=0) cloth self-liner.

Duplicates open single-sided coat/cape/skirt panels that rely on Unity _Cull=0.0,
reverses triangle winding, offsets +0.5 mm inward along reversed normals, preserves
100% skin weights, and assigns a plain matte inner-lining material (no mirrored logos).
"""

import re
import bpy
import bmesh
from mathutils.bvhtree import BVHTree


COAT_BONE_PREFIXES = (
    "majia",
    "furisode",
    "bn_sleeve",
    "cape",
    "coat",
    "cloak",
    "haori",
    "jacket",
    "sleeve",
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


def _extract_floats_from_json(data):
    if not isinstance(data, dict):
        return {}
    saved = data.get("m_SavedProperties")
    if isinstance(saved, dict):
        raw = saved.get("m_Floats")
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, list):
            return {
                e.get("Key", e.get("first")): e.get("Value", e.get("second"))
                for e in raw
                if isinstance(e, dict) and e.get("Key", e.get("first"))
            }
    if isinstance(data.get("floats"), dict):
        return data["floats"]
    return {}


def find_double_sided_material_keys(source_dir):
    """Return set of normalized material keys declared with _Cull == 0.0 in Unity JSONs."""
    keys = set()
    if not source_dir:
        return keys
    try:
        from setup_wizard.utils.zzz_material_json import load_zzz_material_jsons
        mat_jsons = load_zzz_material_jsons(source_dir)
    except Exception:
        return keys

    for mkey, data in mat_jsons.items():
        floats = _extract_floats_from_json(data)
        cull = floats.get("_Cull")
        if cull is not None:
            try:
                if abs(float(cull)) < 1e-4:
                    norm = re.sub(r"\.\d+$", "", mkey.lower().replace("mat_", "").replace("_ui", "")).strip(" _-")
                    keys.add(norm)
            except (TypeError, ValueError):
                pass
    return keys


def _mat_matches_double_sided(mat_name, ds_keys):
    if not mat_name:
        return False
    low = mat_name.lower()
    if any(k in low for k in ("face", "eye", "brow", "hair", "shadow", "outline", "weapon", "lining")):
        return False
    norm = re.sub(r"\.\d+$", "", low.replace("mat_", "").replace("_ui", "").replace("zzz", "").replace("kythera", "")).strip(" _-")
    if ds_keys:
        return any(k in norm or norm in k for k in ds_keys)
    # Fallback heuristic when no JSONs exist
    return any(k in norm for k in ("body_2", "body2", "coat", "dress", "cape", "cloak"))


def _get_or_create_plain_lining_material(name="MHW_Cloth_InnerLining", color=(0.06, 0.16, 0.19, 1.0)):
    """Create a plain matte dark-teal inner-lining material (zero mirrored outer decals)."""
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.use_backface_culling = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = 0.92
    bsdf.inputs["Metallic"].default_value = 0.0
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _has_existing_opposite_winding(mesh, face_indices, max_dist=0.0025):
    """Check if candidate faces already have an opposite-winding twin within max_dist (prevents double-lining)."""
    if not face_indices:
        return False
    verts = [v.co.copy() for v in mesh.vertices]
    polys = [tuple(p.vertices) for p in mesh.polygons]
    bvh = BVHTree.FromPolygons(verts, polys)
    opposite_hits = 0
    checked = 0
    step = max(1, len(face_indices) // 200)
    for fi in face_indices[::step]:
        p = mesh.polygons[fi]
        n = p.normal
        if n.length < 1e-6:
            continue
        checked += 1
        # Raycast slightly behind the face along -normal
        origin = p.center - n * 0.0001
        hit, hit_n, hit_idx, dist = bvh.ray_cast(origin, -n, max_dist)
        if hit is not None and hit_idx != fi and hit_n.dot(n) < -0.5:
            opposite_hits += 1
    return checked > 0 and (opposite_hits / checked) > 0.65


def self_line_double_sided_cloth(source_dir="", meshes=None, inset_mm=0.5, lining_color=(0.06, 0.16, 0.19, 1.0)):
    """Build single-sided inner linings for _Cull=0 open cloth panels, preserving 100% skin weights.

    Returns dict with created lining object names, triangle counts, and weight preservation stats.
    """
    _ensure_object_mode()
    if meshes is None:
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]

    ds_keys = find_double_sided_material_keys(source_dir)
    lining_mat = _get_or_create_plain_lining_material("MHW_Cloth_InnerLining", color=lining_color)
    inset_m = float(inset_mm) * 0.001

    created = []
    total_tris = 0

    for obj in list(meshes):
        if obj.type != "MESH" or not obj.data:
            continue
        if obj.name.endswith("_InnerLining") or obj.name.startswith("MHW_Outline_"):
            continue
        o_low = obj.name.lower()
        if any(k in o_low for k in ("hair", "face", "eye", "brow", "weapon", "pet", "body_1", "body1")):
            continue
        # Remove any stale lining from a previous run to keep idempotent
        stale = bpy.data.objects.get(f"{obj.name}_InnerLining")
        if stale is not None:
            me_old = stale.data
            bpy.data.objects.remove(stale, do_unlink=True)
            if me_old and me_old.users == 0:
                bpy.data.meshes.remove(me_old)

        matching_slot_idxs = {
            i for i, slot in enumerate(obj.material_slots)
            if slot.material and _mat_matches_double_sided(slot.material.name, ds_keys)
        }
        if not matching_slot_idxs:
            continue

        # Select open cloth/coat polygons weighted to coat/sleeve/cape bones (never duplicate closed shirt torso)
        coat_gids = {
            vg.index for vg in obj.vertex_groups
            if any(vg.name.lower().startswith(pref) for pref in COAT_BONE_PREFIXES)
        }
        if not coat_gids:
            continue
        me = obj.data
        orig_verts = me.vertices
        candidate_face_idxs = []
        for p in me.polygons:
            if p.material_index not in matching_slot_idxs:
                continue
            has_cloth_w = any(
                g.group in coat_gids and g.weight > 0.1
                for vi in p.vertices
                for g in orig_verts[vi].groups
            )
            if has_cloth_w:
                candidate_face_idxs.append(p.index)

        if not candidate_face_idxs:
            continue
        if _has_existing_opposite_winding(me, candidate_face_idxs):
            continue

        # Duplicate object so vertex groups, Armature modifier, parent, and UVs are inherited 100%
        lining = obj.copy()
        lining.data = obj.data.copy()
        lining.name = f"{obj.name}_InnerLining"
        for col in obj.users_collection:
            col.objects.link(lining)

        # Strip non-Armature modifiers on lining copy
        for mod in list(lining.modifiers):
            if mod.type != "ARMATURE":
                lining.modifiers.remove(mod)

        # Delete non-candidate faces, reverse winding, and inset along reversed normal
        keep_set = set(candidate_face_idxs)
        bm = bmesh.new()
        bm.from_mesh(lining.data)
        bm.faces.ensure_lookup_table()
        del_faces = [f for f in bm.faces if f.index not in keep_set]
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.normal_update()
        for v in bm.verts:
            if v.normal.length > 1e-6:
                v.co += v.normal * inset_m
        bm.to_mesh(lining.data)
        bm.free()

        # Assign plain matte inner lining material and clean 1-UV layout
        lining.data.materials.clear()
        lining.data.materials.append(lining_mat)
        uvs = lining.data.uv_layers
        if len(uvs) > 1:
            for uv in list(uvs)[1:]:
                uvs.remove(uv)
        if len(uvs) == 1:
            uvs[0].name = "UV0"

        # Verify weight preservation
        nv = len(lining.data.vertices)
        nt = sum(max(0, len(p.vertices) - 2) for p in lining.data.polygons)
        weighted_v = sum(1 for v in lining.data.vertices if any(g.weight > 1e-5 for g in v.groups))
        lining.data.update()

        created.append({
            "source_mesh": obj.name,
            "lining_mesh": lining.name,
            "vertices": nv,
            "triangles": nt,
            "weighted_vertices": weighted_v,
            "weight_preservation_pct": round(weighted_v / nv * 100.0, 2) if nv else 0.0,
        })
        total_tris += nt

    return {
        "double_sided_json_keys": sorted(ds_keys),
        "created_linings": created,
        "total_lining_triangles": total_tris,
    }
