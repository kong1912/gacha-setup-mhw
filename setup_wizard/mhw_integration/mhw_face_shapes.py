"""Turn a Wuthering Waves face into the 17 face shapes the MHW face plugin looks for.

The plugin (ShapeKeySystem-World) finds shapes by their MikuMikuDance names. Wuthering Waves uses its own
names and strengths, so every new shape is a mix of the character's own ones. The same mix goes on the
face outline, so the line around the chin follows the mouth.
"""

import bpy
import numpy as np
from bpy.types import Operator

from .mhw_names import OUTLINE_PREFIX

# New name: (the character's own shape, strength, side). Side "L"/"R" keeps only that half of the face.
WUWA_RECIPE = {
    "ウィンク２": ("E_Close", 1.0, "L"),
    "ｳｨﾝｸ２右": ("E_Close", 1.0, "R"),
    "びっくり": ("E_Stare", 1.0, None),
    "じと目": ("E_Insipid", 1.0, None),
    "下瞼上げ": ("E_Focus", 1.0, None),
    "あ": ("Aa", 1.5, None),
    "う": ("U", 1.5, None),
    "口角上げ左": ("M_Smile_L", 1.6, None),
    "口角上げ右": ("M_Smile_R", 1.6, None),
    "口角下げ左": ("M_Ennui_L", 1.6, None),
    "口角下げ右": ("M_Ennui_R", 1.6, None),
    "口横広げ": ("I", 1.5, None),
    "口横狭く": ("M_O", 0.35, None),
    "上": ("B_Up_Add", 1.0, None),
    "下": ("B_Down_Add", 1.0, None),
    "困る": ("B_Sad", 1.0, None),
    "怒り": ("B_Anger", 1.0, None),
}
# Boosted shapes stop growing at this movement (mm), the size tested in game on Chisa. Characters whose own
# shape is already that big keep it as it is: Anna's open mouth would push its inside through the chin.
FULL_SIZE_MM = {"Aa": 8.2, "U": 4.0, "I": 5.1, "M_Smile_L": 3.3, "M_Smile_R": 3.3, "M_Ennui_L": 1.6, "M_Ennui_R": 1.6}
BLINKS = {"ウィンク２": 1, "ｳｨﾝｸ２右": -1}  # her left side is +X
IRIS_BACK_M = 0.004  # the eyes sink this far while closing, so they never poke through the lid
SIDE_BLEND_M = 0.006  # width of the soft border between the left and the right half


def _coords(kb):
    co = np.empty(len(kb.data) * 3, np.float32)
    kb.data.foreach_get("co", co)
    return co.reshape(-1, 3)


def _own_shape(blocks, name):
    """The shapes that make up ``name``: itself, or its left and right halves."""
    if name in blocks:
        return [name]
    halves = [name + "_L", name + "_R"]
    return halves if all(h in blocks for h in halves) else []


def missing_shapes(obj):
    """The character's own shapes the recipe needs and ``obj`` does not have."""
    blocks = obj.data.shape_keys.key_blocks if obj.data.shape_keys else {}
    return sorted({own for own, _, _ in WUWA_RECIPE.values() if not _own_shape(blocks, own)})


def _eye_vertices(me):
    """Mask of the vertices that belong only to the eyeball material."""
    eye_slots = {i for i, m in enumerate(me.materials) if m and m.name.split(".")[0].lower().endswith("eye")}
    eye, other = np.zeros(len(me.vertices), bool), np.zeros(len(me.vertices), bool)
    for p in me.polygons:
        (eye if p.material_index in eye_slots else other)[list(p.vertices)] = True
    return eye & ~other


def recipe_strengths(face):
    """Strength of every new shape, measured on the face so that the outline can use the same numbers."""
    blocks = face.data.shape_keys.key_blocks
    rest = _coords(blocks[0])
    strengths = {}
    for name, (own, boost, _) in WUWA_RECIPE.items():
        if own in FULL_SIZE_MM:
            move = sum(_coords(blocks[part]) - rest for part in _own_shape(blocks, own))
            size = float(np.linalg.norm(move, axis=1).max()) * 1000.0
            boost = min(boost, max(1.0, FULL_SIZE_MM[own] / max(size, 1e-6)))
        strengths[name] = boost
    return strengths


def make_face_shapes(obj, strengths):
    """Replace the shapes of one mesh with the 17 named ones. Shapes that do not move the mesh are skipped."""
    me = obj.data
    blocks = me.shape_keys.key_blocks
    rest = _coords(blocks[0])
    t = np.clip(rest[:, 0] / SIDE_BLEND_M * 0.5 + 0.5, 0.0, 1.0)
    left = (t * t * (3.0 - 2.0 * t))[:, None]
    eyes = _eye_vertices(me)

    made = {}
    for name, (own, _, side) in WUWA_RECIPE.items():
        move = np.zeros_like(rest)
        for part in _own_shape(blocks, own):
            move += _coords(blocks[part]) - rest
        move *= strengths[name]
        if side:
            move *= left if side == "L" else 1.0 - left
        if name in BLINKS:
            move[eyes & (rest[:, 0] * BLINKS[name] > 0), 1] += IRIS_BACK_M  # the face looks towards -Y
        if len(move) and np.abs(move).max() > 1e-5:
            made[name] = rest + move

    obj.show_only_shape_key = False
    obj.active_shape_key_index = 0
    for kb in list(blocks)[1:]:
        obj.shape_key_remove(kb)
    for name, co in made.items():
        kb = obj.shape_key_add(name=name, from_mix=False)
        kb.data.foreach_set("co", co.ravel())
        kb.value = 0.0
    me.update()
    return list(made)


class MHW_OT_MakeFaceShapes(Operator):
    """Turn the character's own face shapes into the 17 shapes the MHW face plugin uses"""
    bl_idname = "mhw_gacha.make_face_shapes"
    bl_label = "Make MHW Face Shapes"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        meshes = [o for o in context.scene.objects if o.type == "MESH" and o.data.shape_keys]
        faces = [o for o in meshes if not o.name.startswith(OUTLINE_PREFIX) and not missing_shapes(o)]
        if not faces:
            done = any("ウィンク２" in o.data.shape_keys.key_blocks for o in meshes)
            self.report({"ERROR"}, "The face already has the MHW shapes." if done else
                        "No Wuthering Waves face shapes found. Run MHW Prep first; other games are not supported yet.")
            return {"CANCELLED"}
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        pairs = [(f, [o for o in meshes if o.name.startswith(OUTLINE_PREFIX + f.name)]) for f in faces]
        outlines = [o for _, own in pairs for o in own]
        shared = [o.name for o in faces + outlines if o.data.users > 1]
        if shared:
            self.report({"ERROR"}, f"{shared[0]} shares its mesh with another object. Make it single-user first.")
            return {"CANCELLED"}
        counts = {}
        for face, own_outlines in pairs:
            strengths = recipe_strengths(face)
            for o in [face] + own_outlines:
                counts[o.name] = len(make_face_shapes(o, strengths))
        print("[MHW Mode] Face shapes:", counts)
        self.report({"INFO"}, f"{counts[faces[0].name]} MHW face shapes made"
                              + (", the face outline follows them." if outlines else "."))
        return {"FINISHED"}


def register_face_shapes():
    bpy.utils.register_class(MHW_OT_MakeFaceShapes)


def unregister_face_shapes():
    bpy.utils.unregister_class(MHW_OT_MakeFaceShapes)
