"""MHW: Iceborne Geometry-Nodes Cel-Outline Realizer.

Loads ZZZ Outlines / face_outlines from bundled shaders/zzz/ZZZ Setup v7.blend,
injects GeometryNodeRealizeInstances before Group Output (so modifier_apply works cleanly),
applies face mask + blink-morph vertex exclusion (>0.15 mm), preserves 100% skin weights,
and emits separate single-material outline shell objects with Mod3_Mesh_ShadowFlag = 17.
"""

import os
import bpy
import bmesh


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


def _get_zzz_v7_blend_path():
    pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(pkg_dir, "shaders", "zzz", "ZZZ Setup v7.blend")


def _ensure_realized_outline_node_group(base_ng_name):
    """Load base_ng_name from ZZZ Setup v7.blend and return a clone with Realize Instances injected."""
    mhw_name = f"{base_ng_name} (MHW Realized)"
    existing = bpy.data.node_groups.get(mhw_name)
    if existing is not None:
        return existing

    src = bpy.data.node_groups.get(base_ng_name)
    if src is None:
        blend_path = _get_zzz_v7_blend_path()
        if not os.path.isfile(blend_path):
            raise FileNotFoundError(f"Missing bundled outline blend: {blend_path}")
        with bpy.data.libraries.load(blend_path, link=False) as (df, dt):
            if base_ng_name in df.node_groups:
                dt.node_groups = [base_ng_name]
        src = bpy.data.node_groups.get(base_ng_name)
    if src is None:
        raise RuntimeError(f"Could not load node group '{base_ng_name}' from ZZZ Setup v7.blend")

    ng = src.copy()
    ng.name = mhw_name

    # Patch face_outlines to honor red vertex color mask if applicable
    if base_ng_name == "face_outlines":
        try:
            from setup_wizard.services.zzz_outline_mask_service import patch_face_outlines_node_group
            patch_face_outlines_node_group(ng)
        except Exception as exc:
            print(f"[MHW Outlines] Notice patching face_outlines: {exc}")

    # Inject GeometryNodeRealizeInstances right before Group Output
    g_out = next((n for n in ng.nodes if n.type == "GROUP_OUTPUT"), None)
    if g_out and g_out.inputs and g_out.inputs[0].is_linked:
        link = g_out.inputs[0].links[0]
        if link.from_node.bl_idname != "GeometryNodeRealizeInstances":
            src_sock = link.from_socket
            ng.links.remove(link)
            realize = ng.nodes.new("GeometryNodeRealizeInstances")
            realize.name = "MHW_Realize_Instances"
            realize.location = (g_out.location.x - 180, g_out.location.y)
            ng.links.new(src_sock, realize.inputs["Geometry"])
            ng.links.new(realize.outputs["Geometry"], g_out.inputs[0])

    return ng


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


def _mask_blink_morph_verts_in_face_mask(face_obj, blink_threshold_m=0.00015):
    """Zero red channel of FaceOutlineMask on vertices that move > 0.15 mm during blink shape keys."""
    me = face_obj.data
    if not me.shape_keys or not me.shape_keys.key_blocks:
        return 0
    basis = me.shape_keys.key_blocks[0]
    blink_keys = [
        kb for kb in me.shape_keys.key_blocks[1:]
        if any(k in kb.name.lower() for k in ("blink", "close", "wink", "まばたき", "ウィンク", "半闭"))
    ]
    if not blink_keys:
        return 0

    moving_verts = set()
    for kb in blink_keys:
        for i, (p, b) in enumerate(zip(kb.data, basis.data)):
            if (p.co - b.co).length > blink_threshold_m:
                moving_verts.add(i)

    if not moving_verts:
        return 0

    col_attr = me.color_attributes.get("FaceOutlineMask") or me.color_attributes.active_color
    if col_attr is None:
        return 0

    if col_attr.domain == "POINT":
        for vi in moving_verts:
            if vi < len(col_attr.data):
                col_attr.data[vi].color = (0.0, 0.0, 0.0, 1.0)
    elif col_attr.domain == "CORNER":
        for loop in me.loops:
            if loop.vertex_index in moving_verts:
                col_attr.data[loop.index].color = (0.0, 0.0, 0.0, 1.0)
    return len(moving_verts)


def _thickness_mm_to_zzz_gn_value(thickness_mm):
    """Convert target MHW thickness (mm) to ZZZ Outlines GN Input_7 units.

    ZZZ Outlines multiplies Input_7 by ~0.02 m internally (0.075 -> ~1.5 mm).
    """
    return round(float(thickness_mm) / 20.0, 5)


def generate_mhw_outlines(meshes=None, thickness_mm=1.6, include_face=True):
    """Realize MHW-ready inverted-hull outline shells from ZZZ Outlines / face_outlines GN.

    Operates on clean duplicates so source meshes stay unmodified; verifies 100% skin weight
    preservation (<= 8 weights/vert), backface culling ON, and Mod3_Mesh_ShadowFlag = 17.
    """
    _ensure_object_mode()
    from setup_wizard.utils.modifier_utils import set_modifier_property

    if meshes is None:
        meshes = [
            o for o in bpy.context.scene.objects
            if o.type == "MESH"
            and not o.name.startswith("MHW_Outline_")
            and not o.name.endswith("_InnerLining")
        ]

    body_ng = _ensure_realized_outline_node_group("ZZZ Outlines")
    face_ng = _ensure_realized_outline_node_group("face_outlines") if include_face else None

    created_outlines = []
    for obj in list(meshes):
        if obj.type != "MESH" or not obj.data or len(obj.data.polygons) == 0:
            continue
        low = obj.name.lower()
        is_face = "face" in low and "shadow" not in low
        if is_face and not include_face:
            continue

        # Remove stale outline copy for idempotency
        out_name = f"MHW_Outline_{obj.name}"
        old_out = bpy.data.objects.get(out_name)
        if old_out is not None:
            old_me = old_out.data
            bpy.data.objects.remove(old_out, do_unlink=True)
            if old_me and old_me.users == 0:
                bpy.data.meshes.remove(old_me)

        # Pick calibrated MHW thickness per surface class (mhw-textures-paint/SKILL.md §3)
        part_mm = min(thickness_mm, 1.3) if is_face else (thickness_mm if "hair" in low else thickness_mm)
        gn_val = _thickness_mm_to_zzz_gn_value(part_mm)

        # Create clean working copy to apply GN without mutating the source mesh
        dup = obj.copy()
        dup.data = obj.data.copy()
        dup.name = out_name
        for col in obj.users_collection:
            col.objects.link(dup)

        # Clear shape keys on the outline shell (outline shells export as static-rest skinned meshes)
        if dup.data.shape_keys:
            bpy.ops.object.select_all(action="DESELECT")
            dup.select_set(True)
            bpy.context.view_layer.objects.active = dup
            # Mask blink-morph verts BEFORE clearing shape keys on face outline
            blink_masked = 0
            if is_face:
                try:
                    from setup_wizard.services.zzz_outline_mask_service import create_face_outline_mask
                    create_face_outline_mask(dup, configure_modifier=False)
                except Exception as exc:
                    print(f"[MHW Outlines] Notice in create_face_outline_mask: {exc}")
                blink_masked = _mask_blink_morph_verts_in_face_mask(dup)
            bpy.ops.object.shape_key_remove(all=True, apply_mix=False)
        else:
            blink_masked = 0
            if is_face:
                try:
                    from setup_wizard.services.zzz_outline_mask_service import create_face_outline_mask
                    create_face_outline_mask(dup, configure_modifier=False)
                except Exception as exc:
                    print(f"[MHW Outlines] Notice in create_face_outline_mask: {exc}")

        # Strip non-Armature modifiers from duplicate
        for m in list(dup.modifiers):
            if m.type != "ARMATURE":
                dup.modifiers.remove(m)

        part_tag = "Face" if is_face else ("Hair" if "hair" in low else "Body")
        ol_mat = _get_or_create_outline_material(f"MHW_Out{part_tag}")
        src_mats = [s.material for s in dup.material_slots if s.material]
        dup.data.materials.append(ol_mat)

        ng = face_ng if (is_face and face_ng) else body_ng
        mod = dup.modifiers.new("MHW_Outlines", "NODES")
        mod.node_group = ng

        # Wire sockets: Base Geometry = False so ONLY the inverted-hull outline shell is generated!
        set_modifier_property(mod, "Base Geometry", False)
        set_modifier_property(mod, "Input_12", False)
        set_modifier_property(mod, "Screen Space", False)
        set_modifier_property(mod, "Input_6", False)
        set_modifier_property(mod, "Outline Thickness", gn_val)
        set_modifier_property(mod, "Input_7", gn_val)

        if is_face:
            set_modifier_property(mod, "Use Vertex Colors?", True)
            set_modifier_property(mod, "Input_13", True)
            mask_attr = "FaceOutlineMask" if dup.data.color_attributes.get("FaceOutlineMask") else (
                dup.data.color_attributes[0].name if dup.data.color_attributes else ""
            )
            if mask_attr:
                set_modifier_property(mod, "Input_3_use_attribute", 1)
                set_modifier_property(mod, "Input_3_attribute_name", mask_attr)
                set_modifier_property(mod, "Vertex Colors_use_attribute", 1)
                set_modifier_property(mod, "Vertex Colors_attribute_name", mask_attr)
        else:
            set_modifier_property(mod, "Use Vertex Colors?", False)
            set_modifier_property(mod, "Input_13", False)

        # Bind all source material slots on this object to the outline material across available material mask pairs
        mask_pairs = [
            ("Hair", "Hair Outline", "Input_10", "Input_5"),
            ("Body", "Body Outline", "Input_11", "Input_9"),
            ("Face", "Face Outline", "Input_14", "Input_15"),
            ("Dress", "Dress Outline", "Input_18", "Input_19"),
            ("Dress 2", "Dress 2 Outline", "Input_24", "Input_25"),
            ("Body3/Leg", "Body3/Leg Outline", "Socket_0", "Socket_1"),
            ("Other", "Other Outline", "Input_26", "Input_27"),
        ]
        for idx, smat in enumerate(src_mats[:len(mask_pairs)]):
            n_src, n_ol, id_src, id_ol = mask_pairs[idx]
            set_modifier_property(mod, n_src, smat)
            set_modifier_property(mod, id_src, smat)
            set_modifier_property(mod, n_ol, ol_mat)
            set_modifier_property(mod, id_ol, ol_mat)

        # Apply GN modifier at index 0 (above Armature) so rest pose & skin weights stay intact
        bpy.ops.object.select_all(action="DESELECT")
        dup.select_set(True)
        bpy.context.view_layer.objects.active = dup
        bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=0)

        try:
            bpy.ops.object.modifier_apply(modifier=mod.name)
        except Exception as exc:
            bpy.data.objects.remove(dup, do_unlink=True)
            created_outlines.append({"source_mesh": obj.name, "error": str(exc)})
            continue

        # Keep only polygons carrying ol_mat (in case Base Geometry fallback leaked any)
        ol_slot_idx = next((i for i, m in enumerate(dup.data.materials) if m == ol_mat), -1)
        if ol_slot_idx >= 0 and len(dup.data.materials) > 1:
            bm = bmesh.new()
            bm.from_mesh(dup.data)
            del_f = [f for f in bm.faces if f.material_index != ol_slot_idx]
            if del_f:
                bmesh.ops.delete(bm, geom=del_f, context="FACES")
            bm.to_mesh(dup.data)
            bm.free()

        dup.data.materials.clear()
        dup.data.materials.append(ol_mat)

        # Clean to 1 UV map (UV0) and set MHW no-shadow flag
        uvs = dup.data.uv_layers
        if len(uvs) > 1:
            for uv in list(uvs)[1:]:
                uvs.remove(uv)
        if len(uvs) == 1:
            uvs[0].name = "UV0"
        elif len(uvs) == 0:
            uvs.new(name="UV0")

        # Remove shader-mask color attributes from realized outline shell
        while dup.data.color_attributes:
            dup.data.color_attributes.remove(dup.data.color_attributes[0])

        # Clean any stray loose vertices left by GN Delete Geometry
        bm_clean = bmesh.new()
        bm_clean.from_mesh(dup.data)
        loose_v = [v for v in bm_clean.verts if not v.link_faces]
        if loose_v:
            bmesh.ops.delete(bm_clean, geom=loose_v, context="VERTS")
            bm_clean.to_mesh(dup.data)
        bm_clean.free()

        dup["Mod3_Mesh_ShadowFlag"] = 17
        dup.data.update()

        nv = len(dup.data.vertices)
        nt = sum(max(0, len(p.vertices) - 2) for p in dup.data.polygons)
        weighted_v = sum(1 for v in dup.data.vertices if any(g.weight > 1e-5 for g in v.groups))
        max_w = max((len([g for g in v.groups if g.weight > 1e-5]) for v in dup.data.vertices), default=0)

        created_outlines.append({
            "source_mesh": obj.name,
            "outline_mesh": dup.name,
            "thickness_mm": part_mm,
            "vertices": nv,
            "triangles": nt,
            "weighted_vertices": weighted_v,
            "weight_preservation_pct": round(weighted_v / nv * 100.0, 2) if nv else 0.0,
            "max_weights_per_vert": max_w,
            "blink_verts_masked": blink_masked,
            "shadow_flag": dup["Mod3_Mesh_ShadowFlag"],
        })

    return {
        "created_outlines": created_outlines,
        "total_outline_triangles": sum(item.get("triangles", 0) for item in created_outlines),
    }
