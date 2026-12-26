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
    bl_options = {"REGISTER"}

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
            name = json.load(f)["preset_info"]["name"]
        self.report({"INFO"}, f"Bone template picked: {name}.")
        return {"FINISHED"}


def register_bone_templates():
    bpy.utils.register_class(MHW_OT_AddBoneTemplates)


def unregister_bone_templates():
    bpy.utils.unregister_class(MHW_OT_AddBoneTemplates)
