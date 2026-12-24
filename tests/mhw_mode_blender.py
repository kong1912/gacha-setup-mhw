"""MHW mode checks on a small made-up character (no game files needed).

    blender -b --factory-startup --python-exit-code 1 --python tests/mhw_mode_blender.py
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import setup_wizard  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
setup_wizard.register()
from setup_wizard.mhw_integration import mhw_audit, mhw_outlines, mhw_textures  # noqa: E402
from setup_wizard.mhw_integration.mhw_names import is_finger_bone, is_junk_mesh  # noqa: E402

RED, BLACK, GREY = (200, 40, 40), (2, 2, 2), (90, 90, 90)
work = Path(tempfile.mkdtemp())
(work / "Materials").mkdir()
(work / "Textures").mkdir()


def write_png(name, rgba):
    mhw_textures._save_image_rgba_u8(rgba, str(work / "Textures" / name))


def write_material(name, tex, matcap=None, **floats):
    def slot(t):
        return {"m_Texture": {"IsNull": False, "Name": t}}
    envs = {"_MainTex": slot(tex + "_D"), "_LightTex": slot(tex + "_N")}
    if matcap:
        envs["_MatCapTex"] = slot(matcap)
    data = {"m_Name": name, "m_SavedProperties": {"m_TexEnvs": envs, "m_Floats": {
        "_Cull": 2.0, "_SrcBlend": 1.0, "_DstBlend": 0.0, "_AlphaClip": 0.0, **floats}}}
    (work / "Materials" / f"{name}.json").write_text(json.dumps(data))


# Cloth atlas: left half red skirt, right half grey; body atlas: left half black tights, right half black boots
cloth = np.full((64, 64, 4), 255, np.uint8)
cloth[:, :32, :3], cloth[:, 32:, :3] = RED, GREY
body = np.full((64, 64, 4), 255, np.uint8)
body[..., :3] = BLACK
lace = np.full((64, 64, 4), 255, np.uint8)
lace[:32, :, 3] = 0
normal = np.full((64, 64, 4), 255, np.uint8)
normal[..., :2] = (128, 200)
for stem, img in (("Cloth", cloth), ("Body", body), ("Lace", lace)):
    write_png(stem + "_D.png", img)
    write_png(stem + "_N.png", normal)
write_png("Eff_Matcap_Socks.png", body)
write_material("MAT_Cloth", "Cloth", _Cull=0.0)
write_material("MAT_Body", "Body", matcap="Eff_Matcap_Socks")
write_material("MAT_Lace", "Lace", _AlphaClip=1.0)

arm = bpy.data.objects.new("Armature", bpy.data.armatures.new("Armature"))
bpy.context.scene.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
for bone in ("Root", "Bip001 L Thigh", "Bip001 Spine", "Flap_01", "Tube_01"):
    eb = arm.data.edit_bones.new(bone)
    eb.head, eb.tail = (0, 0, 0), (0, 0, 0.1)
    if bone != "Root":
        eb.parent = arm.data.edit_bones["Root"]
bpy.ops.object.mode_set(mode="OBJECT")


def tube(name, material, bone, radius, z0, z1, u0, u1, x=0.0, wall=0.0, segs=24):
    """Open tube, cut into two halves with doubled vertices like a UV seam; ``wall`` adds an inner layer."""
    verts, faces, uvs = [], [], []
    for r, flip in ((radius, False),) + (((radius - wall, True),) if wall else ()):
        for half in (0, 1):
            base = len(verts)
            for s in range(segs // 2 + 1):
                a = 2 * math.pi * (half * segs // 2 + s) / segs
                for z, v in ((z0, 0.1), (z1, 0.9)):
                    verts.append((x + r * math.cos(a), r * math.sin(a), z))
                    uvs.append((u0 + (u1 - u0) * s / (segs / 2), v))
            for s in range(segs // 2):
                q = [base + 2 * s, base + 2 * s + 2, base + 2 * s + 3, base + 2 * s + 1]
                faces.append(q[::-1] if flip else q)
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    layer = me.uv_layers.new(name="UV0")
    for loop in me.loops:
        layer.data[loop.index].uv = uvs[loop.vertex_index]
    me.materials.append(bpy.data.materials.get(material) or bpy.data.materials.new(material))
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    obj.vertex_groups.new(name=bone).add(range(len(verts)), 1.0, "REPLACE")
    obj.modifiers.new("Armature", "ARMATURE").object = arm
    return obj


tube("Flap", "MAT_Cloth", "Flap_01", 0.25, 0.4, 0.9, 0.05, 0.45)                      # one sheet: needs an inside
tube("Tube", "MAT_Cloth", "Tube_01", 0.10, 1.0, 1.5, 0.55, 0.95, x=0.6, wall=0.004)    # already has one
tube("Legs", "MAT_Body", "Bip001 L Thigh", 0.08, 0.0, 0.8, 0.05, 0.45)                 # tights
tube("Chest", "MAT_Body", "Bip001 Spine", 0.12, 0.95, 1.4, 0.55, 0.95)                 # black, but no tights
tube("Gear", "MAT_Lace", "Bip001 Spine", 0.05, 1.5, 1.6, 0.05, 0.95)
tube("Hero_Outline", "MAT_Body", "Bip001 Spine", 0.13, 0.9, 1.4, 0.05, 0.95)           # game's own outline

out = work / "out"


def prep():
    bpy.ops.mhw_gacha.run_zzz_mhw_prep(source_dir=str(work), output_textures_dir=str(out),
                                       report_output_path=str(work / "sum.json"))
    return json.loads((work / "sum.json").read_text())


def shape():
    return {o.name: [tuple(round(c, 6) for c in v.co) for v in o.data.vertices]
            for o in bpy.context.scene.objects if o.type == "MESH"}


rep = prep()
D = bpy.data.objects

# Names
assert "Hero_Outline" not in D and "Gear" in D
assert is_finger_bone("MhBone_033") and not is_finger_bone("MhBone_066")
assert is_finger_bone("ring_01_l") and not is_finger_bone("EarRing_01")
assert not is_junk_mesh("Petal_01") and is_junk_mesh("Hero_Weapon01")

# Lining: only the single sheet, right colour, seams and hem closed, facing inward
assert [c["source_mesh"] for c in rep["cloth_lining"]["created_linings"]] == ["Flap"], rep["cloth_lining"]
lining = D["Flap_InnerLining"].data
assert all(p.normal.x * p.center.x + p.normal.y * p.center.y < 0 for p in lining.polygons), "faces outward"
assert all(0.2494 < math.hypot(v.co.x, v.co.y) < 0.2501 for v in lining.vertices), "inset"
by_pos = {}
for v in D["Flap"].data.vertices:
    by_pos.setdefault(tuple(round(c, 5) for c in v.co), []).append(v.index)
parents = mhw_outlines.shell_parent_indices(D["Flap"], D["Flap_InnerLining"])
place = {p: lining.vertices[i].co for i, p in enumerate(parents)}
assert all((place[g[0]] - place[i]).length < 1e-6 for g in by_pos.values() for i in g), "lining seam open"
img = bpy.data.images["MHW_Cloth_InnerLining_BML"]
px = np.array(img.pixels[:]).reshape(img.size[1], img.size[0], 4)
u, v = lining.uv_layers[0].data[0].uv
got = px[int(v * img.size[1]), int(u * img.size[0]), :3] * 255
assert np.allclose(got, np.array(RED) * 0.75, atol=2), got

# Outlines: exact thickness, closed at seams
hull = D["MHW_Outline_Flap"].data
assert all(abs(math.hypot(v.co.x, v.co.y) - 0.25185) < 3e-5 for v in hull.vertices)
assert "MHW_Outline_Flap_InnerLining" not in D

# Textures
man = {t["file"]: t["stats"] for t in rep["textures"]["manifest"]["textures"]}
bml = mhw_textures._load_image_rgba_u8(str(out / "Body_BML.png"))[0]
assert bml[32, 16, 0] > 25 and bml[32, 48, 0] == 2, "only the legs get brighter"
assert mhw_textures._load_image_rgba_u8(str(out / "Cloth_NM.png"))[0][5, 5, 1] == 200, "green must not flip"
cut = mhw_textures._load_image_rgba_u8(str(out / "Lace_Cut_BML.png"))[0][..., 3]
assert cut.min() == 0 and cut.max() == 255
assert {"MHW_Outline_BML.png", "MHW_Cloth_InnerLining_BML.png"} <= set(man)

# Running prep again changes nothing; weight edits are noticed and synced
before = shape()
prep()
assert shape() == before
D["Flap"].vertex_groups.new(name="Bip001 Spine").add(range(10), 1.0, "REPLACE")
shells = [D["MHW_Outline_Flap"], D["Flap_InnerLining"]]
assert not any(mhw_outlines.shell_matches_source(s) for s in shells)
bpy.ops.mhw_gacha.sync_face_outline_weights()
assert all(mhw_outlines.shell_matches_source(s) for s in shells)

# Audit: open steps are not failures, root weights are reported
audit = mhw_audit.audit_mhw_readiness()
assert not audit["blockers"] and audit["todo"], audit["blockers"]
D["Chest"].vertex_groups.new(name="Root").add([0], 0.001, "ADD")
assert mhw_audit.audit_mhw_readiness()["skinning_audit"]["root_bone_verts"] == {"Chest": 1}
print("PASS mhw_mode")
