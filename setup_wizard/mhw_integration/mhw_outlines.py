"""MHW: Iceborne Exact Metric Inverted-Hull Cel-Outline Builder.

Implements the verified MHW cel-shading outline algorithm from
``skills/skills/mhw-textures-paint/reference/outlines-cel-shading.md`` (§1-§5):
- Smooth position-welded normals on a 0.05 mm quantization grid with a -0.25 dot guard
  so UV seams never crack and opposing thin cloth flaps never cancel out.
- Exact per-surface metric extrusion in meters (zero arbitrary GN magic scaling):
  - Cloth & garments:        1.85 mm (configurable 1.8-1.9 mm)
  - Hair & rigid headgear:   1.85 mm (configurable 1.8-1.9 mm)
  - Skin (limbs/torso/neck): 1.50 mm
  - Face / jawline contour:  1.30 mm
  - Fingers (weight > 0.25): 1.00 mm
  Shared boundary vertices at the same 3D position average their thicknesses cleanly.
- Mandatory face exclusions: upstream ``create_face_outline_mask`` + blink-morph (>0.15 mm)
  + eye-socket proximity (<3.2 cm, forward-facing) + frontal nose/mouth box + mouth interior.
- Flipped winding (``flip_normals``), backface culling ON, ``Mod3_Mesh_ShadowFlag = 17``,
  100% skin weight preservation (<= 8 weights/vert), 1 clean UV map (``UV0``), 0 loose verts.
"""

from collections import defaultdict
import math
import re
import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from .mhw_names import LINING_SUFFIX, OUTLINE_PREFIX, has_word, is_finger_bone, is_generated_shell, is_junk_mesh, mhbone_id
from .mhw_parts import SEE_THROUGH_ATTR, see_through_faces

PARENT_VERT_ATTR_NAME = "mhw_parent_vert_idx"

# Default calibrated MHW per-surface thicknesses in millimeters (outlines-cel-shading.md §3)
DEFAULT_THICKNESS_MM = {
    "cloth": 1.85,
    "hair": 1.85,
    "skin": 1.50,
    "face": 1.30,
    "fingers": 1.00,
}

# Quantization grid: 1 / 0.00005 m = 20000 steps per meter (0.05 mm grid)
POS_QUANT_SCALE = 20000.0

# A shell vertex never sits further than this from the vertex it was made from (5 mm slider maximum)
SHELL_MAX_OFFSET_M = 0.0055

HAIR_KEYWORDS = (
    "hair",
    "hairpin",
    "ear",
    "hat",
    "headgear",
    "crown",
    "horn",
    "ahoge",
)

CLOTH_MAT_OR_OBJ_KEYWORDS = (
    "cloth",
    "coat",
    "dress",
    "skirt",
    "jacket",
    "cape",
    "sleeve",
    "shirt",
    "pants",
    "shoe",
    "boot",
    "armor",
    "armour",
    "garment",
    "outfit",
    "body_2",
    "body2",
    "body_3",
    "body3",
    "map2",
)

CLOTH_PHYSICS_BONE_KEYWORDS = (
    "furisode",
    "majia",
    "skirt",
    "sleeve",
    "coat",
    "cape",
    "cloth",
    "dress",
    "ribbon",
    "sash",
    "tassel",
    "haori",
    "cloak",
    "scarf",
    "apron",
    "belt",
)

SKIN_BONE_KEYWORDS = (
    "upperarm",
    "forearm",
    "lowerarm",
    "scapula",
    "shoulder",
    "ankle",
    "uparmtwist",
    "foretwist",
    "hand",
    "wrist",
    "elbow",
    "clavicle",
    "thigh",
    "calf",
    "knee",
    "foot",
    "toe",
    "neck",
    "spine",
    "pelvis",
    "chest",
    "hip",
)

EXCLUDED_ALPHA_CARD_KEYWORDS = (
    "flyaway",
    "alpha_card",
    "alphacard",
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


def _get_or_create_outline_material(mat_name, ink_color=(0.03, 0.03, 0.04, 1.0)):
    """Create matte dark-ink single-sided outline material (backface culling ON)."""
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    mat.use_backface_culling = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = ink_color
    bsdf.inputs["Roughness"].default_value = 0.98
    bsdf.inputs["Metallic"].default_value = 0.0
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _find_armature(obj):
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            return mod.object
    if obj.parent and obj.parent.type == "ARMATURE":
        return obj.parent
    return next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)


def _is_hair_name(name):
    return "hair" in (name or "").lower() or has_word(name, HAIR_KEYWORDS)


def _is_cloth_physics_bone(bone_name):
    low = bone_name.lower()
    if low.startswith("bip001") or mhbone_id(bone_name) is not None:
        return False
    if re.search(r"(?:^|[^a-z])(?:pds|ld|q)_", low):  # HJT cloth chain prefixes
        return True
    return any(k in low for k in CLOTH_PHYSICS_BONE_KEYWORDS)


def _is_skin_bone(bone_name):
    num = mhbone_id(bone_name)
    if num is not None:
        return 1 <= num <= 69 and not is_finger_bone(bone_name)
    return any(k in bone_name.lower() for k in SKIN_BONE_KEYWORDS)


def remove_mesh_object(obj):
    me = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if me and me.users == 0:
        bpy.data.meshes.remove(me)


def remember_source(shell, source):
    """Note which mesh a shell was built from, so weight sync can tell when that mesh changed."""
    shell["mhw_shell_source_mesh"] = source.name
    shell["mhw_shell_source_verts"] = len(source.data.vertices)


def compute_smooth_welded_normals(me, excluded_mat_indices=None, only_faces=None):
    """Compute position-welded smooth vertex normals on a 0.05 mm grid with -0.25 dot guard.

    Follows ``outlines-cel-shading.md`` §2 exactly so UV seams never crack and opposing sides
    of thin double-sided cloth flaps do not cancel out to zero. ``only_faces`` limits it to those faces.
    """
    excluded_mat_indices = excluded_mat_indices or set()
    nv = len(me.vertices)
    v_local_n = [Vector((0.0, 0.0, 0.0)) for _ in range(nv)]
    pos_face_normals = defaultdict(list)

    pos_keys = [
        (
            round(v.co.x * POS_QUANT_SCALE),
            round(v.co.y * POS_QUANT_SCALE),
            round(v.co.z * POS_QUANT_SCALE),
        )
        for v in me.vertices
    ]

    for poly in me.polygons:
        if poly.material_index in excluded_mat_indices or (only_faces is not None and poly.index not in only_faces):
            continue
        area = max(float(poly.area), 1e-8)
        wn = poly.normal * area
        for vi in poly.vertices:
            v_local_n[vi] += wn
            pos_face_normals[pos_keys[vi]].append(wn)

    smooth_n = []
    for vi in range(nv):
        ln = v_local_n[vi]
        if ln.length > 1e-10:
            ln_unit = ln.normalized()
        else:
            vn = me.vertices[vi].normal
            ln_unit = vn.normalized() if vn.length > 1e-10 else Vector((0.0, 0.0, 1.0))

        acc = Vector((0.0, 0.0, 0.0))
        for wn in pos_face_normals.get(pos_keys[vi], ()):
            if wn.length > 1e-12 and wn.normalized().dot(ln_unit) > -0.25:
                acc += wn
        if acc.length > 1e-10:
            smooth_n.append(acc.normalized())
        else:
            smooth_n.append(ln_unit)

    return smooth_n, pos_keys


def _classify_vertex_zones(obj, thicknesses_mm, is_face=False):
    """Classify each vertex into {face, fingers, hair, cloth, skin} and compute exact thickness (m).

    Shared 3D positions (0.05 mm grid) average thicknesses across boundary vertices so transitions
    stay smooth with zero seam cracks.
    """
    me = obj.data
    nv = len(me.vertices)
    obj_low = obj.name.lower()
    mat_names = [(m.name if m else "") for m in me.materials]

    # Map each vertex to its primary material name (from first polygon referencing it)
    v_mat_name = [""] * nv
    for poly in me.polygons:
        mname = mat_names[poly.material_index] if poly.material_index < len(mat_names) else ""
        for vi in poly.vertices:
            if not v_mat_name[vi]:
                v_mat_name[vi] = mname

    vg_names = {vg.index: vg.name for vg in obj.vertex_groups}
    finger_vgs = {idx for idx, nm in vg_names.items() if is_finger_bone(nm)}
    cloth_vgs = {idx for idx, nm in vg_names.items() if _is_cloth_physics_bone(nm)}
    skin_vgs = {idx for idx, nm in vg_names.items() if _is_skin_bone(nm)}

    obj_is_hair = _is_hair_name(obj.name)
    obj_is_cloth = any(k in obj_low for k in CLOTH_MAT_OR_OBJ_KEYWORDS)
    obj_is_skin = ("skin" in obj_low or "body" in obj_low or "limb" in obj_low) and not obj_is_cloth

    zones = []
    raw_thick_mm = []

    for vi, v in enumerate(me.vertices):
        mlow = v_mat_name[vi].lower()

        if is_face or ("face" in mlow and "shadow" not in mlow):
            zone = "face"
        else:
            finger_w = sum(g.weight for g in v.groups if g.group in finger_vgs)
            if finger_w > 0.25:
                zone = "fingers"
            elif obj_is_hair or _is_hair_name(v_mat_name[vi]):
                zone = "hair"
            else:
                cloth_w = sum(g.weight for g in v.groups if g.group in cloth_vgs)
                if obj_is_cloth or any(k in mlow for k in CLOTH_MAT_OR_OBJ_KEYWORDS) or cloth_w > 0.25:
                    zone = "cloth"
                else:
                    skin_w = sum(g.weight for g in v.groups if g.group in skin_vgs)
                    if obj_is_skin or "skin" in mlow or skin_w > 0.25:
                        zone = "skin"
                    else:
                        zone = "cloth"

        zones.append(zone)
        raw_thick_mm.append(float(thicknesses_mm[zone]))

    return zones, raw_thick_mm


_BLINK_KEYS = re.compile(r"blink|clos|wink|biyan|eyesclo|まばたき|ウィンク|半闭|闭眼|^(?:jt)?eye\d+$", re.I)
_MOUTH_KEYS = re.compile(r"^m_|mouth|lip|jaw", re.I)  # "M_Close" closes the mouth, not the eyes
_EYE_MATERIAL = re.compile(r"eye(?!brow|_?lash|_?shadow|_?mask)|iris|pupil", re.I)
_FACE_DETAIL = re.compile(r"eye|iris|pupil|brow|lash|teeth|tooth|tongue|mouth|highlight|gaogaung|gaoguang", re.I)


def is_face_detail_mesh(obj):
    """Eyes, brows, lashes and mouth parts that come as their own mesh: they never get an outline."""
    low = obj.name.lower()
    return "face" not in low and has_word(obj.name, (
        "eye", "eyebrow", "brow", "eyelash", "lash", "iris", "pupil", "eyeball", "eyewhite", "eyelid", "shape",
        "teeth", "tooth", "tongue", "mouth"))


def _eye_centers(face_obj, arm):
    """Middle of each eye in the space of ``face_obj``: from the eye bones, or from the eye picture's faces."""
    inv = face_obj.matrix_world.inverted()
    exact, loose = [], []
    for b in arm.data.bones if arm is not None else ():
        bl = b.name.lower()
        if bl in ("eye_l", "eye_r", "l_eye", "r_eye", "bip001_eye_l", "bip001_eye_r"):
            exact.append(b)
        elif "eye" in bl and not any(k in bl for k in ("brow", "lid", "lash", "shadow", "target", "ctrl")):
            loose.append(b)
    if exact:
        # Every eye bone counts, also the ones with longer names beside Eye_L and Eye_R
        return [inv @ (arm.matrix_world @ b.head_local) for b in exact + loose]
    sides = {1: [], -1: []}
    for o in bpy.context.scene.objects:
        if o.type != "MESH" or is_generated_shell(o.name):
            continue
        slots = {i for i, m in enumerate(o.data.materials) if m and _EYE_MATERIAL.search(m.name)}
        for p in o.data.polygons if slots else ():
            if p.material_index in slots:
                c = inv @ (o.matrix_world @ p.center)
                sides[1 if c.x > 0 else -1].append(c)
    if all(sides.values()):
        return [sum(cs, Vector()) / len(cs) for cs in sides.values()]
    return [inv @ (arm.matrix_world @ b.head_local) for b in loose]


_RAYS = [Vector((math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e)))
         for e in (-1.2, -0.7, -0.2, 0.2, 0.7, 1.2) for a in (k * math.pi / 6 for k in range(12))]


def _is_enclosed(face_tree, co):
    """True when no ray from this point gets out of the face, so the point is inside the closed mouth."""
    return all(face_tree.ray_cast(co + d * 0.0008, d, 1.0)[0] is not None for d in _RAYS)


def _collect_face_excluded_vertices(face_obj, smooth_n, blink_threshold_m=0.00015):
    """Identify face vertices excluded from outline shells per ``outlines-cel-shading.md`` §4A.

    Combines:
    1. Upstream ``create_face_outline_mask`` (eyes, brows, teeth, mouth materials & openings).
    2. Blink / eyelid shape-key vertices (``|delta| > 0.15 mm``).
    3. Eye-socket proximity (< 3.2 cm from Eye_L/Eye_R and forward-facing ``smooth_n.y < -0.15``).
    4. Frontal nose & mouth box (``|x| < 3.0 cm``, ``eye_z-6.0 cm < z < eye_z+0.8 cm``,
       ``y < eye_y+1.5 cm``, ``smooth_n.y < -0.30``).
    5. Mouth interior / teeth / tongue / eye weighted vertices (> 0.25) and enclosed jaw-open morphs (> 2 mm).
    """
    me = face_obj.data
    excluded = set()
    stats = {
        "mask_excluded": 0,
        "blink_excluded": 0,
        "eye_socket_excluded": 0,
        "nose_mouth_excluded": 0,
        "mouth_interior_excluded": 0,
    }

    # 1. Upstream create_face_outline_mask (produces 'outline_mask' color attribute)
    try:
        from setup_wizard.services.zzz_outline_mask_service import create_face_outline_mask
        create_face_outline_mask(face_obj, configure_modifier=False, attribute_name="outline_mask")
    except Exception as exc:
        print(f"[MHW Outlines] Notice in create_face_outline_mask: {exc}")

    col_attr = (
        me.color_attributes.get("outline_mask")
        or me.color_attributes.get("FaceOutlineMask")
        or me.color_attributes.active_color
    )
    if col_attr is not None:
        if col_attr.domain == "POINT":
            for vi, item in enumerate(col_attr.data):
                if item.color[0] < 0.5:
                    excluded.add(vi)
                    stats["mask_excluded"] += 1
        elif col_attr.domain == "CORNER":
            seen_masked = set()
            for loop in me.loops:
                if col_attr.data[loop.index].color[0] < 0.5:
                    seen_masked.add(loop.vertex_index)
            excluded.update(seen_masked)
            stats["mask_excluded"] = len(seen_masked)

    # 2. Blink / eyelid shape-key morph vertices (> 0.15 mm)
    blink_verts = set()
    jaw_verts = set()
    if me.shape_keys and me.shape_keys.key_blocks:
        basis = me.shape_keys.key_blocks[0]
        blink_keys = [
            kb for kb in me.shape_keys.key_blocks[1:]
            if _BLINK_KEYS.search(kb.name) and not _MOUTH_KEYS.search(kb.name)
        ]
        for kb in blink_keys:
            for vi, (p, b) in enumerate(zip(kb.data, basis.data)):
                if (p.co - b.co).length > blink_threshold_m:
                    blink_verts.add(vi)

        jaw_keys = [
            kb for kb in me.shape_keys.key_blocks[1:]
            if any(k in kb.name.lower() for k in ("mouth", "jaw", "open", "aa", "あ", "口", "smile", "grin"))
        ]
        for kb in jaw_keys:
            for vi, (p, b) in enumerate(zip(kb.data, basis.data)):
                if (p.co - b.co).length > 0.002:
                    jaw_verts.add(vi)

    excluded.update(blink_verts)
    stats["blink_excluded"] = len(blink_verts)

    # Eyes, brows, lashes, teeth and highlights with a material of their own
    detail_slots = {i for i, m in enumerate(me.materials) if m and _FACE_DETAIL.search(m.name)}
    for p in me.polygons if detail_slots else ():
        if p.material_index in detail_slots:
            excluded.update(p.vertices)

    eye_centers = _eye_centers(face_obj, _find_armature(face_obj))
    if eye_centers:
        eye_y = sum(c.y for c in eye_centers) / len(eye_centers)
        eye_z = sum(c.z for c in eye_centers) / len(eye_centers)

        # 3. Eye-socket proximity (< 3.2 cm & forward-facing)
        for vi, v in enumerate(me.vertices):
            sn = smooth_n[vi]
            if sn.y < -0.15 and any((v.co - ec).length < 0.032 for ec in eye_centers):
                if vi not in excluded:
                    stats["eye_socket_excluded"] += 1
                excluded.add(vi)

        # 4. Frontal nose & mouth zone
        for vi, v in enumerate(me.vertices):
            sn = smooth_n[vi]
            if (
                abs(v.co.x) < 0.030
                and (eye_z - 0.060) < v.co.z < (eye_z + 0.008)
                and v.co.y < (eye_y + 0.015)
                and sn.y < -0.30
            ):
                if vi not in excluded:
                    stats["nose_mouth_excluded"] += 1
                excluded.add(vi)

        # 5b. Jaw-open morph vertices inside mouth box. A wide jaw also moves the chin: that keeps its line
        face_tree = BVHTree.FromPolygons([v.co for v in me.vertices], [p.vertices for p in me.polygons])
        for vi in jaw_verts:
            v = me.vertices[vi]
            if (
                abs(v.co.x) < 0.032
                and (eye_z - 0.068) < v.co.z < (eye_z - 0.015)
                and v.co.y > (eye_y - 0.035)
                and _is_enclosed(face_tree, v.co)
            ):
                if vi not in excluded:
                    stats["mouth_interior_excluded"] += 1
                excluded.add(vi)

    # 5a. Mouth interior / teeth / tongue / eye weighted vertices (> 0.25)
    interior_vgs = {
        vg.index for vg in face_obj.vertex_groups
        if any(k in vg.name.lower() for k in ("teeth", "tooth", "tongue", "eye_l", "eye_r", "l_eye", "r_eye", "mouth_"))
        and not any(k in vg.name.lower() for k in ("brow", "lid", "lash", "head", "neck"))
    }
    if interior_vgs:
        for vi, v in enumerate(me.vertices):
            if any(g.group in interior_vgs and g.weight > 0.25 for g in v.groups):
                if vi not in excluded:
                    stats["mouth_interior_excluded"] += 1
                excluded.add(vi)

    return excluded, stats


def _face_shape_offsets(me):
    """``{shape name: how far it moves every vertex}`` for the shapes of a face."""
    if not me.shape_keys:
        return {}

    def coords(kb):
        co = np.empty(len(me.vertices) * 3, np.float32)
        kb.data.foreach_get("co", co)
        return co.reshape(-1, 3)

    basis = coords(me.shape_keys.key_blocks[0])
    return {kb.name: coords(kb) - basis for kb in me.shape_keys.key_blocks[1:]}


def _add_face_shapes(shell, offsets, parents):
    """Give a face outline the shapes of its face, so the line follows the mouth instead of staying behind."""
    me = shell.data
    rest = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", rest)
    moving = {n: o[parents] for n, o in offsets.items() if len(parents) and np.abs(o[parents]).max() > 1e-5}
    if not moving:
        return 0
    shell.shape_key_add(name="Basis", from_mix=False)
    for name, offset in moving.items():
        kb = shell.shape_key_add(name=name, from_mix=False)
        kb.data.foreach_set("co", rest + offset.ravel())
        kb.value = 0.0
    return len(moving)


def _delete_enclosed_parts(bm, face_tree):
    """Delete the loose parts of a face outline that lie inside the closed mouth. Returns the vertex count.

    They are invisible at rest but show as dark strips in the open mouth. A part is inside when no ray
    from any of its vertices gets out of the face.
    """
    seen, inside = set(), []
    for start in bm.verts:
        if start in seen:
            continue
        seen.add(start)
        part, todo = [], [start]
        while todo:
            v = todo.pop()
            part.append(v)
            for e in v.link_edges:
                other = e.other_vert(v)
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        if all(_is_enclosed(face_tree, v.co) for v in part):
            inside += part
    if inside:
        bmesh.ops.delete(bm, geom=inside, context="VERTS")
    return len(inside)


def generate_mhw_outlines(
    meshes=None,
    thickness_cloth_mm=None,
    thickness_hair_mm=None,
    thickness_skin_mm=None,
    thickness_face_mm=None,
    thickness_fingers_mm=None,
    thickness_mm=None,
    include_face=True,
):
    """Generate exact metric smooth position-welded MHW inverted-hull outline shells.

    Operates on clean duplicates so source meshes stay unmodified; applies calibrated per-surface
    thicknesses in meters (cloth/hair 1.85 mm, skin 1.50 mm, face 1.30 mm, fingers 1.00 mm),
    flips triangle winding, enforces backface culling ON and ``Mod3_Mesh_ShadowFlag = 17``,
    and preserves 100% skin weights (<= 8 weights/vert).
    """
    _ensure_object_mode()

    # Resolve per-surface thicknesses (explicit args > scene mhw_mode_props > calibrated defaults)
    props = getattr(bpy.context.scene, "mhw_mode_props", None)
    default_cloth = (
        float(thickness_cloth_mm) if thickness_cloth_mm is not None else
        (float(thickness_mm) if thickness_mm is not None else
         (float(props.outline_thickness_cloth_mm) if props and hasattr(props, "outline_thickness_cloth_mm")
          else DEFAULT_THICKNESS_MM["cloth"]))
    )
    thicknesses_mm = {
        "cloth": default_cloth,
        "hair": (
            float(thickness_hair_mm) if thickness_hair_mm is not None else
            (float(props.outline_thickness_hair_mm) if props and hasattr(props, "outline_thickness_hair_mm")
             else DEFAULT_THICKNESS_MM["hair"])
        ),
        "skin": (
            float(thickness_skin_mm) if thickness_skin_mm is not None else
            (float(props.outline_thickness_skin_mm) if props and hasattr(props, "outline_thickness_skin_mm")
             else DEFAULT_THICKNESS_MM["skin"])
        ),
        "face": (
            float(thickness_face_mm) if thickness_face_mm is not None else
            (float(props.outline_thickness_face_mm) if props and hasattr(props, "outline_thickness_face_mm")
             else DEFAULT_THICKNESS_MM["face"])
        ),
        "fingers": (
            float(thickness_fingers_mm) if thickness_fingers_mm is not None else
            (float(props.outline_thickness_fingers_mm) if props and hasattr(props, "outline_thickness_fingers_mm")
             else DEFAULT_THICKNESS_MM["fingers"])
        ),
    }

    if meshes is None:
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    # Never outline an outline or a lining, also when the caller hands over the whole scene
    meshes = [o for o in meshes if not is_generated_shell(o.name) and not is_junk_mesh(o.name)]

    created_outlines = []
    zone_displacements_mm = defaultdict(list)

    for obj in list(meshes):
        if obj.type != "MESH" or not obj.data or len(obj.data.polygons) == 0:
            continue
        low = obj.name.lower()
        is_face = "face" in low and "shadow" not in low
        if (is_face and not include_face) or is_face_detail_mesh(obj):
            continue

        # Remove stale outline copy for idempotency
        out_name = f"MHW_Outline_{obj.name}"
        old_out = bpy.data.objects.get(out_name)
        if old_out is not None:
            remove_mesh_object(old_out)

        # Create clean working copy so source mesh stays untouched
        dup = obj.copy()
        dup.data = obj.data.copy()
        dup.name = out_name
        for col in obj.users_collection:
            col.objects.link(dup)

        # Strip non-Armature modifiers from outline shell
        for m in list(dup.modifiers):
            if m.type != "ARMATURE":
                dup.modifiers.remove(m)

        me = dup.data
        excluded_mat_indices = {
            idx for idx, m in enumerate(me.materials)
            if m and any(k in m.name.lower() for k in EXCLUDED_ALPHA_CARD_KEYWORDS)
        }
        # Ink behind a veil or in the holes of lace would show through
        see_through = see_through_faces(me)
        if len(see_through) == len(me.polygons):
            remove_mesh_object(dup)
            continue

        # 1. Compute smooth position-welded normals (0.05 mm grid, -0.25 dot guard)
        smooth_n, pos_keys = compute_smooth_welded_normals(me, excluded_mat_indices=excluded_mat_indices)

        # 2. Classify per-vertex zones & average thickness on shared 3D boundary positions
        zones, raw_thick_mm = _classify_vertex_zones(dup, thicknesses_mm, is_face=is_face)
        pos_thick_acc = defaultdict(list)
        for pk, t_mm in zip(pos_keys, raw_thick_mm):
            pos_thick_acc[pk].append(t_mm)
        pos_avg_mm = {pk: sum(vals) / len(vals) for pk, vals in pos_thick_acc.items()}
        final_thick_mm = [pos_avg_mm[pk] for pk in pos_keys]

        # 3. Collect face exclusions BEFORE removing shape keys
        excluded_verts = set()
        face_excl_stats = {}
        if is_face:
            excluded_verts, face_excl_stats = _collect_face_excluded_vertices(dup, smooth_n)

        # 4. Extrude every vertex outward along its smooth welded normal by exact metric thickness (m)
        #    (Also shift any shape keys per outlines-cel-shading.md §2 before clearing on static shell)
        src_coords = [v.co.copy() for v in me.vertices]
        for vi, v in enumerate(me.vertices):
            delta = smooth_n[vi] * (final_thick_mm[vi] * 0.001)
            v.co += delta
            if me.shape_keys and me.shape_keys.key_blocks:
                for kb in me.shape_keys.key_blocks:
                    kb.data[vi].co += delta

        # Shape keys would get in the way below; the face gets its own back at the end
        shape_offsets = _face_shape_offsets(me) if is_face else {}
        if me.shape_keys:
            bpy.ops.object.select_all(action="DESELECT")
            dup.select_set(True)
            bpy.context.view_layer.objects.active = dup
            bpy.ops.object.shape_key_remove(all=True, apply_mix=False)

        # Remove temporary non-bone mask vertex group created by create_face_outline_mask
        for mask_vg_name in ("outline_mask_weights", "outline_mask"):
            mvg = dup.vertex_groups.get(mask_vg_name)
            if mvg is not None:
                dup.vertex_groups.remove(mvg)

        # 5. Delete excluded polygons (alpha cards + face interior exclusions), flip winding, clean loose verts
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        orig_idx_layer = bm.verts.layers.int.new("_tmp_orig_vi")
        for vi, bv in enumerate(bm.verts):
            bv[orig_idx_layer] = vi

        del_faces = []
        for f in bm.faces:
            if f.material_index in excluded_mat_indices or f.index in see_through:
                del_faces.append(f)
            elif excluded_verts and any(bv[orig_idx_layer] in excluded_verts for bv in f.verts):
                del_faces.append(f)
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")

        loose_v = [bv for bv in bm.verts if not bv.link_faces]
        if loose_v:
            bmesh.ops.delete(bm, geom=loose_v, context="VERTS")

        if is_face:
            face_excl_stats["enclosed_parts_deleted"] = _delete_enclosed_parts(
                bm, BVHTree.FromPolygons(src_coords, [p.vertices for p in obj.data.polygons]))

        # Flip triangle winding so front faces point inward (backface-culled inverted hull)
        if bm.faces:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))

        # Record exact surviving vertex-to-parent displacement per zone and parent vertex indices
        mesh_zone_counts = defaultdict(int)
        surviving_parent_indices = []
        for bv in bm.verts:
            orig_vi = int(bv[orig_idx_layer])
            surviving_parent_indices.append(orig_vi)
            z = zones[orig_vi]
            mesh_zone_counts[z] += 1
            disp_mm = (bv.co - src_coords[orig_vi]).length * 1000.0
            zone_displacements_mm[z].append(disp_mm)

        bm.verts.layers.int.remove(orig_idx_layer)
        bm.to_mesh(me)
        bm.free()

        # Store exact parent-vertex-index map on the outline shell for O(V) post-rig weight sync
        old_pidx = me.attributes.get(PARENT_VERT_ATTR_NAME)
        if old_pidx is not None:
            me.attributes.remove(old_pidx)
        pidx_attr = me.attributes.new(name=PARENT_VERT_ATTR_NAME, type="INT", domain="POINT")
        pidx_attr.data.foreach_set("value", surviving_parent_indices)
        remember_source(dup, obj)

        # Assign single matte dark-ink backface-culled outline material
        part_tag = "Face" if is_face else ("Hair" if _is_hair_name(obj.name) else "Body")
        ol_mat = _get_or_create_outline_material(f"MHW_Out{part_tag}")
        me.materials.clear()
        me.materials.append(ol_mat)

        # Clean to 1 UV map (UV0) and remove color mask attributes
        uvs = me.uv_layers
        if len(uvs) > 1:
            for uv_name in [uv.name for uv in uvs][1:]:
                uvs.remove(uvs[uv_name])
        if len(uvs) == 1:
            uvs[0].name = "UV0"
        elif len(uvs) == 0:
            uvs.new(name="UV0")

        while me.color_attributes:
            me.color_attributes.remove(me.color_attributes[0])
        if SEE_THROUGH_ATTR in me.attributes:
            me.attributes.remove(me.attributes[SEE_THROUGH_ATTR])

        # Disable shadow casting on outline shell (MHW ShadowFlag = 17 + Blender preview parity)
        dup["Mod3_Mesh_ShadowFlag"] = 17
        if hasattr(dup, "visible_shadow"):
            dup.visible_shadow = False
        face_shapes = _add_face_shapes(dup, shape_offsets, surviving_parent_indices)
        me.update()

        nv = len(me.vertices)
        nt = sum(max(0, len(p.vertices) - 2) for p in me.polygons)
        weighted_v = sum(1 for v in me.vertices if any(g.weight > 1e-5 for g in v.groups))
        max_w = max((len([g for g in v.groups if g.weight > 1e-5]) for v in me.vertices), default=0)

        created_outlines.append({
            "source_mesh": obj.name,
            "outline_mesh": dup.name,
            "zone_vertex_counts": dict(mesh_zone_counts),
            "vertices": nv,
            "triangles": nt,
            "weighted_vertices": weighted_v,
            "weight_preservation_pct": round(weighted_v / nv * 100.0, 2) if nv else 0.0,
            "max_weights_per_vert": max_w,
            "blink_verts_masked": face_excl_stats.get("blink_excluded", 0),
            "face_exclusions": face_excl_stats,
            "face_shapes": face_shapes,
            "shadow_flag": dup["Mod3_Mesh_ShadowFlag"],
        })

    # Per-zone exact displacement summary (mm)
    zone_summary_mm = {}
    for z, vals in sorted(zone_displacements_mm.items()):
        if not vals:
            continue
        s = sorted(vals)
        n = len(s)
        med = s[n // 2] if (n % 2 == 1) else 0.5 * (s[n // 2 - 1] + s[n // 2])
        zone_summary_mm[z] = {
            "target_mm": thicknesses_mm[z],
            "vertices": n,
            "min_mm": round(s[0], 4),
            "median_mm": round(med, 4),
            "max_mm": round(s[-1], 4),
        }

    return {
        "thicknesses_mm": thicknesses_mm,
        "zone_displacement_mm": zone_summary_mm,
        "created_outlines": created_outlines,
        "total_outline_triangles": sum(item.get("triangles", 0) for item in created_outlines),
    }


def _extract_vertex_weight_dict(obj, vert_index):
    vg_names = {vg.index: vg.name for vg in obj.vertex_groups}
    out = {}
    for g in obj.data.vertices[vert_index].groups:
        if g.weight > 1e-6:
            name = vg_names.get(g.group)
            if name:
                out[name] = float(g.weight)
    return out


def _normalize_weights(weight_dict, max_weights=8):
    items = [(k, float(v)) for k, v in weight_dict.items() if v > 1e-6]
    if not items:
        return {}
    items.sort(key=lambda kv: (-kv[1], kv[0]))
    items = items[:max_weights]
    total = sum(v for _, v in items)
    if total <= 1e-8:
        return {}
    return {k: v / total for k, v in items}


def _barycentric_weights_on_triangle(p, a, b, c):
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0, 0.0, 0.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    u = max(0.0, min(1.0, u))
    v = max(0.0, min(1.0, v))
    w = max(0.0, min(1.0, w))
    s = u + v + w
    return (u / s, v / s, w / s) if s > 1e-12 else (1.0, 0.0, 0.0)


def shell_parent_indices(source, shell):
    """Exact source vertex of every shell vertex, or None when the source mesh was changed since.

    The stored map counts only while the source still has as many vertices as when the shell was built
    and every shell vertex still sits next to its parent (an edit can keep the count but reorder them).
    """
    n_src = len(source.data.vertices)
    attr = shell.data.attributes.get(PARENT_VERT_ATTR_NAME)
    if attr is None or attr.domain != "POINT" or shell.get("mhw_shell_source_verts", n_src) != n_src:
        return None
    vals = [int(item.value) for item in attr.data]
    if len(vals) != len(shell.data.vertices) or not all(0 <= i < n_src for i in vals):
        return None
    to_src = source.matrix_world.inverted() @ shell.matrix_world
    for sv, i in zip(shell.data.vertices, vals):
        if (to_src @ sv.co - source.data.vertices[i].co).length > SHELL_MAX_OFFSET_M:
            return None
    return vals


def find_shell_source(shell):
    base = re.sub(r"\.\d{3}$", "", shell.name)
    base = base[len(OUTLINE_PREFIX):] if base.startswith(OUTLINE_PREFIX) else base[:-len(LINING_SUFFIX)]
    name = shell.get("mhw_shell_source_mesh") or shell.get("mhw_outline_source_mesh") or base
    src = bpy.data.objects.get(name)
    return src if src is not None and src.type == "MESH" else None


def _weights_by_name(obj):
    """Per vertex ``{bone: share}``, normalized the way the exporter and the sync do it."""
    names = {g.index: g.name for g in obj.vertex_groups}
    return [
        _normalize_weights({names[g.group]: g.weight for g in v.groups if g.group in names})
        for v in obj.data.vertices
    ]


def shell_matches_source(shell, tolerance=0.01):
    """True when an outline or lining still fits its mesh: same shape and same weights."""
    src = find_shell_source(shell)
    if src is None:
        return False
    parents = shell_parent_indices(src, shell)
    if parents is None:
        return False
    shell_w, src_w = _weights_by_name(shell), _weights_by_name(src)
    for vi, pi in enumerate(parents):
        a, b = shell_w[vi], src_w[pi]
        if any(abs(a.get(k, 0.0) - b.get(k, 0.0)) > tolerance for k in set(a) | set(b)):
            return False
    return True


def sync_outline_weights_from_source(face_obj, outline_obj, max_weights=8):
    """Copy exact vertex weights from ``face_obj`` onto ``outline_obj`` (normalized, <= max_weights).

    Uses the ``mhw_parent_vert_idx`` custom int attribute written at outline generation time
    for exact O(V) zero-error copying (0.0 weight diff). Falls back cleanly to BVHTree
    nearest-surface barycentric interpolation (with KDTree fallback) for pre-existing outline
    shells that lack ``mhw_parent_vert_idx``.
    """
    _ensure_object_mode()
    if face_obj is None or face_obj.type != "MESH" or not face_obj.data:
        raise ValueError("Valid source mesh object required.")
    if outline_obj is None or outline_obj.type != "MESH" or not outline_obj.data:
        raise ValueError("Valid outline mesh object required.")

    src_me = face_obj.data
    ol_me = outline_obj.data
    n_src = len(src_me.vertices)
    n_ol = len(ol_me.vertices)

    # Pre-read source vertex weights once for fast O(V) sync
    src_vg_names = {vg.index: vg.name for vg in face_obj.vertex_groups}
    src_weights = []
    for v in src_me.vertices:
        wdict = {}
        for g in v.groups:
            if g.weight > 1e-6:
                nm = src_vg_names.get(g.group)
                if nm:
                    wdict[nm] = float(g.weight)
        src_weights.append(_normalize_weights(wdict, max_weights=max_weights))

    parent_indices = shell_parent_indices(face_obj, outline_obj)
    target_weights = []
    if parent_indices is not None:
        method = "parent_vert_idx"
        for src_vi in parent_indices:
            target_weights.append(src_weights[src_vi])
    else:
        method = "bvh_kdtree_fallback"
        # Build triangulated BVHTree in source object space + KDTree fallback
        src_verts_co = [v.co.copy() for v in src_me.vertices]
        tris = []
        for poly in src_me.polygons:
            pvs = list(poly.vertices)
            for k in range(1, len(pvs) - 1):
                tris.append((pvs[0], pvs[k], pvs[k + 1]))

        bvh = BVHTree.FromPolygons(src_verts_co, tris) if tris else None
        kd = KDTree(n_src)
        for i, co in enumerate(src_verts_co):
            kd.insert(co, i)
        kd.balance()

        src_inv = face_obj.matrix_world.inverted()
        ol_mw = outline_obj.matrix_world
        for ov in ol_me.vertices:
            p_src = src_inv @ (ol_mw @ ov.co)
            w_acc = defaultdict(float)
            hit = bvh.find_nearest(p_src) if bvh is not None else (None, None, None, None)
            if hit[0] is not None and hit[2] is not None:
                loc, _, tri_idx, _ = hit
                i0, i1, i2 = tris[tri_idx]
                b0, b1, b2 = _barycentric_weights_on_triangle(
                    loc, src_verts_co[i0], src_verts_co[i1], src_verts_co[i2]
                )
                for src_vi, bw in ((i0, b0), (i1, b1), (i2, b2)):
                    if bw > 1e-6:
                        for bname, w in src_weights[src_vi].items():
                            w_acc[bname] += w * bw
                target_weights.append(_normalize_weights(w_acc, max_weights=max_weights))
            else:
                _, nearest_vi, _ = kd.find(p_src)
                target_weights.append(src_weights[nearest_vi])

    # Replace outline vertex groups cleanly with synced weights
    outline_obj.vertex_groups.clear()
    used_bones = sorted({bname for wd in target_weights for bname in wd.keys()})
    vg_map = {bname: outline_obj.vertex_groups.new(name=bname) for bname in used_bones}

    for ol_vi, wd in enumerate(target_weights):
        for bname, w in wd.items():
            vg_map[bname].add([ol_vi], w, "REPLACE")

    # Sync Armature modifier target to match face_obj (in case build_face.py rebound the face)
    src_arm = _find_armature(face_obj)
    if src_arm is not None:
        ol_arm_mod = next((m for m in outline_obj.modifiers if m.type == "ARMATURE"), None)
        if ol_arm_mod is None:
            ol_arm_mod = outline_obj.modifiers.new("Armature", "ARMATURE")
        ol_arm_mod.object = src_arm

    outline_obj.data.update()

    # Measure exact post-sync verification diff against parent vertices (when exact map present)
    max_diff = 0.0
    diff_sum = 0.0
    diff_count = 0
    ol_vg_names = {vg.index: vg.name for vg in outline_obj.vertex_groups}
    max_w_after = 0
    for ol_vi, ov in enumerate(ol_me.vertices):
        ol_wd = {
            ol_vg_names[g.group]: float(g.weight)
            for g in ov.groups
            if g.weight > 1e-6 and g.group in ol_vg_names
        }
        max_w_after = max(max_w_after, len(ol_wd))
        ref_wd = target_weights[ol_vi]
        all_keys = set(ol_wd.keys()) | set(ref_wd.keys())
        for k in all_keys:
            d = abs(ol_wd.get(k, 0.0) - ref_wd.get(k, 0.0))
            if d > max_diff:
                max_diff = d
            diff_sum += d
            diff_count += 1

    return {
        "source_mesh": face_obj.name,
        "outline_mesh": outline_obj.name,
        "method": method,
        "vertices_synced": n_ol,
        "vertex_groups_synced": len(used_bones),
        "max_weights_per_vert": max_w_after,
        "max_abs_weight_diff": round(max_diff, 6),
        "mean_abs_weight_diff": round(diff_sum / max(1, diff_count), 6),
    }


def sync_all_shell_weights(context=None, max_weights=8, only_faces=False):
    """Copy the weights of every source mesh onto its outline shell and lining.

    Run it after any weight change (face bones, limb retarget, cloth chains): a shell that keeps old
    weights slides through its cloth as soon as it moves.
    """
    if context is None:
        context = bpy.context
    results = []
    for shell in list(context.scene.objects):
        if shell.type != "MESH" or not is_generated_shell(shell.name):
            continue
        src = find_shell_source(shell)
        if src is None:
            print(f"[MHW Outlines] {shell.name}: source mesh not found, weights not synced")
            continue
        if only_faces and not has_word(src.name, ("face", "head")):
            continue
        results.append(sync_outline_weights_from_source(src, shell, max_weights=max_weights))
    return results
