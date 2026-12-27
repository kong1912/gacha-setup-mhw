# SPDX-License-Identifier: GPL-3.0-or-later
"""Check My Mod: looks for the mistakes that broke earlier ports, before anything is exported.

It only reads the scene. Every line says what is wrong and which button or setting puts it right. It cannot see what
only the game shows (cloth through skin, colours, how far a blink closes) and it does not open exported files.
"""

import re
from collections import Counter

import bpy
from bpy.types import Operator

from .mhw_physics import FIRST_PHYSICS_BONE, HEAD_BONE, _bone_id, _head_balls, find_chains, guess_kind

FIX, LOOK, GOOD = "FIX", "LOOK", "GOOD"
ICONS = {FIX: "CANCEL", LOOK: "INFO", GOOD: "CHECKMARK"}
OUTLINE_SURFACE = 17  # second Surface Coef number that draws one side only; with 225 the dark shell covers the skin
MAX_BONES, MAX_VERTICES = 255, 65535  # per piece and per mesh in a mod3 file
BLOCKED_BONES = range(247, 255)  # numbers the game uses itself
HEAD_HEIGHT = 0.496  # m above the hips on the hunter skeleton
POSE_TOLERANCE = 0.0001  # max entry difference from identity on pose bone matrix_basis
_OUTLINE = re.compile(r"Out(Body|Face|Hair)(\.\d+)?$")
_SEE_THROUGH = re.compile(r"alpha|sheer|veil|lace|trans", re.I)
_EYE = re.compile(r"eye(\.\d+)?$", re.I)


def _base(name):
    """A material's name without Blender's copy number."""
    return re.sub(r"\.\d{3}$", "", name)


def _names(items, limit=3):
    items = list(dict.fromkeys(items))
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _pieces():
    """``{mod3 collection: its meshes}``."""
    pieces = {}
    for col in bpy.data.collections:
        if col.get("~TYPE") == "MHW_MOD3_COLLECTION" or col.name.split(".")[-1] == "mod3" or ".mod3." in col.name:
            meshes = [o for o in col.objects if o.type == "MESH" and len(o.data.vertices)]
            if meshes:
                pieces[col] = meshes
    return pieces


def _armature_of(obj):
    return next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object), None)


def _principled(mat):
    if not mat or not mat.use_nodes:
        return None
    return next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)


def check_skeleton(pieces, add):
    """Every point must follow a hunter bone, or it stays behind at the hips or is dropped."""
    lost, foreign, missing = [], Counter(), []
    armatures = {}
    for col, meshes in pieces.items():
        for obj in meshes:
            arm = _armature_of(obj)
            if arm is None:
                missing.append(obj.name)
                continue
            armatures[arm.name] = (arm, col)
            names = [g.name for g in obj.vertex_groups]
            bones = arm.data.bones
            loose = 0
            for v in obj.data.vertices:
                total = 0.0
                for g in v.groups:
                    if g.weight <= 0.0:
                        continue
                    if names[g.group] in bones and _bone_id(names[g.group]) is not None:
                        total += g.weight
                    elif names[g.group] in bones or names[g.group].startswith("MhBone_"):
                        foreign[names[g.group]] += 1
                loose += total <= 0.001
            if loose:
                lost.append(f"{obj.name} ({loose} points)")
    if missing:
        add(FIX, f"Not on a skeleton: {_names(missing)}", "Parent the mesh to the armature of its piece")
    if lost:
        add(FIX, f"Points that follow no hunter bone: {_names(lost)}", "Give them the weights of the part next to them")
    if foreign:
        add(FIX, f"Weights on bones the game does not have: {_names(foreign)}",
            "Run One-Click Convert World Model, then Rename Physics Bones")
    if not missing and not lost and not foreign:
        add(GOOD, "Every point follows a hunter bone")

    for arm, col in armatures.values():
        if len(arm.data.bones) > MAX_BONES:
            add(FIX, f"{col.name} has {len(arm.data.bones)} bones, the limit is {MAX_BONES}",
                "Rename Physics Bones again, or simplify the chains")
        head = arm.data.bones.get(HEAD_BONE)
        if head and abs((arm.matrix_world @ head.head_local).z - HEAD_HEIGHT) > 0.03:
            add(FIX, f"{arm.name}: the head is not at the height of the hunter's head",
                "Run One-Click Convert World Model on the character")
        if arm.pose:
            bent = [pb.name for pb in arm.pose.bones
                    if any(abs(pb.matrix_basis[r][c] - (1.0 if r == c else 0.0)) > POSE_TOLERANCE
                           for r in range(4) for c in range(4))]
            if bent:
                add(FIX, f"{arm.name}: skeleton is bent, export bakes the pose into the mesh: {_names(bent)}",
                    "Pose Mode, A, Alt+G, Alt+R, Alt+S")
            marks = [pb.name for pb in arm.pose.bones
                     if pb.get("chain_role") and _bone_id(pb.name) is not None and _bone_id(pb.name) < FIRST_PHYSICS_BONE]
            if marks:
                add(LOOK, f"{arm.name}: leftover chain marks on hunter bones: {_names(marks)}",
                    "Pose Mode, A, Clear Mark, then One-Click Create Chain with 'Create Directly' ticked")
    for obj in (o for meshes in pieces.values() for o in meshes):
        if len(obj.data.vertices) > MAX_VERTICES:
            add(FIX, f"{obj.name} has {len(obj.data.vertices)} points, the limit is {MAX_VERTICES}",
                "Separate it into two meshes")


def check_materials(pieces, add):
    """Shiny skin, solid lace and the black body were all material settings."""
    mats = {m for meshes in pieces.values() for o in meshes for m in o.data.materials if m}
    shiny, solid = [], []
    for mat in mats:
        node = _principled(mat)
        if node is None:
            continue
        rough = node.inputs["Roughness"]
        if not rough.is_linked and rough.default_value < 0.9:
            shiny.append(_base(mat.name))
        if _SEE_THROUGH.search(mat.name) and not node.inputs["Alpha"].is_linked:
            solid.append(_base(mat.name))
    if shiny:
        add(FIX, f"Shiny like plastic in game: {_names(sorted(shiny))}",
            "Set Roughness to 1.0, then run the MRL3 Generator again")
    else:
        add(GOOD, "Materials are matte")
    if solid:
        add(LOOK, f"Maybe see-through, but drawn solid: {_names(sorted(solid))}",
            "If it is lace or a veil: connect the picture's Alpha to the shader's Alpha")

    misnamed = [o.name for meshes in pieces.values() for o in meshes
                if "__" in o.name and o.data.materials and o.data.materials[0]
                and _base(o.name.split("__", 1)[1]) != _base(o.data.materials[0].name)]
    if misnamed:
        add(FIX, f"The export takes the material from the part's name, and it differs: {_names(misnamed)}",
            "Select the parts and press Rename Meshes in MHW Model Editor")

    entries = [o for o in bpy.data.objects if o.get("~TYPE") == "MHW_MRL3_MATERIAL" and o.users_collection
               and hasattr(o, "mhw_mrl3_material")]
    if not entries:
        hidden = [o.name for meshes in pieces.values() for o in meshes if o.hide_get()]
        if hidden:
            add(FIX, f"Hidden parts: {_names(hidden)}", "Press Alt+H before the MRL3 Generator, it skips hidden parts")
        add(LOOK, "No game materials yet", "Run the MRL3 Generator for every piece, then check again")
        return

    mixed = [o.name for meshes in pieces.values() for o in meshes if len({m for m in o.data.materials if m}) > 1]
    if mixed:
        add(FIX, f"Several materials in one mesh, so parts get the wrong picture: {_names(mixed)}",
            "Press Alt+H, then run the MRL3 Generator again for that piece")
    by_piece = {}
    for o in entries:
        by_piece.setdefault(re.sub(r"\.mrl3", "", o.users_collection[0].name), []).append(o.mhw_mrl3_material)
    absent, double = [], []
    for col, meshes in pieces.items():
        have = Counter(m.materialName for m in by_piece.get(re.sub(r"\.mod3", "", col.name), []))
        absent += [f"{_base(m.name)} ({col.name})" for o in meshes for m in o.data.materials
                   if m and _base(m.name) not in have]
        double += [n for n, count in have.items() if count > 1]
    if absent:
        add(FIX, f"No game material for: {_names(absent)}", "Run the MRL3 Generator for that piece")
    if double:
        add(FIX, f"Game material made twice: {_names(double)}", "Delete the extra copy in the .mrl3 collection")
    if not (mixed or absent or double):
        add(GOOD, "Every part has its game material")

    outlines = [o.mhw_mrl3_material for o in entries if _OUTLINE.search(o.mhw_mrl3_material.materialName)]
    wrong = [m.materialName for m in outlines if m.surfaceCoef[1] != OUTLINE_SURFACE]
    if wrong:
        add(FIX, f"Outline drawn from both sides, she turns black: {_names(sorted(wrong))}",
            f"Set the second Surface Coef number from 225 to {OUTLINE_SURFACE}, in every piece")
    elif outlines:
        add(GOOD, "Outlines are drawn from one side only")


def check_face(pieces, add):
    keyed = [o for meshes in pieces.values() for o in meshes if o.data.shape_keys]
    moved = [f"{o.name}: {k.name}" for o in keyed for k in o.data.shape_keys.key_blocks[1:]
             if abs(k.value) > 0.001 and not k.mute]
    if moved:
        add(FIX, f"Face shape left switched on: {_names(moved)}", "Set its value back to 0, or she wears it all the time")

    faces = [o for meshes in pieces.values() for o in meshes
             if any(m and _base(m.name).lower().endswith("face") and not _OUTLINE.search(m.name)
                    for m in o.data.materials)]
    if not faces:
        add(LOOK, "No face in any .mod3 collection", "Put the face in the helm piece")
        return
    if any(o.data.shape_keys and len(o.data.shape_keys.key_blocks) > 1 for o in faces):
        add(GOOD, "The face has its shapes")
        still = [o.name for meshes in pieces.values() for o in meshes if not o.data.shape_keys
                 and any(m and re.search(r"OutFace", m.name) for m in o.data.materials)]
        if still:
            add(FIX, f"The face outline has no shapes, so it stays behind when she blinks: {_names(still)}",
                "Press Make MHW Face Shapes before Convert")
    else:
        add(FIX, "The face has no shapes: no blinking, no expressions", "Press Make MHW Face Shapes before Convert")

    eyes = [o for meshes in pieces.values() for o in meshes
            if any(m and _EYE.search(_base(m.name)) for m in o.data.materials)]
    if eyes and not any(g.name in {"MhBone_315", "MhBone_328"} for o in eyes for g in o.vertex_groups):
        add(LOOK, "The eyes do not look around", "Press Make Eyes Look Around")


def check_physics(scene, add):
    chains = find_chains(scene)
    if not chains:
        add(LOOK, "No cloth or hair physics", "Rename Physics Bones, One-Click Create Chain, Set Cloth and Hair Physics")
        return
    blocked = [b for c in chains for b in c.bones if _bone_id(b) in BLOCKED_BONES]
    if blocked:
        add(FIX, f"Physics on bone numbers the game keeps for itself: {_names(blocked)}", "Run Rename Physics Bones again")
    limbs = [b for c in chains for b in c.bones if _bone_id(b) is not None and _bone_id(b) < FIRST_PHYSICS_BONE]
    if limbs:
        add(FIX, f"Physics on the hunter's own bones, limbs will flop: {_names(limbs)}",
            "Delete the CTC chains, then Pose Mode, A, Clear Mark, then One-Click Create Chain with 'Create Directly' ticked")
    missing = [c.obj.name for c in chains if not hasattr(c.obj, "mhw_ctc_chain")]
    if missing:
        add(FIX, f"Physics settings cannot be checked: Modding Toolkit is not enabled ({_names(missing)})",
            "Turn on Modding Toolkit in Edit > Preferences > Add-ons, then check again")
    elif len(chains) > 5 and len({round(c.obj.mhw_ctc_chain.Gravity[1], 3) for c in chains}) == 1:
        add(FIX, "All chains still have the same settings", "Press Set Cloth and Hair Physics")
    else:
        add(GOOD, f"{len(chains)} cloth and hair chains have their settings")
    if not any(o.get("~TYPE") == "MHW_CCL_CAPSULE" for o in scene.objects):
        add(FIX, "No body collisions, cloth falls through the body", "Press Create Full Body Collisions")
    else:
        _check_collision_files(add)

    bangs = [c for c in chains if (c.obj.get("mhw_physics_kind") or guess_kind(c, chains)) == "BANGS"]
    balls = _head_balls(scene)
    if bangs and not balls:
        add(FIX, "Nothing keeps the bangs out of the face", "Press Add Head Ball")
    for ball in balls:
        if not hasattr(ball, "mhw_ccl_collision"):
            add(FIX, f"Collision settings cannot be checked on {ball.name}: MHW Model Editor is not enabled",
                "Turn on MHW Model Editor in Edit > Preferences > Add-ons, then check again")
            continue
        settings = ball.mhw_ccl_collision
        if any(abs(a - b) > 0.01 for a, b in zip(settings.StartColOffset, 100 * settings.EndColOffset)):
            add(FIX, "The head ball would be exported with a wrong end point", "Press Add Head Ball again")
        elif bangs:
            add(GOOD, "The head ball is in place")


def _check_collision_files(add):
    """Every piece reads its own ccl file, but Create Full Body Collisions fills only the active collection."""
    holds = {}
    for col in bpy.data.collections:
        if col.get("~TYPE") == "MHW_CTC_COLLECTION":
            types = {o.get("~TYPE") for o in col.all_objects}
            if "MHW_CTC_CHAIN" in types:
                holds[col.name] = "MHW_CCL_CAPSULE" in types
    without = [name for name, has in holds.items() if not has]
    source = next((name for name, has in holds.items() if has), None)
    if source and without:
        add(LOOK, f"No body collisions in {_names(without)}",
            f"After the export, copy the .ccl file of {source} next to it and give it that piece's name")


def check_scene(scene):
    """``[(level, what, how to put it right)]``, the worst first."""
    lines = []

    def add(level, what, how=""):
        lines.append((level, what, how))

    pieces = _pieces()
    if not pieces:
        add(FIX, "No armor pieces found", "Run One-Click Convert World Model and Rename Physics Bones first")
        return lines
    check_skeleton(pieces, add)
    check_materials(pieces, add)
    check_face(pieces, add)
    check_physics(scene, add)
    return sorted(lines, key=lambda line: (FIX, LOOK, GOOD).index(line[0]))


class MHW_OT_CheckMyMod(Operator):
    """Look for the mistakes that broke earlier mods and say how to put them right. Changes nothing"""
    bl_idname = "mhw_gacha.check_my_mod"
    bl_label = "Check My Mod"
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        self.lines = check_scene(context.scene)
        return context.window_manager.invoke_props_dialog(self, width=800)

    def draw(self, context):
        col = self.layout.column()
        for level, what, how in self.lines:
            col.label(text=what, icon=ICONS[level])
            if how:
                col.label(text=how, icon="BLANK1")
        col.separator()
        col.label(text="This cannot see everything. Always test in the game too.")

    def execute(self, context):
        lines = getattr(self, "lines", None) or check_scene(context.scene)
        count = Counter(level for level, _, _ in lines)
        for level, what, how in lines:
            print(f"[MHW Check] {level}: {what}" + (f" -> {how}" if how else ""))
        if count[FIX]:
            self.report({"WARNING"}, f"Check My Mod: {count[FIX]} to fix, {count[LOOK]} to look at.")
        else:
            self.report({"INFO"}, f"Check My Mod: nothing to fix, {count[LOOK]} to look at.")
        return {"FINISHED"}


def register_check():
    bpy.utils.register_class(MHW_OT_CheckMyMod)


def unregister_check():
    bpy.utils.unregister_class(MHW_OT_CheckMyMod)
