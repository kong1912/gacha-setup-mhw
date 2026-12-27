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

# Lining: every open single sheet but not the one with an inner layer; lace keeps its picture and its holes
linings = {c["source_mesh"]: c["triangles_with_own_picture"] for c in rep["cloth_lining"]["created_linings"]}
assert linings == {"Flap": 0, "Legs": 0, "Chest": 0, "Gear": 48}, linings
# ... right colour, seams and hem closed, facing inward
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


# ---------------------------------------------------------------------------
# Every game: same facts out of very different material files
# ---------------------------------------------------------------------------
from setup_wizard.mhw_integration import mhw_intake, mhw_materials, mhw_parts  # noqa: E402


def pack(name, materials, textures):
    root = work / name
    (root / "Textures").mkdir(parents=True)
    for mat, data in materials.items():
        (root / f"{mat}.json").write_text(json.dumps(data))
    for tex, img in textures.items():
        mhw_textures._save_image_rgba_u8(img, str(root / "Textures" / f"{tex}.png"))
    return str(root)


def unity(tex, shader="", **floats):
    return {"m_Shader": {"Name": shader}, "m_SavedProperties": {
        "m_TexEnvs": [{"first": k, "second": {"m_Texture": {"Name": v}}} for k, v in tex.items()], "m_Floats": floats}}


def unreal(tex, base=None, **par):
    return {"Textures": {k: f"/Game/X/{v}.{v}" for k, v in tex.items()},
            "Parameters": {"Properties": {"BasePropertyOverrides": base or {}}, **par}}


solid = np.full((8, 8, 4), 255, np.uint8)
veil = solid.copy()
veil[..., 3] = 90
facts = {}
for game, mats, texs in (
    ("GENSHIN_IMPACT", {
        "Avatar_Lady_Sword_Mira_Mat_Dress": unity({"_MainTex": "Mira_Dress"}, _MainTexAlphaUse=2, _SrcBlendMode=5,
                                                  _DstBlendMode=10, _CullMode=0),
        "Avatar_Lady_Sword_Mira_Mat_Hair": unity({"_MainTex": "Mira_Dress"}, _SrcBlendMode=1, _DstBlendMode=0,
                                                 _CullMode=2)}, {"Mira_Dress": veil}),
    ("HONKAI_STAR_RAIL", {
        "Nova_00_Mat_Body_Trans": unity({"_MainTex": "Nova_Body"}),
        "Mat_EyeShadow_00": unity({"_MainTex": "Nova_Body"}, "CRP_Character/EyeShadow")}, {"Nova_Body": solid}),
    ("HONKAI_IMPACT_3RD", {
        "Avatar_Io_C1_Material_Body": {"shader": "miHoYo_Character/Body_DualFace", "renderType": "Transparent",
                                       "baseAlpha": "Mask: glow", "floats": {},
                                       "textures": [{"slot": "_MainTex", "name": "Io_Body"}]}}, {"Io_Body": solid}),
    ("ARKNIGHTS_ENDFIELD", {
        "M_actor_ren_cloth_01": unity({"_BaseMap": "T_actor_ren_cloth_01_D", "_NormalMap": "T_actor_ren_cloth_01_N"},
                                      _SurfaceType=0, _AlphaClip=1, _AlphaClipThreshold=0.4, _CullMode=0)},
     {"T_actor_ren_cloth_01_D": solid, "T_actor_ren_cloth_01_N": solid}),
    ("WUTHERING_WAVES", {
        "MI_R2T1LinMd10011Face": unreal({"BaseMap": "T_R2T1LinMd10011Face_D"}),
        "MI_R2T1LinMd10011Up": unreal({"BaseMap": "T_R2T1LinMd10011Up_D", "NormalMap": "T_R2T1LinMd10011Up_N"}),
        "MI_R2T1LinMd10011Hair": unreal({"BaseMap": "T_R2T1LinMd10011Up_D"})},
     {"T_R2T1LinMd10011Face_D": solid, "T_R2T1LinMd10011Up_D": solid, "T_R2T1LinMd10011Up_N": normal}),
    ("SILVER_PALACE", {
        "MI_BoDefault_C_Hair01_A": unreal({"BaseMap": "T_BoDefault_Hair01_A_D", "MRA Map": "T_BoDefault_Hair01_A_MRA"},
                                          {"BlendMode": "BLEND_Masked"}),
        "MI_BoDefault_C_Body01_A": unreal({"BaseMap": "T_BoDefault_Hair01_A_D"}, {"BlendMode": "BLEND_Masked",
                                                                                "TwoSided": True})},
     {"T_BoDefault_Hair01_A_D": veil}),
):
    folder = pack(game, mats, texs)
    facts[game] = mhw_materials.load_material_metadata(folder)
    assert {m["game"] for m in facts[game].values()} == {game}, (game, [m["game"] for m in facts[game].values()])
    assert all(m["textures"]["main_d"] for m in facts[game].values()), game


def fact(game, name):
    return facts[game][name.lower()]


dress = fact("GENSHIN_IMPACT", "Avatar_Lady_Sword_Mira_Mat_Dress")
assert dress["surface"] == "blend" and dress["is_double_sided"] and not dress["is_weapon_material"]
assert fact("HONKAI_STAR_RAIL", "Nova_00_Mat_Body_Trans")["surface"] == "blend"
assert fact("HONKAI_STAR_RAIL", "Mat_EyeShadow_00")["surface"] == "overlay"
io = fact("HONKAI_IMPACT_3RD", "Avatar_Io_C1_Material_Body")
assert io["surface"] == "opaque" and io["is_double_sided"], "glow mask is no transparency"
ren = fact("ARKNIGHTS_ENDFIELD", "M_actor_ren_cloth_01")
assert ren["surface"] == "cut" and ren["floats"]["_Cutoff"] == 0.4 and not ren["normal_green_down"]
assert fact("WUTHERING_WAVES", "MI_R2T1LinMd10011Up")["normal_green_down"], "Unreal normal maps are green-down"
assert fact("SILVER_PALACE", "MI_BoDefault_C_Hair01_A")["surface"] == "opaque", "bangs fade is no cut-out"
assert fact("SILVER_PALACE", "MI_BoDefault_C_Body01_A")["surface"] == "cut"

# Normal maps: green flipped on request, X taken from the alpha channel when red is empty
nm = str(work / "nm.png")
mhw_textures.convert_normal_to_mhw_nm(str(work / "Textures" / "Cloth_N.png"), nm, flip_green=True)
assert tuple(mhw_textures._load_image_rgba_u8(nm)[0][3, 3, :3]) == (128, 55, 0)
packed = np.full((8, 8, 4), 255, np.uint8)
packed[..., 1], packed[::2, :, 3] = 128, 60
mhw_textures._save_image_rgba_u8(packed, str(work / "AG_N.png"))
assert mhw_textures.convert_normal_to_mhw_nm(str(work / "AG_N.png"), nm)["x_was_in_alpha"]
assert {int(v) for v in np.unique(mhw_textures._load_image_rgba_u8(nm)[0][..., 0])} == {60, 255}

# One mesh for the whole character is cut into face, hair and body; shadow layers and placeholders go
wuwa = facts["WUTHERING_WAVES"]
whole = tube("Whole", "MI_R2T1LinMd10011Up", "Bip001 Spine", 0.2, 0.0, 1.0, 0.1, 0.9)
for name in ("MI_R2T1LinMd10011Face", "MI_R2T1LinMd10011Hair", "Unassigned.001"):
    whole.data.materials.append(bpy.data.materials.new(name))
for p in whole.data.polygons:
    p.material_index = p.index % 4
kept, removed = mhw_parts.delete_hidden_layers([whole], wuwa)
assert kept == [whole] and [r["why"] for r in removed] == ["no material"] and len(whole.data.polygons) == 18
parts, _ = mhw_parts.split_combined_meshes(kept, wuwa)
assert {o.name: len(o.data.polygons) for o in parts} == {"Whole_Face": 6, "Whole_Hair": 6, "Whole_Body": 6}
for o in parts:
    mhw_outlines.remove_mesh_object(o)

# A veil gets an inside with its own picture, but no ink
for o in [o for o in bpy.context.scene.objects if o.type == "MESH"]:
    mhw_outlines.remove_mesh_object(o)
tube("Veil", "Avatar_Lady_Sword_Mira_Mat_Dress", "Flap_01", 0.25, 0.4, 0.9, 0.05, 0.95)
bpy.ops.mhw_gacha.run_zzz_mhw_prep(source_dir=str(work / "GENSHIN_IMPACT"), output_textures_dir=str(work / "out2"),
                                   report_output_path=str(work / "sum2.json"))
rep = json.loads((work / "sum2.json").read_text())
assert rep["game"] == "Genshin Impact" and rep["see_through"] == {"Avatar_Lady_Sword_Mira_Mat_Dress": 1.0}
assert not rep["outlines"]["created_outlines"] and "MHW_Outline_Veil" not in D
assert [m.name for m in D["Veil_InnerLining"].data.materials] == ["Avatar_Lady_Sword_Mira_Mat_Dress"]
assert (work / "out2" / "Mira_Dress_Soft_BML.png").exists()

# Materials come out matte; the picture's alpha is connected only where the game looks through it
bsdf = bpy.data.materials["Avatar_Lady_Sword_Mira_Mat_Dress"].node_tree.nodes["Principled BSDF"].inputs
assert bsdf["Roughness"].default_value == 1.0 and bsdf["Base Color"].links and bsdf["Alpha"].links
assert mhw_parts.set_up_base_materials([tube("Solid", "MI_R2T1LinMd10011Up", "Flap_01", 0.1, 0, 1, 0, 1)], wuwa) == {
    "MI_R2T1LinMd10011Up": "matte"}
assert not bpy.data.materials["MI_R2T1LinMd10011Up"].node_tree.nodes["Principled BSDF"].inputs["Alpha"].links

# Newer FModel files keep textures and settings at the top level
new = work / "NEW_LAYOUT"
new.mkdir()
(new / "MI_R2T1NewMd10011Up.json").write_text(json.dumps({
    "BlendMode": 1, "Scalars": {}, "Colors": {}, "Switches": {}, "Properties": {},
    "Textures": {"MainTex": {"ObjectName": "Texture2D'T_R2T1NewMd10011Up_D'", "ObjectPath": "x.0"}, "Mask": None}}))
write_png("T_R2T1NewMd10011Up_D.png", np.full((8, 8, 4), 128, np.uint8))
os.replace(work / "Textures" / "T_R2T1NewMd10011Up_D.png", new / "T_R2T1NewMd10011Up_D.png")
info = mhw_materials.load_material_metadata(str(new))["mi_r2t1newmd10011up"]
assert info["game"] == "WUTHERING_WAVES" and info["surface"] == "cut" and info["textures"]["main_d"]

# Face shapes: 17 plugin names, winks on one side only, own names in left and right halves accepted
from setup_wizard.mhw_integration import mhw_face_shapes  # noqa: E402

face = tube("Face", "MI_R2T1LinMd10011Face", "Flap_01", 0.08, 1.4, 1.6, 0, 1)
face.shape_key_add(name="Basis")
own = {o for o, _, _ in mhw_face_shapes.WUWA_RECIPE.values()} - {"E_Close"} | {"E_Close_L", "E_Close_R"}
for name in sorted(own):
    kb = face.shape_key_add(name=name, from_mix=False)
    for d in kb.data:
        if not name.startswith("E_Close") or (d.co.x > 0) == name.endswith("_L"):
            d.co.z -= 0.012 if name == "Aa" else 0.001
assert bpy.ops.mhw_gacha.make_face_shapes() == {"FINISHED"}
kbs = face.data.shape_keys.key_blocks
assert [k.name for k in kbs][1:] == list(mhw_face_shapes.WUWA_RECIPE)
drop = lambda name, sign: max(a.co.z - b.co.z for a, b in zip(kbs[0].data, kbs[name].data) if a.co.x * sign > 0.02)
assert abs(drop("ウィンク２", 1) - 0.001) < 1e-6 and drop("ウィンク２", -1) < 1e-6
assert abs(drop("あ", 1) - 0.012) < 1e-6, "a shape that is already big is not boosted"
assert abs(drop("う", 1) - 0.0015) < 1e-6, "a small one is"

# Eyes: only the round irises follow the eye bones, moved just far enough to stay in front of the whites
from setup_wizard.mhw_integration import mhw_eyes  # noqa: E402

helm = bpy.data.objects.new("helm", bpy.data.armatures.new("helm"))
bpy.context.scene.collection.objects.link(helm)
bpy.context.view_layer.objects.active = helm
bpy.ops.object.mode_set(mode="EDIT")
for bone, x, y, z in (("MhBone_004", 0, 0, 1.4), ("MhBone_315", 0.03, 0.0, 1.5), ("MhBone_328", -0.03, 0.0, 1.5)):
    eb = helm.data.edit_bones.new(bone)
    eb.head, eb.tail = (x, y, z), (x, y, z + 0.02)
bpy.ops.object.mode_set(mode="OBJECT")
verts, faces = [], []
for x in (0.03, -0.03):
    for half_w, half_h, y, n in ((0.018, 0.012, -0.079, 24), (0.009, 0.009, -0.080, 16)):
        faces.append(list(range(len(verts), len(verts) + n)))
        verts += [(x + half_w * np.cos(a), y, 1.5 + half_h * np.sin(a)) for a in np.linspace(0, 2 * np.pi, n, False)]
me = bpy.data.meshes.new("eye")
me.from_pydata(verts, [], faces)
me.materials.append(bpy.data.materials.new("MI_LinEye"))
eye = bpy.data.objects.new("eye", me)
bpy.context.scene.collection.objects.link(eye)
eye.shape_key_add(name="Basis")
try:
    bpy.ops.mhw_gacha.set_up_eyes()
    raise AssertionError("eyes without eye bones must be refused")
except RuntimeError as error:
    assert "Add Facial Bones" in str(error)
eye.parent = helm
assert bpy.ops.mhw_gacha.set_up_eyes() == {"FINISHED"}
iris = D["eye.001"]  # no other addition: the mod3 export reads the material from the name
assert len(eye.data.vertices) == 48 and len(iris.data.vertices) == 32
assert [g.name for g in eye.vertex_groups] == ["MhBone_004"]
for v in iris.data.vertices:
    weights = {iris.vertex_groups[g.group].name: round(g.weight, 3) for g in v.groups}
    assert weights == {"MhBone_004": 0.8, "MhBone_315" if v.co.x > 0 else "MhBone_328": 0.2}
    assert abs(v.co.y + 0.080) < 1e-6  # the irises stay where they were, or they are drawn over the eyelids
for v in eye.data.vertices:  # the whites make room instead
    assert eye.data.shape_keys.key_blocks[0].data[v.index].co == v.co
assert -0.079 < eye.data.vertices[0].co.y < -0.074

# A pack saved in an idle animation comes back to the pose it was skinned in
arm.pose.bones["Flap_01"].location = (0, 0, 1)
assert mhw_intake._clear_pose(bpy.context, arm) == 1 and arm.pose.bones["Flap_01"].location.length == 0
assert is_finger_bone("Bip001LFinger01") and not is_junk_mesh("Lady_Bow") and is_junk_mesh("Face_Mask")

# Bone templates: a skeleton gets one only when its names are spelled exactly the same
from setup_wizard.mhw_integration import mhw_bone_templates  # noqa: E402

for template in mhw_bone_templates.template_files():
    mappings = json.loads((Path(mhw_bone_templates.TEMPLATE_DIR) / template).read_text(encoding="utf-8"))["mappings"]
    mains = [entry["main"][0] for entry in mappings.values()]
    for names, expected in ((mains, template), ([n[:-1] + "_" + n[-1] for n in mains], None)):
        data = bpy.data.armatures.new("Template")
        skeleton = bpy.data.objects.new("Template", data)
        bpy.context.scene.collection.objects.link(skeleton)
        bpy.context.view_layer.objects.active = skeleton
        bpy.ops.object.mode_set(mode="EDIT")
        for n in names:
            data.edit_bones.new(n).tail = (0, 0, 1)
        bpy.ops.object.mode_set(mode="OBJECT")
        assert mhw_bone_templates.matching_template(skeleton) == expected

# A train below the feet is not the floor: the soles go to 0, and a character without one stays in place
for train, hangs in ((-0.8, 0.75), (-0.06, 0.0)):
    skeleton = bpy.data.objects.new("Train", bpy.data.armatures.new("Train"))
    dress = bpy.data.objects.new("Train_Mesh", bpy.data.meshes.new("Train_Mesh"))
    dress.data.from_pydata([(0, 0, -0.05), (0, 0, train), (0, 0, 1)], [], [])
    for obj in (skeleton, dress):
        bpy.context.scene.collection.objects.link(obj)
    dress.parent = skeleton
    dress.modifiers.new("Armature", "ARMATURE").object = skeleton
    dress.vertex_groups.new(name=mappings["foot_L"]["main"][0]).add([0], 1.0, "REPLACE")
    bpy.context.view_layer.update()
    assert abs(mhw_bone_templates.stand_on_floor(bpy.context, skeleton, mappings) - hangs) < 1e-5
    assert abs(skeleton.location.z - (0.05 if hangs else 0.0)) < 1e-5

# Physics: what a chain is follows from its body bone and where it hangs
from collections import Counter  # noqa: E402

from setup_wizard.mhw_integration import mhw_physics  # noqa: E402

try:
    bpy.ops.mhw_gacha.set_physics()
    raise AssertionError("a scene without chains must be refused")
except RuntimeError as error:
    assert "No physics chains" in str(error)
data = bpy.data.armatures.new("Hunter")
hunter = bpy.data.objects.new("Hunter", data)
bpy.context.scene.collection.objects.link(hunter)
bpy.context.view_layer.objects.active = hunter
bpy.ops.object.mode_set(mode="EDIT")
for name, z in (("MhBone_002", 0.2), ("MhBone_004", 0.5), ("MhBone_300", 0.6)):
    bone = data.edit_bones.new(name)
    bone.head, bone.tail = (0, 0, z), (0, 0, z + 0.1)
bpy.ops.object.mode_set(mode="OBJECT")


def chain(anchor, material, *points):
    return mhw_physics.Chain(None, hunter, ["b"] * len(points), [], anchor, np.array(points, float),
                             Counter({material: 1.0}))


chains = {
    "BANGS": chain(4, "MI_XBangs", (0, -11, 59), (0, -11, 52)),
    "SIDE_HAIR": chain(4, "MI_XHair", (8, 0, 55), (9, -4, 20)),
    "BACK_HAIR": chain(4, "MI_XHair", (0, 7, 55), (0, 12, 0)),
    "RIBBON": chain(4, "MI_XCloth", (0, 7, 55), (0, 12, 40)),
    "SLEEVE": chain(43, "MI_XCloth", (70, 5, 34), (72, 5, 30)),
    "STRAP": chain(16, "MI_XCloth", (10, 0, -97), (10, 0, -100)),
    "COAT": chain(2, "MI_XCloth", (12, -5, 21.6), (21, -4, -19)),
    "SKIRT": chain(2, "MI_XCloth", (0.5, -12, 12), (0.5, -14, -12)),
    "TIE": chain(2, "MI_XCloth", (0, -14, 31), (0, -15, 15)),
    "CHEST": chain(2, "MI_XBody", (5, -3, 27), (7, -18, 26)),
}
for kind, c in chains.items():
    assert mhw_physics.guess_kind(c, list(chains.values())) == kind, kind
assert mhw_physics.angle_limits(chains["SIDE_HAIR"], "SIDE_HAIR") == [2.0, 8.0]
# 10.07 cm from the ball centre to the nearest joint, less the joint radius and the clearance
assert abs(mhw_physics.head_ball_radius(hunter, [chains["BANGS"]]) - (math.hypot(9.5, 3.35) - 0.7)) < 0.01
# Check My Mod: a clean piece passes, each mistake is named
from setup_wizard.mhw_integration import mhw_check  # noqa: E402

assert [line[0] for line in mhw_check.check_scene(bpy.context.scene)] == ["FIX"]  # no armor pieces yet
piece = bpy.data.collections.new("f_body.mod3")
piece["~TYPE"] = "MHW_MOD3_COLLECTION"
bpy.context.scene.collection.children.link(piece)
me = bpy.data.meshes.new("part")
me.from_pydata([(0, 0, 0.5), (0.1, 0, 0.5), (0, 0, 0.6)], [], [(0, 1, 2)])
matte = bpy.data.materials.new("Lin_Face")
matte.use_nodes = True
rough = matte.node_tree.nodes["Principled BSDF"].inputs["Roughness"]
rough.default_value = 1.0
me.materials.append(matte)
part = bpy.data.objects.new("part", me)
piece.objects.link(part)
part.vertex_groups.new(name="MhBone_004").add([0, 1, 2], 1.0, "REPLACE")
part.modifiers.new("Armature", "ARMATURE").object = hunter
part.shape_key_add(name="Basis")
smile = part.shape_key_add(name="smile")
smile.value = 0.0


def to_fix():
    return " | ".join(what for level, what, _ in mhw_check.check_scene(bpy.context.scene) if level == "FIX")


def all_lines():
    return mhw_check.check_scene(bpy.context.scene)


assert to_fix() == ""
assert not any("bent" in what.lower() or "chain mark" in what.lower() for _, what, _ in all_lines())

# Bent skeleton: pose bones away from identity are reported as FIX
hunter.pose.bones["MhBone_004"].rotation_mode = "XYZ"
hunter.pose.bones["MhBone_004"].rotation_euler = (0.25, 0.0, 0.0)
bpy.context.view_layer.update()
bent_lines = [line for line in all_lines() if line[0] == "FIX" and "MhBone_004" in line[1]]
assert bent_lines and "Alt+G, Alt+R, Alt+S" in bent_lines[0][2], all_lines()
hunter.pose.bones["MhBone_004"].rotation_euler = (0.0, 0.0, 0.0)
bpy.context.view_layer.update()
assert to_fix() == ""

# Leftover chain marks: warn on hunter bones (< FIRST_PHYSICS_BONE), ignore physics bones
hunter.pose.bones["MhBone_300"]["chain_role"] = "head"
assert not any("chain mark" in what.lower() for _, what, _ in all_lines()), all_lines()
hunter.pose.bones["MhBone_004"]["chain_role"] = "branch_head"
mark_lines = [line for line in all_lines() if "chain mark" in line[1].lower()]
assert mark_lines and "MhBone_004" in mark_lines[0][1] and "MhBone_300" not in mark_lines[0][1], mark_lines
assert "Clear Mark" in mark_lines[0][2] and "Create Directly" in mark_lines[0][2], mark_lines
del hunter.pose.bones["MhBone_004"]["chain_role"]
assert not any("chain mark" in what.lower() for _, what, _ in all_lines()), all_lines()

rough.default_value, smile.value = 0.5, 1.0
part.vertex_groups[0].remove([0])
assert all(text in to_fix() for text in ("Shiny", "left switched on", "part (1 points)")), to_fix()
part.name = "Group_0_Sub_0__Old_Face"
assert "takes the material from the part's name" in to_fix(), to_fix()
part.name = "Group_0_Sub_0__Lin_Face.001"
assert "takes the material" not in to_fix(), to_fix()

# Physics on the hunter's own bones, and collisions in one piece only
messages = []
flop = mhw_physics.Chain(bpy.data.objects.new("flop", None), hunter, ["MhBone_006", "MhBone_300"], [], 5, np.zeros((2, 3)), Counter())
find_chains, mhw_check.find_chains = mhw_check.find_chains, lambda scene: [flop]
mhw_check.check_physics(bpy.context.scene, lambda *line: messages.append(line))
mhw_check.find_chains = find_chains
assert any("limbs will flop: MhBone_006" in what and "300" not in what and "Clear Mark" in how
           for _, what, how in messages), messages
for name, kinds in (("f_arm.ctc", ("MHW_CTC_CHAIN", "MHW_CCL_CAPSULE")), ("f_body.ctc", ("MHW_CTC_CHAIN",))):
    ctc = bpy.data.collections.new(name)
    ctc["~TYPE"] = "MHW_CTC_COLLECTION"
    for kind in kinds:
        thing = bpy.data.objects.new(kind, None)
        thing["~TYPE"] = kind
        ctc.objects.link(thing)
messages.clear()
mhw_check._check_collision_files(lambda *line: messages.append(line))
assert [(what, "f_arm.ctc" in how) for _, what, how in messages] == [("No body collisions in f_body.ctc", True)], messages
# The toolkit's default names differ only by Blender's copy number
messages.clear()
bpy.data.collections["f_arm.ctc"].name, bpy.data.collections["f_body.ctc"].name = "f_mesh.ctc", "f_mesh.ctc.001"
mhw_check._check_collision_files(lambda *line: messages.append(line))
assert [what for _, what, _ in messages] == ["No body collisions in f_mesh.ctc.001"], messages
# Check My Mod must not crash when Modding Toolkit / MHW Model Editor properties are missing
fake_chains = [mhw_physics.Chain(bpy.data.objects.new(f"fake_chain_{i}", None), hunter,
                                 ["MhBone_300"], [], 4, np.zeros((1, 3)), Counter()) for i in range(6)]
mhw_check.find_chains, saved_find_chains = (lambda scene: fake_chains), mhw_check.find_chains
messages.clear()
mhw_check.check_physics(bpy.context.scene, lambda *line: messages.append(line))
assert any("Modding Toolkit" in what and "Turn on Modding Toolkit" in how for _, what, how in messages), messages
no_ccl = bpy.data.objects.new("head_ball_without_settings", None)
no_ccl["~TYPE"] = "MHW_CCL_SPHERE"
no_ccl.constraints.new("COPY_LOCATION").subtarget = "MhBone_004"
bpy.context.scene.collection.objects.link(no_ccl)
mhw_check.find_chains = lambda scene: [fake_chains[0]]
messages.clear()
mhw_check.check_physics(bpy.context.scene, lambda *line: messages.append(line))
assert any("MHW Model Editor" in what for _, what, _ in messages), messages
bpy.data.objects.remove(no_ccl, do_unlink=True)
mhw_check.find_chains = saved_find_chains

# MHW mode saves the previous Disable Rigging value and restores it when turned off
rigger = bpy.context.scene.character_rigger_props
props = bpy.context.scene.mhw_mode_props
rigger.disable_rigging = False
props.enable_mhw_mode = False
props.enable_mhw_mode = True
assert rigger.disable_rigging is True
props.enable_mhw_mode = False
assert rigger.disable_rigging is False

assert bpy.ops.mhw_gacha.check_my_mod() == {"FINISHED"}

# Run MHW Prep writes textures to <source>/mhw_textures when no output folder is given
default_summary = work / "sum_default.json"
assert bpy.ops.mhw_gacha.run_zzz_mhw_prep(source_dir=str(work), report_output_path=str(default_summary)) == {"FINISHED"}
default_report = json.loads(default_summary.read_text())
assert default_report["textures"].get("texture_count", 0) > 0, default_report.get("textures")
assert (work / "mhw_textures" / "texconv_manifest.json").is_file()
print("PASS mhw_mode")
