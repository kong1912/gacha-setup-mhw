"""Read the material files of every supported game into one plain description per material.

Model packs come in three file layouts, whatever the game:

* **Unity dump** (``m_SavedProperties``): Genshin, Star Rail, Zenless, Punishing, Endfield, Nexus Anima.
* **Unreal dump** (``Textures`` + ``Parameters``): Wuthering Waves, Neverness to Everness, Silver Palace.
  Newer exports have no ``Parameters`` block: its content sits next to ``Textures``, and every texture is
  an ``ObjectName`` / ``ObjectPath`` pair instead of a path.
* **HJT Studio dump** (``textures`` list + ``renderType``): Honkai Impact 3rd.

The rest of the MHW code only asks: which picture is the colour, which is the normal map, is the
surface solid / cut out / see-through / a light or shadow overlay, and is it visible from both sides.
"""

import json
import os
import re
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional

# Surface kinds
OPAQUE, CUT, BLEND, OVERLAY = "opaque", "cut", "blend", "overlay"

GAME_LABELS = {
    "GENSHIN_IMPACT": "Genshin Impact",
    "HONKAI_STAR_RAIL": "Honkai: Star Rail",
    "HONKAI_IMPACT_3RD": "Honkai Impact 3rd",
    "PUNISHING_GRAY_RAVEN": "Punishing: Gray Raven",
    "ZENLESS_ZONE_ZERO": "Zenless Zone Zero",
    "WUTHERING_WAVES": "Wuthering Waves",
    "NEVERNESS_TO_EVERNESS": "Neverness to Everness",
    "ARKNIGHTS_ENDFIELD": "Arknights: Endfield",
    "HONKAI_NEXUS_ANIMA": "Honkai: Nexus Anima",
    "SILVER_PALACE": "Silver Palace",
    "UNKNOWN": "Unknown game",
}

# (game, points, pattern) searched in the slot, shader, material and texture names of a pack
_GAME_CLUES = (
    ("ZENLESS_ZONE_ZERO", 3, r"\b_otherdatatex2?\b"),
    ("ZENLESS_ZONE_ZERO", 2, r"\bmat_\w+_(?:map\d|face|eye|hair)\b"),
    ("HONKAI_STAR_RAIL", 3, r"crp_character|\b_diffuse(?:cool)?rampmultitex\b"),
    ("HONKAI_STAR_RAIL", 2, r"\b(?:avatar_)?\w+_\d\d_mat_(?:body|hair|face)|materialidvalueslut"),
    ("HONKAI_IMPACT_3RD", 3, r"mihoyo_character/|\bavatar_\w+_c\d+_(?:material|texture)"),
    ("HONKAI_NEXUS_ANIMA", 3, r"\b_advancedtogglemask\b|\bmat_avatar_\d{3}_\d\d_"),
    ("ARKNIGHTS_ENDFIELD", 3, r"\bhgrp/|\b[tm]_actor_"),
    ("PUNISHING_GRAY_RAVEN", 3, r"\br\d[a-z]+md\d{6}(?!\d)"),
    ("GENSHIN_IMPACT", 3, r"\bavatar_(?:boy|girl|lady|male|loli)_(?:sword|claymore|pole|bow|catalyst|undefined)"),
    ("GENSHIN_IMPACT", 2, r"\b_maintexalphause\b"),
    ("WUTHERING_WAVES", 4, r"\b(?:t|mi)_r\dt\d|\bt_mc_premake"),
    ("NEVERNESS_TO_EVERNESS", 3, r"\bmi_player_\d+|\brampaltas\b|\bnomralmap\b"),
    ("SILVER_PALACE", 3, r"\bmra map\b|\bbasemap_backface\b|\w_lbmask(?:sp|ps)\b"),
)

# Colour picture, best slot first. PM_Diffuse is the Unreal exporter's guess and often a mask or a matcap.
_ALBEDO_SLOTS = ("basecolor", "basemap", "_maintex", "maintex", "_basemap", "_basecolormap", "_diffusetex",
                 "_diffusetex1", "_eyemaintex", "_albedo", "pm_diffuse")
_NORMAL_SLOTS = ("normalmap", "nomralmap", "normal_roughness_metallic", "_bumpmap", "bumpmap", "_normaltex",
                 "_normalmap", "_lighttex", "lighttex", "_bumptex", "pm_normals")
_NOT_ALBEDO = re.compile(r"(?:_id|_mc|_hm|_hn|_n|_mra|_orm|_ramp|_mask|_m|_noise|premake_d|matcap\w*|_sdf)$", re.I)
_NOT_NORMAL = re.compile(r"(?:_hn$|jitter|normal_crystal|defaultnormal|^t_(?:sr|line)|_lightmap|facelightmap)", re.I)

# Light, shadow and helper layers. The game blends them in special ways; in MHW they are solid cards.
_OVERLAY_SHADER = re.compile(r"overlayshadow|eyeshadow|hairshadow|facemask|_vfx|/vfx|effect|stigmata|nakedbak", re.I)
_OVERLAY_NAME = re.compile(
    r"hair_?shadow|eye(?:white)?_?shadow|lash_?shadow|face_?mask|body_?shadow|cornea|iris_?ring|"
    r"(?:^|_)fx_|_fx(?:_|$)|(?:^|_)vfx|stigmata|effect(?:mesh)?|eye_?star|dissolve|[a-z0-9]shade$", re.I)
# The exporter found no material for these parts: always effect meshes (Honkai Impact 3rd, Genshin Impact)
_NO_MATERIAL = re.compile(r"^(?:unassigned\d*|avatar_default_mat|no name|none)$", re.I)
# Genshin puts the weapon type in every material name: Avatar_Lady_Bow_Anastasya_Mat_Hair
_GENSHIN_PREFIX = re.compile(r"^avatar_[a-z]+_(?:sword|claymore|pole|bow|catalyst|undefined)_", re.I)

_STOCKING_NAMES = ("socks", "stocking", "tights")


def is_unassigned_material(name: str) -> bool:
    """True for the placeholder materials of parts the game never shows as a plain surface."""
    return bool(_NO_MATERIAL.match(canonical_material_name(name)))


def canonical_material_name(name: str) -> str:
    """``MAT_X.001`` -> ``mat_x`` so Blender duplicates match the game's material JSON."""
    return re.sub(r"\.\d{3}$", "", (name or "").strip()).lower()


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _walk(source_dir):
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if d != "__MACOSX" and not d.startswith(".") and "backup" not in d.lower()]
        for fn in files:
            if not fn.startswith("."):
                yield root, fn


def index_texture_files(source_dir: str) -> Dict[str, str]:
    """``{picture name without extension, lower case: path}``."""
    found = {}
    for root, fn in _walk(source_dir):
        stem, ext = os.path.splitext(fn)
        if ext.lower() in (".png", ".tga", ".jpg", ".jpeg", ".webp"):
            found.setdefault(stem.lower(), os.path.join(root, fn))
    return found


def _is_material(d: Any) -> bool:
    return isinstance(d, dict) and (
        "m_SavedProperties" in d
        or (isinstance(d.get("Textures"), dict) and (isinstance(d.get("Parameters"), dict)
                                                     or isinstance(d.get("Properties"), dict)))
        or (isinstance(d.get("textures"), list) and "shader" in d)
    )


def _load_jsons(source_dir: str) -> Dict[str, dict]:
    """Every material in the pack by canonical name; single files win over combined ones."""
    single, combined = {}, {}

    def add(store, name, data):
        name = str(data.get("m_Name") or data.get("Name") or data.get("name") or name or "").strip()
        if name:
            store.setdefault(name.lower(), (name, data))

    for root, fn in _walk(source_dir):
        if not fn.lower().endswith(".json"):
            continue
        try:
            with open(os.path.join(root, fn), encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        stem = fn[:-5]
        if _is_material(data):
            add(single, stem, data)
            continue
        # Combined files: {"materials": [...]}, {"name": material, ...} or a plain list
        parts = data.get("materials", data) if isinstance(data, dict) else data
        items = parts.items() if isinstance(parts, dict) else (("", p) for p in parts) if isinstance(parts, list) else ()
        for name, part in items:
            if _is_material(part):
                add(combined, name, part)
    return {**combined, **single}


# ---------------------------------------------------------------------------
# One material -> plain facts
# ---------------------------------------------------------------------------

def _pairs(block) -> Dict[str, Any]:
    """Unity property lists come as a dict, ``[{"key": value}]`` or ``[{"first":, "second":}]``."""
    if isinstance(block, dict):
        return dict(block)
    out = {}
    for item in block if isinstance(block, list) else ():
        if not isinstance(item, dict):
            continue
        if "first" in item:
            out[str(item["first"])] = item.get("second")
        else:
            out.update(item)
    return out


def _number(v, default=0.0) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    return default


def _color(v) -> Optional[List[float]]:
    if isinstance(v, dict):
        v = [v.get(k, v.get(k.lower(), 1.0)) for k in "RGBA"]
    if isinstance(v, (list, tuple)) and len(v) >= 3 and all(isinstance(c, (int, float)) for c in v):
        return [float(c) for c in v][:4] + [1.0] * (4 - len(v))
    return None


def _surface_from_blend(src, dst) -> Optional[str]:
    """Unity blend factors: 0 zero, 1 one, 2 dest colour, 3 source colour, 5 source alpha, 10 one minus it."""
    src, dst = int(round(src)), int(round(dst))
    if (src, dst) == (1, 0):
        return OPAQUE
    if dst == 10:
        return BLEND
    if dst == 1 or (src, dst) in ((2, 0), (0, 3), (2, 3), (2, 10)):
        return OVERLAY  # added light, multiplied shadow
    return None


def _read_unity(data: dict, name: str) -> dict:
    props = data.get("m_SavedProperties") or {}
    slots = {}
    for slot, val in _pairs(props.get("m_TexEnvs")).items():
        ref = val.get("m_Texture") if isinstance(val, dict) else None
        if isinstance(ref, dict) and ref.get("IsNull") is not True and str(ref.get("Name") or "").strip():
            slots[slot] = str(ref["Name"]).strip()
    fl = {k: _number(v) for k, v in _pairs(props.get("m_Floats")).items()}
    fl.update({k: _number(v) for k, v in _pairs(props.get("m_Ints")).items()})
    colors = {k: _color(v) for k, v in _pairs(props.get("m_Colors")).items()}
    shader = data.get("m_Shader")
    shader = str(shader.get("Name") or "") if isinstance(shader, dict) else ""

    def first(*keys, default=None):
        return next((fl[k] for k in keys if k in fl), default)

    src, dst = first("_SrcBlendMode", "_SrcBlend"), first("_DstBlendMode", "_DstBlend")
    # Star Rail lists a lone _DstBlend = 1 on solid cloth: only a full pair says something
    surface = _surface_from_blend(src, dst) if src is not None and dst is not None else None
    if first("_SurfaceType", "_Surface") is not None:       # Endfield / URP
        kind = first("_SurfaceType", "_Surface")
        surface = OPAQUE if kind == 0 else (surface if surface in (BLEND, OVERLAY) else BLEND)
    if "_RenderType" in fl and src is None:                 # Nexus Anima
        surface = BLEND if fl["_RenderType"] >= 1 else OPAQUE
    if re.search(r"transparent", shader, re.I) or re.search(r"_trans(?:parent)?$", name, re.I):
        surface = BLEND if surface in (None, OPAQUE) else surface
    surface = surface or OPAQUE

    cutoff = first("_AlphaClipThreshold", "_MainTexAlphaCutoff", "_AlphaTestThreshold", "_Cutoff", default=0.5)
    clip = max(first("_AlphaClip", default=0), first("_EnableAlphaTest", default=0), first("_UseAlphaClip", default=0),
               first("_EnableAlphaCutoff", default=0), first("_UseAlphaTest", default=0))
    if fl.get("_MainTexAlphaUse") == 1:                     # Genshin: alpha is a cut-out
        clip = 1
    keywords = data.get("m_ValidKeywords") or data.get("m_ShaderKeywords") or ""
    if "_ALPHATEST_ON" in (keywords if isinstance(keywords, str) else " ".join(map(str, keywords))):
        clip = 1
    if surface == OPAQUE and clip:
        surface = CUT
    return {
        "slots": slots, "floats": fl, "colors": colors, "shader": shader, "surface": surface, "cutoff": cutoff,
        "cull": first("_CullMode", "_Cull", "_CullModeForward", default=2.0),
        "double_sided": bool(first("_DoubleSided", default=0)),
        "stockings": any(first(k, default=0) for k in ("_UseCharacterStockings", "_EnableStocking", "_SilkStockings",
                                                       "_Stocking")),
        "engine": "unity",
    }


def _read_hjt(data: dict, name: str) -> dict:
    slots = {t["slot"]: str(t["name"]) for t in data["textures"]
             if isinstance(t, dict) and t.get("slot") and t.get("name") and not t.get("empty")}
    fl = {k: _number(v) for k, v in (data.get("floats") or {}).items()}
    shader = str(data.get("shader") or "")
    kind = str(data.get("renderType") or "").lower()
    surface = CUT if "cutout" in kind else BLEND if "transparent" in kind else OPAQUE
    # The pack says itself when alpha is a glow or shadow mask instead of see-through
    if surface == BLEND and str(data.get("baseAlpha") or "").lower().startswith("mask"):
        surface = OPAQUE
    return {
        "slots": slots, "floats": fl, "shader": shader, "surface": surface,
        "colors": {k: _color(v) for k, v in (data.get("colors") or {}).items()},
        "cutoff": fl.get("_Cutoff", fl.get("_ClipVal") or 0.5),
        "cull": fl.get("_CullMode", fl.get("_Cull", 2.0)), "double_sided": "dualface" in shader.lower(),
        "stockings": bool(fl.get("_Stocking")), "engine": "unity",
    }


def _read_unreal(data: dict, name: str) -> dict:
    par = data.get("Parameters") or data
    slots = {}
    for k, v in data["Textures"].items():
        if isinstance(v, dict):                             # {"ObjectName": "Texture2D'T_Name'", ...}
            v = str(v.get("ObjectName") or "").strip("'").split("'")[-1]
        if v:
            slots[k] = str(v).split(".")[-1].split("/")[-1].strip("'\"")
    base = ((par.get("Properties") or {}).get("BasePropertyOverrides")) or {}
    # Overrides without a value ("bOverride_TwoSided" alone) mean the default: solid, one-sided
    mode = str(base.get("BlendMode") or "").upper()
    number = par.get("BlendMode")
    if not mode:
        mode = {0: "OPAQUE", 1: "MASKED", 2: "TRANSLUCENT", 3: "ADDITIVE", 4: "MODULATE"}.get(number, "OPAQUE")
    surface = (CUT if "MASKED" in mode else BLEND if "TRANSLUCENT" in mode or "ALPHACOMPOSITE" in mode
               else OVERLAY if "ADDITIVE" in mode or "MODULATE" in mode else OPAQUE)
    switches = par.get("Switches") or {}
    return {
        "slots": slots, "floats": {k: _number(v) for k, v in (par.get("Scalars") or {}).items()},
        "colors": {k: _color(v) for k, v in (par.get("Colors") or {}).items()}, "shader": "",
        "surface": surface, "cutoff": _number(base.get("OpacityMaskClipValue"), 0.3333),
        "cull": 0.0 if base.get("TwoSided") else 2.0, "double_sided": False,
        "stockings": any(v and re.search(r"stocking", k, re.I) for k, v in switches.items()),
        "engine": "unreal",
    }


def _pick(slots: Dict[str, str], order, reject, tex_index) -> Optional[str]:
    low = {k.lower(): v for k, v in slots.items()}
    hits = [low[s] for s in order if s in low]
    for name in hits:
        stem = PurePosixPath(name.replace("\\", "/")).stem
        if not reject.search(stem) and stem.lower() in tex_index:
            return name
    return None


def detect_game(materials: Dict[str, tuple], tex_index: Dict[str, str]) -> str:
    """Best guess of the game from the names its files use."""
    text = []
    for name, data in materials.values():
        text += [name, str((data.get("m_Shader") or {}).get("Name", "") if isinstance(data.get("m_Shader"), dict) else ""),
                 str(data.get("shader") or "")]
        props = data.get("m_SavedProperties") or {}
        text += list(_pairs(props.get("m_TexEnvs"))) + [k for k in _pairs(props.get("m_Floats")) if "AlphaUse" in k]
        text += list(data.get("Textures") or {})
    blob = "\n".join(text + list(tex_index)).lower()
    score: Dict[str, int] = {}
    for game, points, pattern in _GAME_CLUES:
        if re.search(pattern, blob, re.M):
            score[game] = score.get(game, 0) + points
    return max(score, key=score.get) if score else "UNKNOWN"


def load_material_metadata(source_dir: str) -> Dict[str, Dict[str, Any]]:
    """``{material name, lower case: facts}`` for a model pack of any supported game."""
    raw = _load_jsons(source_dir)
    tex_index = index_texture_files(source_dir)
    game = detect_game(raw, tex_index)
    zzz = game == "ZENLESS_ZONE_ZERO"

    def path_of(name):
        return tex_index.get(PurePosixPath(name.replace("\\", "/")).stem.lower()) if name else None

    out: Dict[str, Dict[str, Any]] = {}
    for canon, (mat_name, data) in raw.items():
        facts = (_read_hjt if isinstance(data.get("textures"), list) else
                 _read_unreal if "Textures" in data else _read_unity)(data, mat_name)
        slots, floats = facts["slots"], facts["floats"]
        low = {k.lower(): v for k, v in slots.items()}
        name_l = _GENSHIN_PREFIX.sub("", mat_name.lower())

        albedo = _pick(slots, _ALBEDO_SLOTS, _NOT_ALBEDO, tex_index)
        normal = _pick(slots, _NORMAL_SLOTS, _NOT_NORMAL, tex_index)
        matcaps = [{"slot": k, "name": v, "path": path_of(v)} for k, v in slots.items() if "matcap" in k.lower()]
        emission = next((path_of(v) for k, v in slots.items()
                         if k.lower() in ("_emissionmap", "_emissiontex", "emissivetex", "pm_emissive")
                         and not re.search(r"black", v, re.I)), None)

        surface = facts["surface"]
        is_hair = any(k in name_l for k in ("hair", "bang", "fur")) and "hairpin" not in name_l
        if game == "SILVER_PALACE" and is_hair and surface == CUT:
            surface = OPAQUE  # its alpha only fades the bangs so the eyes shine through; the strands are solid
        overlay = (surface == OVERLAY or bool(_OVERLAY_NAME.search(name_l)) or bool(_OVERLAY_SHADER.search(facts["shader"])))
        if surface == BLEND and not albedo:
            overlay = True  # a see-through layer without a picture is an effect of the game's own shader
        cull = int(round(facts["cull"]))
        clip = surface == CUT
        out[canon] = {
            "material_name": mat_name,
            "game": game,
            "surface": OVERLAY if overlay else surface,
            "normal_green_down": facts["engine"] == "unreal",
            "textures": {
                "main_d": path_of(albedo),
                "light_n": path_of(normal),
                "mask_m": path_of(low.get("_otherdatatex") or low.get("otherdatatex") or ""),
                "mask_a": path_of(low.get("_otherdatatex2") or low.get("otherdatatex2") or ""),
                "eye_e": path_of(low.get("_eyecolormap") or low.get("eyecolormap") or ""),
                "emission": emission,
                "matcaps": matcaps,
                "raw_slots": {k: {"name": v, "path": path_of(v)} for k, v in slots.items()},
            },
            "base_color": next((facts["colors"][k] for k in ("_Color", "_BaseColor", "_MainColor", "BaseColor", "Color")
                                if facts["colors"].get(k)), None),
            # Raw shader parameters (Unreal colors are RGBA floats, scalars are floats) for SH-baking steps.
            "colors": facts.get("colors") or {},
            "scalars": facts.get("floats") or {},
            "floats": {"_Cull": float(cull), "_Cutoff": facts["cutoff"],
                       "_SrcBlend": floats.get("_SrcBlend", 1.0), "_DstBlend": floats.get("_DstBlend", 0.0),
                       "_AlphaClip": float(clip)},
            "is_alpha_clip": clip,
            "is_opaque_shader": surface == OPAQUE,
            "is_double_sided": cull == 0 or facts["double_sided"],
            # The inside has its own picture layout; model packs usually come without that second UV map
            "back_uses_uv2": bool(floats.get("_UseBackFaceUV2") or floats.get("_BackUse2U") or floats.get("_BackFaceUseUV2")),
            "is_hair_material": is_hair,
            "is_eye_material": bool(re.search(r"eye(?!brow|_?lash)|iris|pupil", name_l)),
            "is_face_material": bool(re.search(r"(?<!dual)face|brow|lash", name_l)),
            "is_weapon_material": bool(re.search(r"weapon|katana|sword|(?:^|_)pet(?:_|$)", name_l)),
            "has_socks_matcap": any(any(k in (mc["name"] or "").lower() for k in _STOCKING_NAMES) for mc in matcaps)
            or (facts["stockings"] and not zzz),
        }
    return out
