"""Cloth and hair settings by material, on the chains that MHW Model Editor / Modding Toolkit made.

New chains all start with the same default numbers, so hair, a skirt and a tie would swing the same way.
``mhw_gacha.set_physics`` works out what every chain is and gives it the numbers of that material.
``mhw_gacha.add_head_ball`` adds the invisible ball that keeps the bangs out of the face.

All lengths in this file are centimetres; the hunter stands on the origin of the MHW scene and looks towards -Y.
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import bpy
import numpy as np
from bpy.props import EnumProperty
from bpy.types import Operator

from .mhw_names import is_generated_shell

HEAD_BONE = "MhBone_004"
CHEST_BONE = "MhBone_002"
HIP_BONES = {0, 1, 13}
WAIST_HEIGHT = 16.0  # cm above the hips: cloth on the spine that starts lower is a skirt, not a coat
HEAD_BONES = {3, 4}
ARM_BONES = {6, 7, 8, 10, 11, 12} | set(range(31, 150))  # with the fingers
LEG_BONES = set(range(14, 31)) - {13}
FIRST_PHYSICS_BONE = 150

# kind: label, gravity, damping, follow, spring, angle limit (degrees), joint radius.
# Numbers of the Wuthering Waves character that was tested in game (Chisa, December 2026).
KINDS = {
    "BANGS": ("Bangs", -1.2, 0.5, 0.2, 0.2, 6, 0.6),
    "SIDE_HAIR": ("Side Hair", -1.4, 0.42, 0.45, 0.14, 12, 1.0),
    "BACK_HAIR": ("Back Hair", -1.6, 0.42, 0.45, 0.12, 12, 1.2),
    "RIBBON": ("Hair Ribbon", -2.5, 0.45, 0.05, 0.14, 12, 0.8),
    "CHEST": ("Chest", 0.0, 0.14, 0.0, 0.06, 12, 1.5),
    "SKIRT": ("Skirt", -2.0, 0.28, -0.1, 0.06, 30, 2.0),
    "COAT": ("Coat", -3.5, 0.5, 0.05, 0.08, 13, 1.8),
    "SLEEVE": ("Sleeve", -2.5, 0.5, 0.05, 0.1, 18, 1.2),
    "COLLAR": ("Collar", -3.0, 0.6, 0.05, 0.15, 8, 1.2),
    "TIE": ("Tie", -4.0, 0.5, 0.05, 0.08, 18, 1.0),
    "STRAP": ("Strap", -7.0, 0.55, 0.08, 0.08, 14, 1.2),
}
_HAIR = re.compile(r"hair", re.I)
_SHELL = re.compile(r"^MHW_|_Out(Body|Face|Hair)(\.\d+)?$")
_BANGS = re.compile(r"bang|fringe", re.I)

BALL_OFFSET = (0.0, 5.65, 1.5)  # sideways, up, forward from the head bone (cm), as in the tested version
BALL_END_OFFSET = tuple(v / 100 for v in BALL_OFFSET)  # MHW Model Editor writes a ball's hidden end 100 times too far
BALL_CLEARANCE = 0.1  # between the ball and the surface of the bang joints at rest, as in the tested version


@dataclass
class Chain:
    obj: bpy.types.Object
    armature: bpy.types.Object
    bones: list
    nodes: list
    anchor: int
    points: np.ndarray
    materials: Counter = field(default_factory=Counter)

    @property
    def start(self):
        return self.points[0]

    @property
    def end(self):
        return self.points[-1]


def bone_point(armature, name):
    return np.array(armature.matrix_world @ armature.data.bones[name].head_local) * 100.0


def _is_shell(obj):
    """Outlines and linings, also after Modding Toolkit renamed the object after its material."""
    mats = [m.name for m in obj.data.materials if m]
    return is_generated_shell(obj.name) or bool(mats) and all(_SHELL.search(m) for m in mats)


def _bone_id(name):
    match = re.match(r"MhBone_(\d+)$", name)
    return int(match.group(1)) if match else None


def _material_shares(armatures):
    """``{(armature name, bone name): Counter(material: weight)}`` for the character's own meshes."""
    shares = defaultdict(Counter)
    for obj in bpy.data.objects:
        if obj.type != "MESH" or _is_shell(obj):
            continue
        arm = next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object), obj.parent)
        if arm not in armatures:
            continue
        me = obj.data
        names = [g.name for g in obj.vertex_groups]
        material_of = {}
        for p in me.polygons:
            mat = me.materials[p.material_index] if p.material_index < len(me.materials) else None
            for v in p.vertices:
                material_of[v] = mat.name if mat else ""
        for v, mat in material_of.items():
            for g in me.vertices[v].groups:
                if g.group < len(names):
                    shares[arm.name, names[g.group]][mat] += g.weight
    return shares


def find_chains(scene):
    """Every physics chain of the scene with its bones, the body bone it hangs from and what it moves."""
    chains = []
    for obj in scene.objects:
        if obj.get("~TYPE") != "MHW_CTC_CHAIN":
            continue
        nodes = []
        for child in obj.children_recursive:
            if child.get("~TYPE") != "MHW_CTC_NODE":
                continue
            con = next((c for c in child.constraints if getattr(c, "subtarget", "") and c.target), None)
            if con and con.subtarget in con.target.data.bones:
                nodes.append((len(con.target.data.bones[con.subtarget].parent_recursive), con, child))
        if not nodes:
            continue
        nodes.sort(key=lambda n: n[0])
        armature = nodes[0][1].target
        bones = [con.subtarget for _, con, _ in nodes]
        parent = armature.data.bones[bones[0]].parent
        while parent and (_bone_id(parent.name) is None or _bone_id(parent.name) >= FIRST_PHYSICS_BONE):
            parent = parent.parent
        chains.append(Chain(obj, armature, bones, [n for _, _, n in nodes], _bone_id(parent.name) if parent else 0,
                            np.array([bone_point(armature, b) for b in bones])))
    shares = _material_shares({c.armature for c in chains})
    for c in chains:
        for b in c.bones:
            c.materials.update(shares[c.armature.name, b])
    return chains


def _share(chain, pattern):
    total = sum(chain.materials.values())
    return sum(w for m, w in chain.materials.items() if pattern.search(m)) / total if total else 0.0


def _has_mirror(chain, chains):
    twin = chain.start * (-1.0, 1.0, 1.0)
    return any(c is not chain and c.anchor == chain.anchor and np.linalg.norm(c.start - twin) < 1.5 for c in chains)


def guess_kind(chain, chains):
    """What a chain is, from the body bone it hangs from, its material, and where it starts and ends."""
    start, end = chain.start, chain.end
    way = end - start
    if chain.anchor in HEAD_BONES:
        head = bone_point(chain.armature, HEAD_BONE)
        if _share(chain, _BANGS) > 0.5:
            return "BANGS"
        if chain.materials and _share(chain, _HAIR) + _share(chain, _BANGS) < 0.5:
            return "RIBBON"
        if start[1] < head[1] - 5.0 and end[2] > head[2] - 6.0:
            return "BANGS"
        return "SIDE_HAIR" if start[1] < head[1] + 4.0 else "BACK_HAIR"
    if chain.anchor in ARM_BONES:
        return "SLEEVE"
    if chain.anchor in LEG_BONES:
        return "STRAP"
    if chain.anchor in HIP_BONES or chain.anchor == 2 and start[2] < WAIST_HEIGHT:
        return "SKIRT" if abs(start[0]) < 2.0 or _has_mirror(chain, chains) else "STRAP"
    if way[1] < -5.0 and abs(way[1]) > 2.0 * abs(way[2]):
        return "CHEST"
    if end[2] < 0.0:
        return "COAT"
    if start[1] < -5.0 and abs(start[0]) < 6.0:
        return "TIE"
    return "COLLAR"


def angle_limits(chain, kind):
    """Degrees per joint. Side hair starts high on the head: its upper joints stay almost still, or it flies up."""
    limit = KINDS[kind][5]
    if kind != "SIDE_HAIR":
        return [limit] * len(chain.bones)
    if chain.end[2] > bone_point(chain.armature, CHEST_BONE)[2]:
        limit /= 2
    neck = bone_point(chain.armature, HEAD_BONE)[2] - 10.0
    high = sum(z > neck for z in chain.points[:, 2])
    return [2.0 if i < high else limit * 2 / 3 if i == high else limit for i in range(len(chain.bones))]


def apply_kind(chain, kind):
    _, gravity, damping, follow, spring, _, radius = KINDS[kind]
    settings = chain.obj.mhw_ctc_chain
    settings.Gravity = (0.0, gravity, 0.0)
    settings.Damping = damping
    settings.TransForceCoef = follow
    settings.SpringCoef = spring
    for node, limit in zip(chain.nodes, angle_limits(chain, kind)):
        node.mhw_ctc_node.AngleLimitRadius = math.radians(limit)
        node.mhw_ctc_node.BoneColRadius = radius
    chain.obj["mhw_physics_kind"] = kind


def _selected_chains(context, chains):
    picked = set()
    for obj in context.selected_objects:
        while obj:
            picked.add(obj)
            obj = obj.parent
    return [c for c in chains if c.obj in picked]


class MHW_OT_SetPhysics(Operator):
    """Give every cloth and hair chain the settings of its material. With chains selected, change only those"""
    bl_idname = "mhw_gacha.set_physics"
    bl_label = "Set Cloth and Hair Physics"
    bl_options = {"REGISTER", "UNDO"}

    kind: EnumProperty(
        name="These Chains Are",
        items=[("AUTO", "Find Out", "Work it out from the body bone, the material and the position")]
              + [(k, v[0], f"Use the {v[0].lower()} settings") for k, v in KINDS.items()],
        default="AUTO")

    def execute(self, context):
        chains = find_chains(context.scene)
        if not chains:
            self.report({"ERROR"}, "No physics chains found. Create the CTC chains first.")
            return {"CANCELLED"}
        picked = _selected_chains(context, chains)
        if self.kind != "AUTO" and not picked:
            self.report({"ERROR"}, "Select the chains you want to change first.")
            return {"CANCELLED"}
        counts = Counter()
        for chain in picked or chains:
            kind = guess_kind(chain, chains) if self.kind == "AUTO" else self.kind
            apply_kind(chain, kind)
            counts[KINDS[kind][0]] += 1
            print(f"[MHW Mode] {chain.obj.name}: {KINDS[kind][0]}")
        self.report({"INFO"}, "Physics set: " + ", ".join(f"{n} {name}" for name, n in counts.most_common()))
        return {"FINISHED"}


def head_ball_radius(armature, bangs):
    """The biggest ball at the tested spot of the forehead that the bangs do not touch at rest, or None."""
    side, up, forward = BALL_OFFSET
    centre = bone_point(armature, HEAD_BONE) + (side, -forward, up)
    joints = np.concatenate([c.points for c in bangs])
    radius = np.linalg.norm(joints - centre, axis=1).min() - KINDS["BANGS"][6] - BALL_CLEARANCE
    return float(radius) if radius >= 4.0 else None


def _collision_home(scene, chains):
    """The CTC collection the ball belongs to: the one with the body collisions, or else the one with the bangs."""
    collections = [c for c in bpy.data.collections if c.get("~TYPE") == "MHW_CTC_COLLECTION"]
    for col in collections:
        if any(o.get("~TYPE") == "MHW_CCL_CAPSULE" for o in col.all_objects):
            return col
    return next((col for col in collections if chains[0].obj in set(col.all_objects)), None)


def _head_balls(scene):
    """Balls that already sit on the head bone."""
    return [o for o in scene.objects if o.get("~TYPE") == "MHW_CCL_SPHERE"
            and any(getattr(c, "subtarget", "") == HEAD_BONE for c in o.constraints)]


class MHW_OT_AddHeadBall(Operator):
    """Add the invisible ball that keeps the bangs out of the face, sized to this character's bangs"""
    bl_idname = "mhw_gacha.add_head_ball"
    bl_label = "Add Head Ball"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        chains = find_chains(scene)
        bangs = [c for c in chains if (c.obj.get("mhw_physics_kind") or guess_kind(c, chains)) == "BANGS"]
        if not bangs:
            self.report({"ERROR"}, "No bangs found. Create the CTC chains first; if they exist, mark the bangs with "
                                   "Set Selected Chains As.")
            return {"CANCELLED"}
        home, armature = _collision_home(scene, bangs), bangs[0].armature
        radius = head_ball_radius(armature, bangs)
        if home is None or radius is None:
            self.report({"ERROR"}, "The bangs sit too close to the head bone for a ball. Check that the character "
                                   "was converted to the hunter skeleton.")
            return {"CANCELLED"}

        balls = _head_balls(scene)
        obj = balls[0] if balls else self._create(context, armature, home)
        if obj is None:
            self.report({"ERROR"}, "MHW Model Editor did not create the ball. Is the add-on turned on?")
            return {"CANCELLED"}
        settings = obj.mhw_ccl_collision
        settings.StartColOffset = BALL_OFFSET
        settings.EndColOffset = BALL_END_OFFSET
        settings.ColRadius = radius
        self.report({"INFO"}, f"Head ball {'updated' if balls else 'added'}: radius {radius:.1f}.")
        return {"FINISHED"}

    @staticmethod
    def _create(context, armature, home):
        """Let MHW Model Editor make the ball, as if the head bone were the one selected bone."""
        panel = getattr(context.scene, "mhw_ctc_toolpanel", None)
        if panel is None or not hasattr(bpy.ops, "mhw_ccl"):
            return None
        before, was_collection = set(bpy.data.objects), panel.ctcCollection
        panel.ctcCollection = home
        try:
            with context.temp_override(selected_pose_bones=[armature.pose.bones[HEAD_BONE]]):
                bpy.ops.mhw_ccl.create_collision_from_bone()
        finally:
            panel.ctcCollection = was_collection
        return next((o for o in set(bpy.data.objects) - before if o.get("~TYPE") == "MHW_CCL_SPHERE"), None)


_CLASSES = (MHW_OT_SetPhysics, MHW_OT_AddHeadBall)


def register_physics():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister_physics():
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
