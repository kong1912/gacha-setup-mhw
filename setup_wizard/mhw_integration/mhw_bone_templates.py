"""Bone templates for Modding Toolkit.

Modding Toolkit renames a character's bones to the hunter's bones with a template (a "source preset")
per naming style, but ships none for some gacha games. The ones in ``bone_templates/`` fill that gap.
They are copied into the toolkit's own preset folder; none of the toolkit's files are changed.
"""

import json
import os
import shutil

import addon_utils
import bpy
from bpy.types import Operator

TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "bone_templates")
TOOLKIT_PRESET_DIR = os.path.join("assets", "presets", "import")
HANGS_BELOW = 0.05  # metres a train may hang under the soles before the toolkit's floor option goes wrong


def template_files():
    return sorted(f for f in os.listdir(TEMPLATE_DIR) if f.endswith(".json"))


def find_toolkit_preset_dir():
    """The preset folder of the enabled Modding Toolkit, or None."""
    for module in addon_utils.modules(refresh=False):
        if not addon_utils.check(module.__name__)[1]:
            continue
        root = os.path.dirname(module.__file__)
        if os.path.isdir(os.path.join(root, TOOLKIT_PRESET_DIR)) and os.path.isdir(os.path.join(root, "games", "mhwi")):
            return os.path.join(root, TOOLKIT_PRESET_DIR)
    return None


def matching_template(armature):
    """The template whose main bones are all in *armature*, spelled exactly the same, or None.

    The toolkit's own detection ignores "_" and capitals, so it takes a Wuthering Waves skeleton
    (Bip001LThigh) for an Arknights: Endfield one (Bip001_L_Thigh).
    """
    names = set(armature.data.bones.keys())
    for filename in template_files():
        with open(os.path.join(TEMPLATE_DIR, filename), encoding="utf-8") as f:
            mappings = json.load(f)["mappings"]
        if all(entry["main"][0] in names for entry in mappings.values()):
            return filename
    return None


def stand_on_floor(context, armature, mappings):
    """Put the soles on the floor when clothes hang below them. Returns how far they hang (m), 0.0 when they do not.

    The toolkit takes the lowest point of the whole model for the floor and scales the arms to the hunter's
    height, so a long train makes the character much too small.
    """
    feet = {name for slot in ("foot_L", "foot_R", "toe_L", "toe_R") for key in ("main", "aux")
            for name in mappings[slot][key]}
    lowest = sole = None
    for obj in context.scene.objects:
        if obj.type != "MESH" or not any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            continue
        groups = {g.index for g in obj.vertex_groups if g.name in feet}
        for v in obj.data.vertices:
            z = (obj.matrix_world @ v.co).z
            lowest = z if lowest is None else min(lowest, z)
            if (sole is None or z < sole) and sum(g.weight for g in v.groups if g.group in groups) > 0.5:
                sole = z
    if sole is None or sole - lowest < HANGS_BELOW:
        return 0.0
    world = armature.matrix_world.copy()
    world.translation.z -= sole
    armature.matrix_world = world
    context.view_layer.update()
    return sole - lowest


def select_in_toolkit(scene, filename):
    """Pick the template in every toolkit menu this version has. Returns how many were set."""
    count = 0
    for owner, prop in (("mhw_suite_settings", "import_preset_enum"),
                        ("mhw_suite_settings", "pose_import_preset_enum"),
                        ("mhwi_quick_ws", "source_preset")):
        settings = getattr(scene, owner, None)
        if settings is None or not hasattr(settings, prop):
            continue
        try:
            setattr(settings, prop, filename)
            count += 1
        except TypeError:  # not in the menu
            pass
    return count


class MHW_OT_AddBoneTemplates(Operator):
    """Add the gacha bone templates to Modding Toolkit and pick the right one for the active skeleton"""
    bl_idname = "mhw_gacha.add_bone_templates"
    bl_label = "Add Bone Templates to Modding Toolkit"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        target = find_toolkit_preset_dir()
        if target is None:
            self.report({"ERROR"}, "Modding Toolkit was not found. Turn it on in Edit > Preferences > Add-ons.")
            return {"CANCELLED"}
        try:
            for filename in template_files():
                shutil.copyfile(os.path.join(TEMPLATE_DIR, filename), os.path.join(target, filename))
        except OSError as error:
            self.report({"ERROR"}, f"Could not write to the Modding Toolkit folder: {error}")
            return {"CANCELLED"}

        armature = context.active_object
        if armature is None or armature.type != "ARMATURE":
            self.report({"INFO"}, "Bone templates added. Click the character's skeleton and press again to pick one.")
            return {"FINISHED"}
        filename = matching_template(armature)
        if filename is None:
            self.report({"WARNING"}, "Bone templates added, but none fits this skeleton.")
            return {"FINISHED"}
        if not select_in_toolkit(context.scene, filename):
            self.report({"WARNING"}, f"Bone templates added. Pick {filename} in Modding Toolkit yourself.")
            return {"FINISHED"}
        with open(os.path.join(TEMPLATE_DIR, filename), encoding="utf-8") as f:
            template = json.load(f)
        name = template["preset_info"]["name"]
        hangs = stand_on_floor(context, armature, template["mappings"])
        if hangs:
            self.report({"WARNING"}, f"Bone template picked: {name}. Clothes hang {hangs * 100:.0f} cm below the feet: "
                                     "in One-Click Convert, untick \"Put the lowest mesh point on the ground\", "
                                     "or the character becomes too small.")
            return {"FINISHED"}
        self.report({"INFO"}, f"Bone template picked: {name}.")
        return {"FINISHED"}


def register_bone_templates():
    bpy.utils.register_class(MHW_OT_AddBoneTemplates)


def unregister_bone_templates():
    bpy.utils.unregister_class(MHW_OT_AddBoneTemplates)
