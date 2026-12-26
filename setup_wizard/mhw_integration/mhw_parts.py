"""Sort a freshly imported model by what its materials are, whatever the game calls its meshes.

- Light, shadow and effect layers are deleted: the game mixes them in with its own shaders, in MHW they
  would be solid cards.
- A character that comes as one single mesh (Wuthering Waves, Neverness to Everness) is cut into face,
  hair and body, because outlines, face bones and the MHW armor pieces need them apart.
- Every face gets a note, ``mhw_see_through``, when you can really look through it (measured in the
  picture's alpha): ink outlines and plain linings would show through such cloth.
"""

import bpy
import numpy as np

from .mhw_materials import BLEND, CUT, OVERLAY, canonical_material_name, is_unassigned_material

SEE_THROUGH_ATTR = "mhw_see_through"

FACE, HAIR, BODY = "Face", "Hair", "Body"


def material_facts(mat, metadata):
    return metadata.get(canonical_material_name(mat.name)) if mat else None


def game_of(metadata):
    return next((m["game"] for m in metadata.values()), "UNKNOWN")


def _face_counts(me):
    counts = {}
    for p in me.polygons:
        counts[p.material_index] = counts.get(p.material_index, 0) + 1
    return counts


def _remove_object(obj):
    me = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if me and me.users == 0:
        bpy.data.meshes.remove(me)


def _delete_slot_faces(obj, slots):
    """Delete the faces of these material slots; shape keys and custom normals stay intact."""
    me = obj.data
    bpy.ops.object.select_all(action="DESELECT")
    obj.hide_set(False)
    obj.hide_viewport = False
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    me.polygons.foreach_set("select", [p.material_index in slots for p in me.polygons])
    me.edges.foreach_set("select", [False] * len(me.edges))
    me.vertices.foreach_set("select", [False] * len(me.vertices))
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.delete(type="FACE")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.delete_loose()
    bpy.ops.object.mode_set(mode="OBJECT")


def _drop_unused_slots(me):
    used = {p.material_index for p in me.polygons}
    for i in reversed(range(len(me.materials))):
        if i not in used:
            me.materials.pop(index=i)


def delete_hidden_layers(meshes, metadata, props_too=True):
    """Remove overlay, placeholder and (optional) weapon materials. Returns (kept meshes, report)."""
    kept, removed = [], []
    for obj in meshes:
        me = obj.data
        counts = _face_counts(me)
        why = {}
        for i, mat in enumerate(me.materials):
            info = material_facts(mat, metadata)
            if mat is None or i not in counts:
                continue
            if info is None and is_unassigned_material(mat.name):
                why[i] = "no material"
            elif info and info["surface"] == OVERLAY:
                why[i] = "light, shadow or effect layer"
            elif info and props_too and info["is_weapon_material"]:
                why[i] = "weapon"
        if not why:
            kept.append(obj)
            continue
        removed += [{"mesh": obj.name, "material": me.materials[i].name, "faces": counts[i], "why": w}
                    for i, w in why.items()]
        if set(counts) <= set(why):
            _remove_object(obj)
        else:
            _delete_slot_faces(obj, set(why))
            _drop_unused_slots(obj.data)
            kept.append(obj)
    return kept, removed


def _drop_flat_shape_keys(obj):
    """Cutting a mesh copies every shape key to every part: keep those that still move something."""
    keys = obj.data.shape_keys
    if not keys:
        return
    n = len(obj.data.vertices)
    basis = np.empty(n * 3, np.float32)
    keys.key_blocks[0].data.foreach_get("co", basis)
    for kb in list(keys.key_blocks)[1:]:
        co = np.empty(n * 3, np.float32)
        kb.data.foreach_get("co", co)
        if not n or float(np.abs(co - basis).max()) < 1e-5:
            obj.shape_key_remove(kb)
    if len(obj.data.shape_keys.key_blocks) == 1:
        obj.shape_key_clear()


def split_combined_meshes(meshes, metadata):
    """Cut meshes that hold the face together with hair or body. Returns (meshes, report)."""
    out, report = [], []
    for obj in meshes:
        me = obj.data
        part = {}
        for i, mat in enumerate(me.materials):
            info = material_facts(mat, metadata)
            if info:
                part[i] = (FACE if info["is_face_material"] or info["is_eye_material"]
                           else HAIR if info["is_hair_material"] else BODY)
        counts = _face_counts(me)
        parts = {part.get(i, BODY) for i in counts}
        if FACE not in parts or len(parts) == 1:
            out.append(obj)
            continue

        # Eye highlights and the like have free names: they belong to the face when they lie inside it
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        verts = {i: set() for i in counts}
        for p in me.polygons:
            verts[p.material_index].update(p.vertices)
        face_co = co[sorted(set().union(*(verts[i] for i in counts if part.get(i) == FACE)))]
        lo, hi = face_co.min(axis=0) - 0.005, face_co.max(axis=0) + 0.005
        for i in counts:
            if part.get(i, BODY) == BODY:
                c = co[sorted(verts[i])]
                if bool(((c >= lo) & (c <= hi)).all()):
                    part[i] = FACE

        base = obj.name
        made = []
        for name in (FACE, HAIR, BODY):
            slots = {i for i in counts if part.get(i, BODY) == name}
            if not slots:
                continue
            new = obj.copy()
            new.data = me.copy()
            new.name = f"{base}_{name}"
            for col in obj.users_collection:
                col.objects.link(new)
            _delete_slot_faces(new, set(counts) - slots)
            _drop_unused_slots(new.data)
            _drop_flat_shape_keys(new)
            made.append(new)
        report.append({"mesh": base, "parts": {o.name: len(o.data.polygons) for o in made}})
        _remove_object(obj)
        out += made
    return out, report


def _lowest_alpha(me, polys, alpha):
    """Lowest alpha (0-255) of the picture under each face: corners, edges and middle."""
    h, w = alpha.shape
    uv = np.empty(len(me.loops) * 2, np.float32)
    me.uv_layers[0].data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    out = np.empty(len(polys), np.uint8)
    for k, p in enumerate(polys):
        c = uv[p.loop_start:p.loop_start + p.loop_total]
        mid = c.mean(axis=0)
        # Slightly inside the face: the texel on the border line belongs to the neighbour
        pts = np.concatenate([[mid], (c + mid) / 2, c * 0.95 + mid * 0.05, (c + np.roll(c, 1, axis=0)) * 0.475 + mid * 0.05])
        xy = np.floor((pts % 1.0) * (w, h)).astype(int)
        out[k] = alpha[xy[:, 1] % h, xy[:, 0] % w].min()
    return out


def mark_see_through_faces(meshes, metadata):
    """Write the face attribute ``mhw_see_through``. Returns ``{material: {surface, share of area}}``."""
    from .mhw_textures import _load_image_rgba_u8

    alphas, area = {}, {}
    for obj in meshes:
        me = obj.data
        old = me.attributes.get(SEE_THROUGH_ATTR)
        if old is not None:
            me.attributes.remove(old)
        flags = np.zeros(len(me.polygons), bool)
        by_slot = {}
        for p in me.polygons:
            by_slot.setdefault(p.material_index, []).append(p)
        for i, polys in by_slot.items():
            mat = me.materials[i] if i < len(me.materials) else None
            info = material_facts(mat, metadata)
            path = info["textures"]["main_d"] if info else None
            if not info or info["surface"] not in (CUT, BLEND) or not me.uv_layers or not path:
                continue
            if path not in alphas:
                alphas[path] = _load_image_rgba_u8(path)[0][:, :, 3].copy()
            limit = 250 if info["surface"] == BLEND else info["floats"]["_Cutoff"] * 255.0
            low = _lowest_alpha(me, polys, alphas[path]) < limit
            a = np.array([p.area for p in polys])
            if info["surface"] == BLEND and a[low].sum() > 0.5 * a.sum():
                low[:] = True  # a veil with a few solid spots is still a veil: no patches of ink on it
            flags[[p.index for p in polys]] = low
            see, total = area.get(mat.name, (0.0, 0.0))
            area[mat.name] = (see + float(a[low].sum()), total + float(a.sum()))
        if flags.any():
            me.attributes.new(SEE_THROUGH_ATTR, "BOOLEAN", "FACE").data.foreach_set("value", flags)
    return {n: round(see / total, 3) for n, (see, total) in area.items() if see and total}


def see_through_faces(me):
    """Indices of the faces marked by ``mark_see_through_faces``."""
    attr = me.attributes.get(SEE_THROUGH_ATTR)
    return {i for i, d in enumerate(attr.data) if d.value} if attr is not None else set()


def bind_rigid_meshes(armature, meshes):
    """Parts that hang on a single bone without weights get full weight on that bone."""
    bound = []
    for obj in meshes:
        bones = {g.index for g in obj.vertex_groups if g.name in armature.data.bones}
        if any(g.group in bones and g.weight > 0 for v in obj.data.vertices for g in v.groups):
            continue
        world = obj.matrix_world.copy()
        bone = obj.parent_bone if obj.parent == armature and obj.parent_type == "BONE" else ""
        if bone not in armature.data.bones:
            continue
        obj.vertex_groups.clear()
        obj.vertex_groups.new(name=bone).add(range(len(obj.data.vertices)), 1.0, "REPLACE")
        obj.parent_type, obj.parent_bone = "OBJECT", ""
        obj.parent = armature
        obj.matrix_world = world
        if not any(m.type == "ARMATURE" for m in obj.modifiers):
            obj.modifiers.new("Armature", "ARMATURE").object = armature
        bound.append(obj.name)
    return bound



def set_up_base_materials(meshes, metadata):
    """Give every material one plain, matte Principled shader with its colour picture.

    Modding Toolkit reads the MHW textures from these sockets. Roughness 1.0 because Blender's own 0.5
    looks like plastic in game. The picture's alpha is connected only where the game itself uses it to
    look through or cut holes; elsewhere it is a mask and would make solid cloth disappear.
    Returns ``{material: "matte" | "matte, see-through"}``.
    """
    done = {}
    for mat in {slot.material for obj in meshes for slot in obj.material_slots if slot.material}:
        info = material_facts(mat, metadata)
        path = info["textures"]["main_d"] if info else None
        if not path:
            continue
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        tex = nt.nodes.new("ShaderNodeTexImage")
        out.location, tex.location = (300, 0), (-350, 0)
        tex.image = bpy.data.images.load(path, check_existing=True)
        tex.image.alpha_mode = "CHANNEL_PACKED"  # keep the colour under see-through pixels
        bsdf.inputs["Roughness"].default_value = 1.0
        bsdf.inputs["Metallic"].default_value = 0.0
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        see_through = info["surface"] in (CUT, BLEND)
        if see_through:
            nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        done[mat.name] = "matte, see-through" if see_through else "matte"
    return done
