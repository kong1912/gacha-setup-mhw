"""Let the irises follow the eye bones of the game, so the character looks around.

The whites stay on the head and only the irises share the eye bones. MHW places those bones for a realistic
round eyeball, so flat anime irises get a part of the movement; the full movement would push them out of the eye.

A turning iris would sink into the whites. The whites move back to make room, never the iris forward: in front of its
own place it is drawn on top of the eyelids (seen in game on Chisa, December 2026).
"""

import math

import bpy
import bmesh
import numpy as np
from bpy.props import FloatProperty
from bpy.types import Operator
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HEAD_BONE = "MhBone_004"
EYE_BONES = {1: "MhBone_315", -1: "MhBone_328"}  # her left side is +X
IRIS_MAX_WIDTH = 0.75  # of the widest part of the eye: whites and lid shadows are wider than this
GAZE_DEG = [(25 * math.cos(a), 15 * math.sin(a)) for a in (k * math.pi / 4 for k in range(8))]  # yaw, pitch
ROOM_STEPS_MM = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0]
IRIS_EDGE = 1.05  # highlights and iris pieces count when their middle is inside the disc


def _is_eye_mesh(obj):
    mats = [m for m in obj.data.materials if m]
    return bool(mats) and all(m.name.split(".")[0].lower().endswith("eye") for m in mats)


def _armature_of(obj):
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object:
            return mod.object
    return obj.parent if obj.parent and obj.parent.type == "ARMATURE" else None


def _islands(me):
    """Vertex indices of every connected piece."""
    root = list(range(len(me.vertices)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for e in me.edges:
        root[find(e.vertices[0])] = find(e.vertices[1])
    pieces = {}
    for i in range(len(root)):
        pieces.setdefault(find(i), []).append(i)
    return list(pieces.values())


def find_iris_vertices(me):
    """``{side: vertex indices}`` of the round iris and everything drawn on it, for +1 (left) and -1 (right)."""
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    found = {}
    for side in EYE_BONES:
        parts = []
        for ids in _islands(me):
            low, high = co[ids].min(0), co[ids].max(0)
            if (low[0] + high[0]) * side > 0:
                parts.append((ids, (low + high) / 2, high - low))
        if not parts:
            continue
        widest = max(size[0] for _, _, size in parts)
        small = [p for p in parts if p[2][0] < widest * IRIS_MAX_WIDTH]
        if not small:
            continue
        _, middle, disc = max(small, key=lambda p: p[2][0] * p[2][2])
        if not (widest * 0.25 < disc[0] and 0.6 < disc[2] / disc[0] < 1.7):
            continue  # not a round disc
        reach = disc / 2 * IRIS_EDGE
        found[side] = [i for ids, c, _ in small for i in ids
                       if abs(c[0] - middle[0]) <= reach[0] and abs(c[2] - middle[2]) <= reach[2]]
    return found


def measure_room_mm(eye, sides, armature, iris_share):
    """How far the whites must move back so that every iris point stays in front of them wherever she looks."""
    world = eye.matrix_world
    whites = set(range(len(eye.data.vertices))) - {i for ids in sides.values() for i in ids}
    points = [world @ v.co for v in eye.data.vertices]
    tree = BVHTree.FromPolygons(points, [p.vertices for p in eye.data.polygons if whites.issuperset(p.vertices)])
    forward = Vector((0.0, -1.0, 0.0))  # the face looks towards -Y
    turned = []
    for side, ids in sides.items():
        pivot = armature.matrix_world @ armature.data.bones[EYE_BONES[side]].head_local
        for yaw, pitch in GAZE_DEG:
            turn = Matrix.Rotation(math.radians(yaw), 3, "Z") @ Matrix.Rotation(math.radians(pitch), 3, "X")
            turned += [points[i].lerp(turn @ (points[i] - pivot) + pivot, iris_share) for i in ids]
    for mm in ROOM_STEPS_MM:
        step = forward * (mm / 1000.0 + 1e-5)
        if all(tree.ray_cast(p + step, forward, 0.05)[0] is None for p in turned):
            return mm
    return ROOM_STEPS_MM[-1]


def _keep_only(obj, keep):
    """Delete every vertex whose index is not in ``keep``; shape keys and weights stay with the rest."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.index not in keep], context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def set_up_eyes(eye, armature, iris_share, room_mm=0.0):
    """Split the irises from an eye mesh and weight both.

    ``room_mm`` 0 measures the distance. Returns ``(iris object, distance in mm)``, or None without irises.
    """
    sides = find_iris_vertices(eye.data)
    if len(sides) != 2:
        return None
    room_mm = room_mm or measure_room_mm(eye, sides, armature, iris_share)
    iris_ids = {i for ids in sides.values() for i in ids}
    iris = eye.copy()
    iris.data = eye.data.copy()
    iris.name = eye.name  # Blender adds a number; the mod3 export reads the game material from the rest of the name
    iris.data.name = eye.data.name
    for col in eye.users_collection:
        col.objects.link(iris)
    rest = set(range(len(eye.data.vertices))) - iris_ids
    _keep_only(iris, iris_ids)
    _keep_only(eye, rest)

    move = eye.matrix_world.to_3x3().inverted() @ Vector((0.0, room_mm / 1000.0, 0.0))  # +Y is into the head
    blocks = eye.data.shape_keys.key_blocks if eye.data.shape_keys else []
    for points in [eye.data.vertices] + [kb.data for kb in blocks]:
        for p in points:
            p.co += move

    eye.vertex_groups.clear()
    eye.vertex_groups.new(name=HEAD_BONE).add(range(len(eye.data.vertices)), 1.0, "REPLACE")
    iris.vertex_groups.clear()
    iris.vertex_groups.new(name=HEAD_BONE).add(range(len(iris.data.vertices)), 1.0 - iris_share, "REPLACE")
    for side, bone in EYE_BONES.items():
        ids = [v.index for v in iris.data.vertices if v.co.x * side > 0]
        iris.vertex_groups.new(name=bone).add(ids, iris_share, "REPLACE")
    return iris, room_mm


class MHW_OT_SetUpEyes(Operator):
    """Split the irises from the whites and let them follow the game's eye bones"""
    bl_idname = "mhw_gacha.set_up_eyes"
    bl_label = "Make Eyes Look Around"
    bl_options = {"REGISTER", "UNDO"}

    iris_share: FloatProperty(
        name="Eye Movement", description="How much of the game's eye movement the irises follow",
        default=0.2, min=0.0, max=1.0, subtype="FACTOR")
    room_mm: FloatProperty(
        name="Whites Back (mm)", description="Distance the whites move back so that they never cover the irises. 0 = measure it",
        default=0.0, min=0.0, max=8.0)

    def execute(self, context):
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        eyes = [o for o in context.scene.objects if o.type == "MESH" and _is_eye_mesh(o)]
        if not eyes:
            self.report({"ERROR"}, "No eye mesh found. Separate the eyes by material first; the material name ends in Eye.")
            return {"CANCELLED"}
        wanted = {HEAD_BONE, *EYE_BONES.values()}
        ready = [o for o in eyes if (arm := _armature_of(o)) and wanted <= {b.name for b in arm.data.bones}]
        if not ready:
            self.report({"ERROR"}, "The eyes are not on a skeleton with eye bones yet. Put the face on the helm "
                                   "skeleton and press One-Click Add Facial Bones in Modding Toolkit first.")
            return {"CANCELLED"}
        if any(set(EYE_BONES.values()) & {g.name for g in o.vertex_groups} for o in ready):
            self.report({"ERROR"}, "The irises already follow the eye bones.")
            return {"CANCELLED"}
        made = [i for i in (set_up_eyes(o, _armature_of(o), self.iris_share, self.room_mm) for o in ready) if i]
        if not made:
            self.report({"ERROR"}, "Could not tell the irises from the whites. Separate them by hand.")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Irises follow {self.iris_share:.0%} of the eye movement, whites moved {made[0][1]:.1f} mm back.")
        return {"FINISHED"}


def register_eyes():
    bpy.utils.register_class(MHW_OT_SetUpEyes)


def unregister_eyes():
    bpy.utils.unregister_class(MHW_OT_SetUpEyes)
