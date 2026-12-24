"""Shared name rules for meshes, materials and bones.

Names are split into words first (``Hair_Ribbon2`` -> hair, ribbon; ``GearRing`` -> gear, ring), so
short keywords never match inside longer ones ("ear" in "gear", "ring" in "string").
"""

import re


def words(name):
    """Lower-case words of a Blender name, without the ``.001`` suffix and digits."""
    base = re.sub(r"\.\d{3}$", "", name or "")
    base = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", base)
    base = re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", base)  # Bip001LFinger0 -> L Finger
    return [w for w in re.split(r"[^A-Za-z\u0080-\uffff]+", base.lower()) if w]


def has_word(name, keywords):
    """True when a whole word of ``name`` equals a keyword (simple plural allowed)."""
    found = words(name)
    return any(w == k or w == k + "s" for w in found for k in keywords)


# Meshes that must never reach the .mod3. "_OL" / "_FS" / "_HET" are Unreal outline and overlay parts.
_JUNK_WORDS = ("outline", "ol", "fx", "het", "heta", "fs", "damage", "effect")
_JUNK_PARTS = ("hairshadow", "effectmesh", "eyestar", "facemask", "bodyshadow", "vfxpart")
_PROP_WORDS = ("weapon", "pet")

OUTLINE_PREFIX = "MHW_Outline_"
LINING_SUFFIX = "_InnerLining"


def is_generated_shell(name):
    """Outline shells and linings made by this add-on."""
    return name.startswith(OUTLINE_PREFIX) or re.sub(r"\.\d{3}$", "", name).endswith(LINING_SUFFIX)


def is_junk_mesh(name, props_too=True):
    if is_generated_shell(name):
        return False
    low = (name or "").lower()
    if any(p in low.replace("_", "") for p in _JUNK_PARTS) or low.split(".")[0].endswith("outline") or has_word(name, _JUNK_WORDS):
        return True
    return props_too and (has_word(name, _PROP_WORDS) or "weapon" in low)


_FINGER_WORDS = ("thumb", "index", "middle", "ring", "pinky", "finger")
# Vanilla body skeleton: 31-39 / 41-46 left finger joints, 48-56 / 58-63 right ones.
# (30, 40, 47, 57 sit in the palm and wrist; 64-69 are hip bones.)
_MH_FINGERS = set(range(31, 40)) | set(range(41, 47)) | set(range(48, 57)) | set(range(58, 64))


def mhbone_id(name):
    m = re.match(r"^MhBone_(\d{3})$", name or "", re.I)
    return int(m.group(1)) if m else None


def is_finger_bone(name):
    num = mhbone_id(name)
    if num is not None:
        return num in _MH_FINGERS
    found = words(name)
    if "指" in (name or "") or any(w.startswith("finger") for w in found):
        return True
    # "ring" alone is also an earring: it needs a hand/side word next to it (ring_01_l)
    if "ring" in found and not any(w in ("l", "r", "left", "right", "hand") for w in found):
        return False
    return any(w in _FINGER_WORDS for w in found)
