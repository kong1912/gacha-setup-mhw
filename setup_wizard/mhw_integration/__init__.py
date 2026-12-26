"""MHW: Iceborne workflow integration package for the gacha-setup MHW fork."""

import bpy


def is_mhw_mode_enabled(context=None):
    """Return True if MHW: Iceborne Mode is active on the current Blender scene."""
    if context is None:
        context = getattr(bpy, "context", None)
    scene = getattr(context, "scene", None) if context else None
    props = getattr(scene, "mhw_mode_props", None) if scene else None
    return bool(getattr(props, "enable_mhw_mode", False))


def register():
    from setup_wizard.mhw_integration.mhw_props import register_mhw_props
    from setup_wizard.mhw_integration.mhw_pipeline import register_mhw_operators
    from setup_wizard.mhw_integration.mhw_bone_templates import register_bone_templates
    from setup_wizard.mhw_integration.mhw_face_shapes import register_face_shapes
    from setup_wizard.mhw_integration.mhw_check import register_check
    from setup_wizard.mhw_integration.mhw_eyes import register_eyes
    from setup_wizard.mhw_integration.mhw_physics import register_physics
    from setup_wizard.mhw_integration.mhw_ui import register_mhw_ui

    register_mhw_props()
    register_mhw_operators()
    register_bone_templates()
    register_face_shapes()
    register_eyes()
    register_physics()
    register_check()
    register_mhw_ui()


def unregister():
    from setup_wizard.mhw_integration.mhw_ui import unregister_mhw_ui
    from setup_wizard.mhw_integration.mhw_face_shapes import unregister_face_shapes
    from setup_wizard.mhw_integration.mhw_check import unregister_check
    from setup_wizard.mhw_integration.mhw_eyes import unregister_eyes
    from setup_wizard.mhw_integration.mhw_physics import unregister_physics
    from setup_wizard.mhw_integration.mhw_bone_templates import unregister_bone_templates
    from setup_wizard.mhw_integration.mhw_pipeline import unregister_mhw_operators
    from setup_wizard.mhw_integration.mhw_props import unregister_mhw_props

    unregister_mhw_ui()
    unregister_check()
    unregister_physics()
    unregister_eyes()
    unregister_face_shapes()
    unregister_bone_templates()
    unregister_mhw_operators()
    unregister_mhw_props()
