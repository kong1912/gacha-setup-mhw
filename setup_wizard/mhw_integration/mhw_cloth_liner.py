"""MHW: Iceborne lining for single-sheet (``_Cull=0``) cloth.

The game draws only the front of a face, so a coat or skirt that is one sheet thick has no inside.
This builds the inside: a flipped copy of exactly the faces whose back can be seen.

- Which faces: measured, not guessed from names. A face is lined when its back side is open to view, or
  when enough of its cloth chain is (the rest shows once the cloth swings). Faces that already have an
  inner layer close behind them are left alone.
- Shape: moved 0.5 mm inward along seam-welded normals, so it cannot crack at UV seams, and joined to
  the cloth at its open edges.
- Colour: one plain colour per cloth piece, taken from the piece's own texture (no mirrored emblems),
  stored in a tiny palette texture that ``mhw_textures`` exports with the others.
"""

from collections import defaultdict
import math
import os

import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .mhw_names import LINING_SUFFIX, has_word, is_generated_shell, is_junk_mesh, mhbone_id
from .mhw_outlines import (
    PARENT_VERT_ATTR_NAME,
    SKIN_BONE_KEYWORDS,
    compute_smooth_welded_normals,
    remember_source,
    remove_mesh_object,
)
from .mhw_textures import (
    LINING_PALETTE_IMAGE,
    _load_image_rgba_u8,
    _mesh_islands,
    canonical_material_name,
    load_material_metadata,
)

LINING_MATERIAL = "MHW_Cloth_InnerLining"
PALETTE_CELLS = 8  # 8 x 8 cells
CELL_PX = 8
OPEN_SHARE = 0.03  # a back side counts as visible when 3% of its view directions are free
CHAIN_SHARE = 0.10  # line a whole cloth chain when 10% of its faces are visible from behind
TWIN_DIST_M = 0.006  # an opposite layer this close behind already is the inside
_NOT_CLOTH = ("face", "eye", "brow", "eyebrow", "shadow")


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


def _is_double_sided(mat, metadata):
    if mat is None or has_word(mat.name, _NOT_CLOTH) or "hair" in mat.name.lower():
        return False
    info = metadata.get(canonical_material_name(mat.name))
    return bool(info and info["is_double_sided"])


def _view_directions(count=64):
    golden = math.pi * (3.0 - math.sqrt(5.0))
    out = []
    for i in range(count):
        z = 1.0 - 2.0 * (i + 0.5) / count
        r = math.sqrt(1.0 - z * z)
        out.append(Vector((r * math.cos(golden * i), r * math.sin(golden * i), z)))
    return out


def _scene_bvh(meshes):
    verts, polys = [], []
    for o in meshes:
        base = len(verts)
        verts.extend(o.matrix_world @ v.co for v in o.data.vertices)
        polys.extend(tuple(base + i for i in p.vertices) for p in o.data.polygons)
    return BVHTree.FromPolygons(verts, polys)


def _chain_name(bone_name):
    """``MaJia1_03`` -> ``majia``; body bones return None because they are not loose cloth."""
    low = (bone_name or "").lower()
    if low.startswith("bip001") or mhbone_id(bone_name) is not None or any(k in low for k in SKIN_BONE_KEYWORDS):
        return None
    return low.rstrip("0123456789_ ") or None


def choose_faces_to_line(obj, slots, bvh):
    """Indices of the faces of ``obj`` (material slot in ``slots``) that need an inside."""
    me = obj.data
    mw = obj.matrix_world
    rot = mw.to_3x3()
    vg_name = {g.index: g.name for g in obj.vertex_groups}
    dirs = _view_directions()
    visible, has_twin, chains = set(), set(), defaultdict(list)
    for p in me.polygons:
        if p.material_index not in slots:
            continue
        n = (rot @ p.normal).normalized()
        c = mw @ p.center
        hit, hit_n, _, _ = bvh.ray_cast(c - n * 0.0001, -n, TWIN_DIST_M)
        if hit is not None and hit_n.dot(n) < -0.3:
            has_twin.add(p.index)
        behind = [d for d in dirs if d.dot(n) < -0.15]
        start = c - n * 0.0008
        free = sum(1 for d in behind if bvh.ray_cast(start, d, 3.0)[0] is None)
        if behind and free / len(behind) > OPEN_SHARE:
            visible.add(p.index)
        w = defaultdict(float)
        for vi in p.vertices:
            for g in me.vertices[vi].groups:
                w[vg_name.get(g.group, "")] += g.weight
        if w:
            chain = _chain_name(max(w, key=w.get))
            if chain:
                chains[chain].append(p.index)

    chosen = set(visible)
    report = {}
    for chain, faces in chains.items():
        seen = sum(1 for f in faces if f in visible)
        whole = seen >= CHAIN_SHARE * len(faces)
        if whole:
            chosen.update(f for f in faces if f not in has_twin)
        report[chain] = {"faces": len(faces), "visible_from_behind": seen, "lined_whole": whole}
    return chosen, report


def _piece_colors(me, faces, metadata, darken):
    """``{face: (r, g, b)}`` with one colour (0-255, sRGB) per texture piece (cut at UV seams)."""
    images, colors = {}, {}
    uv = me.uv_layers[0].data if me.uv_layers else None
    for polys in _mesh_islands(me, weld=False).values():
        polys = [f for f in polys if f in faces]
        samples = []
        for f in polys if uv else ():
            poly = me.polygons[f]
            mat = me.materials[poly.material_index]
            info = metadata.get(canonical_material_name(mat.name)) if mat else None
            path = info["textures"].get("main_d") if info else None
            if not path or not os.path.isfile(path):
                continue
            if path not in images:
                images[path] = _load_image_rgba_u8(path)
            arr, w, h = images[path]
            c = np.mean([uv[li].uv[:] for li in poly.loop_indices], axis=0) % 1.0
            samples.append(arr[int(c[1] * h) % h, int(c[0] * w) % w, :3])
        rgb = np.median(samples, axis=0) * darken if samples else np.array([28.0, 30.0, 34.0])
        for f in polys:
            colors[f] = tuple(int(round(x)) for x in rgb)
    return colors


def _build_palette(colors):
    """Reduce to at most 64 colours; returns (``{colour: cell}``, palette pixels rows bottom-up)."""
    step = 8
    while True:
        groups = defaultdict(list)
        for c in colors:
            groups[tuple(x // step for x in c)].append(c)
        if len(groups) <= PALETTE_CELLS ** 2:
            break
        step *= 2
    size = PALETTE_CELLS * CELL_PX
    first = np.mean(next(iter(groups.values())), axis=0) if groups else (28, 30, 34)
    px = np.empty((size, size, 4), np.uint8)
    px[..., :3], px[..., 3] = np.rint(first), 255
    cell_of = {}
    for i, members in enumerate(groups.values()):
        y, x = divmod(i, PALETTE_CELLS)
        px[y * CELL_PX:(y + 1) * CELL_PX, x * CELL_PX:(x + 1) * CELL_PX, :3] = np.rint(np.mean(members, axis=0))
        for c in members:
            cell_of[c] = i
    return cell_of, px


def _palette_uv(cell):
    y, x = divmod(cell, PALETTE_CELLS)
    return ((x + 0.5) / PALETTE_CELLS, (y + 0.5) / PALETTE_CELLS)


def _lining_material(pixels):
    """Plain matte one-sided material that shows the palette texture."""
    h, w = pixels.shape[:2]
    old = bpy.data.images.get(LINING_PALETTE_IMAGE)
    if old is not None:
        bpy.data.images.remove(old)
    img = bpy.data.images.new(LINING_PALETTE_IMAGE, w, h, alpha=True)
    img.pixels.foreach_set((pixels.astype(np.float32) / 255.0).ravel())
    img.pack()

    mat = bpy.data.materials.get(LINING_MATERIAL) or bpy.data.materials.new(LINING_MATERIAL)
    mat.use_nodes = True
    mat.use_backface_culling = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.interpolation = "Closest"
    bsdf.inputs["Roughness"].default_value = 0.92
    bsdf.inputs["Metallic"].default_value = 0.0
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _build_lining(obj, faces, inset_m):
    """Flipped, inset copy of ``faces``; weights, armature and parent come along with the copy."""
    src = obj.data
    lining = obj.copy()
    lining.data = src.copy()
    lining.name = f"{obj.name}{LINING_SUFFIX}"
    for col in obj.users_collection:
        col.objects.link(lining)
    for mod in list(lining.modifiers):
        if mod.type != "ARMATURE":
            lining.modifiers.remove(mod)
    if lining.data.shape_keys:
        lining.shape_key_clear()

    smooth_n, pos_keys = compute_smooth_welded_normals(src, only_faces=faces)

    # Open edges (used by one lined face only, seams welded) stay on the cloth: no slit along the hem
    edge_faces = defaultdict(int)
    for f in faces:
        vs = src.polygons[f].vertices
        for a, b in zip(vs, list(vs[1:]) + [vs[0]]):
            ka, kb = pos_keys[a], pos_keys[b]
            edge_faces[(min(ka, kb), max(ka, kb))] += 1
    rim = {k for e, count in edge_faces.items() if count == 1 for k in e}

    corner_n = {}
    for f in faces:
        poly = src.polygons[f]
        for li, vi in zip(poly.loop_indices, poly.vertices):
            corner_n[(f, vi)] = -src.corner_normals[li].vector

    bm = bmesh.new()
    bm.from_mesh(lining.data)
    src_v = bm.verts.layers.int.new(PARENT_VERT_ATTR_NAME)
    src_f = bm.faces.layers.int.new("_mhw_src_face")
    for v in bm.verts:
        v[src_v] = v.index
        if pos_keys[v.index] not in rim:
            v.co -= smooth_n[v.index] * inset_m
    for f in bm.faces:
        f[src_f] = f.index
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in faces], context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    bm.to_mesh(lining.data)
    bm.free()

    me = lining.data
    v_src = [d.value for d in me.attributes[PARENT_VERT_ATTR_NAME].data]
    f_src = [d.value for d in me.attributes["_mhw_src_face"].data]
    me.attributes.remove(me.attributes["_mhw_src_face"])
    normals = [Vector((0, 0, 1))] * len(me.loops)
    for p in me.polygons:
        for li, vi in zip(p.loop_indices, p.vertices):
            normals[li] = corner_n[(f_src[p.index], v_src[vi])]
    me.normals_split_custom_set(normals)
    remember_source(lining, obj)
    return lining, f_src


def self_line_double_sided_cloth(source_dir="", meshes=None, inset_mm=0.5, darken=0.75):
    """Build linings for every double-sided cloth material in the scene. Returns a report dict."""
    _ensure_object_mode()
    if meshes is None:
        meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    meshes = [
        o for o in meshes
        if o.type == "MESH" and o.data and len(o.data.polygons) and not is_generated_shell(o.name)
        and not is_junk_mesh(o.name)
    ]
    for o in [x for x in bpy.data.objects if x.type == "MESH" and is_generated_shell(x.name)]:
        if LINING_SUFFIX in o.name and not o.name.startswith("MHW_Outline_"):
            remove_mesh_object(o)

    metadata = load_material_metadata(source_dir) if source_dir and os.path.isdir(source_dir) else {}
    notes = []
    if not metadata:
        notes.append("No material JSONs found, so no cloth is known to be double-sided: nothing was lined.")

    jobs = []
    chains, double_sided = {}, set()
    bvh = None
    for obj in meshes:
        slots = {i for i, m in enumerate(obj.data.materials) if _is_double_sided(m, metadata)}
        if not slots:
            continue
        double_sided.update(obj.data.materials[i].name for i in slots)
        bvh = bvh or _scene_bvh(meshes)
        faces, chain_report = choose_faces_to_line(obj, slots, bvh)
        chains[obj.name] = chain_report
        if faces:
            jobs.append((obj, faces, _piece_colors(obj.data, faces, metadata, darken)))
        else:
            notes.append(f"{obj.name}: double-sided material, but no face can be seen from behind.")

    created = []
    if jobs:
        cell_of, pixels = _build_palette({c for _, _, colors in jobs for c in colors.values()})
        mat = _lining_material(pixels)
        for obj, faces, colors in jobs:
            lining, f_src = _build_lining(obj, faces, float(inset_mm) * 0.001)
            me = lining.data
            me.materials.clear()
            me.materials.append(mat)
            for uv in list(me.uv_layers)[1:]:
                me.uv_layers.remove(uv)
            layer = me.uv_layers[0] if me.uv_layers else me.uv_layers.new()
            layer.name = "UV0"
            for p in me.polygons:
                cell_uv = _palette_uv(cell_of[colors[f_src[p.index]]])
                for li in p.loop_indices:
                    layer.data[li].uv = cell_uv
            me.update()
            nv = len(me.vertices)
            weighted = sum(1 for v in me.vertices if any(g.weight > 1e-5 for g in v.groups))
            created.append({
                "source_mesh": obj.name,
                "lining_mesh": lining.name,
                "vertices": nv,
                "triangles": sum(len(p.vertices) - 2 for p in me.polygons),
                "weighted_vertices": weighted,
                "weight_preservation_pct": round(weighted / nv * 100.0, 2) if nv else 0.0,
                "colors": len(set(colors.values())),
            })

    return {
        "double_sided_materials": sorted(double_sided),
        "chains": chains,
        "created_linings": created,
        "total_lining_triangles": sum(c["triangles"] for c in created),
        "notes": notes,
    }
