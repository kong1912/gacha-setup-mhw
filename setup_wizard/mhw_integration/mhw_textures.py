"""JSON-driven MHW: Iceborne texture converter and Kythera Cycles albedo baker.

Pure Blender (``bpy``) + ``numpy`` + Python standard library implementation.
Zero external ``PIL``/Pillow dependencies so it runs cleanly inside Blender 4.2-5.3+.

Designed for integration into ``setup_wizard/mhw_integration/mhw_textures.py``
of the ``PaoloESAN/gacha-setup`` MHW fork, while also supporting standalone use.
"""

from __future__ import annotations

import json
import os
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

import bpy
import numpy as np

# Import upstream gacha-setup ZZZ material JSON parser when available,
# with a clean drop-in fallback for standalone unit testing.
try:
    from ..utils.zzz_material_json import load_zzz_material_jsons, texture_environments
except Exception:
    try:
        from setup_wizard.utils.zzz_material_json import (
            load_zzz_material_jsons,
            texture_environments,
        )
    except Exception:
        load_zzz_material_jsons = None
        texture_environments = None


# ---------------------------------------------------------------------------
# Standalone fallback / extended ZZZ material JSON loader
# ---------------------------------------------------------------------------

def _is_unity_mat_dict(obj: Any) -> bool:
    return isinstance(obj, dict) and (
        "m_SavedProperties" in obj
        or any(k in obj for k in ("floats", "colors", "textures", "keywords"))
    )


def _fallback_load_zzz_material_jsons(folder: str) -> Dict[str, dict]:
    """Standalone equivalent of ``setup_wizard.utils.zzz_material_json.load_zzz_material_jsons``."""
    mat_jsons: Dict[str, dict] = {}
    if not folder or not os.path.isdir(folder):
        return mat_jsons

    ordered_dirs: List[str] = []
    try:
        for entry in sorted(os.listdir(folder), key=str.casefold):
            full = os.path.join(folder, entry)
            if os.path.isdir(full) and entry.lower() in ("materials", "material"):
                ordered_dirs.append(full)
    except OSError:
        pass
    ordered_dirs.append(folder)

    seen_files = set()

    def _scan_dir(d: str) -> None:
        try:
            entries = sorted(os.listdir(d), key=str.casefold)
        except OSError:
            return
        for jf in entries:
            if not jf.lower().endswith(".json") or jf.startswith("."):
                continue
            jpath = os.path.normcase(os.path.abspath(os.path.join(d, jf)))
            if jpath in seen_files or not os.path.isfile(jpath):
                continue
            seen_files.add(jpath)
            try:
                with open(jpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue

            if _is_unity_mat_dict(data):
                stem = os.path.splitext(jf)[0].lower()
                mat_jsons.setdefault(stem, data)
                m_name = (data.get("m_Name") or data.get("name") or "").strip().lower()
                if m_name:
                    mat_jsons.setdefault(m_name, data)
            elif isinstance(data, list):
                for entry in data:
                    if _is_unity_mat_dict(entry):
                        m_name = (entry.get("m_Name") or entry.get("name") or "").strip().lower()
                        if m_name:
                            mat_jsons.setdefault(m_name, entry)

    for d in ordered_dirs:
        _scan_dir(d)
    if not mat_jsons:
        for root, dirs, _ in os.walk(folder):
            dirs[:] = [x for x in dirs if x != "__MACOSX" and not x.startswith(".")]
            _scan_dir(root)
    return mat_jsons


def _fallback_texture_environments(data: dict) -> Optional[dict]:
    if not isinstance(data, dict):
        return None
    saved = data.get("m_SavedProperties")
    raw = saved.get("m_TexEnvs") if isinstance(saved, dict) else None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        return {
            entry.get("Key", entry.get("first")): entry.get("Value", entry.get("second"))
            for entry in raw
            if isinstance(entry, dict) and entry.get("Key", entry.get("first"))
        }
    if isinstance(data.get("textures"), list):
        slots = {}
        for entry in data["textures"]:
            if not isinstance(entry, dict) or not entry.get("slot"):
                continue
            filename = entry.get("file") or entry.get("name") or ""
            if not isinstance(filename, str):
                filename = ""
            name = PurePosixPath(filename.replace("\\", "/")).stem
            empty = entry.get("empty", not bool(filename))
            slots[entry["slot"]] = {"m_Texture": {"IsNull": bool(empty), "Name": name}}
        return slots
    return None


def _load_dispenser_combined_jsons(folder: str) -> Dict[str, dict]:
    """Parse Dispenser ``*.materials.json`` files with top-level ``{"Materials": [...]}`` schema."""
    combined: Dict[str, dict] = {}
    if not folder or not os.path.isdir(folder):
        return combined

    for root, dirs, files in os.walk(folder):
        dirs[:] = [x for x in dirs if x != "__MACOSX" and not x.startswith(".")]
        for fn in sorted(files, key=str.casefold):
            if not fn.lower().endswith(".materials.json"):
                continue
            jpath = os.path.join(root, fn)
            try:
                with open(jpath, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            mats = data.get("Materials") if isinstance(data, dict) else None
            if not isinstance(mats, list):
                continue
            for entry in mats:
                if not isinstance(entry, dict):
                    continue
                m_name = (entry.get("Material") or "").strip()
                if not m_name:
                    continue
                # Convert to Unity-like normalized dict
                tex_envs = {}
                for slot, fname in (entry.get("Textures") or {}).items():
                    if not isinstance(fname, str) or not fname:
                        continue
                    slot_key = slot if slot.startswith("_") else f"_{slot}"
                    stem = PurePosixPath(fname.replace("\\", "/")).stem
                    tex_envs[slot_key] = {"m_Texture": {"IsNull": False, "Name": stem}}
                params = entry.get("Params") or {}
                floats = {}
                for k in ("Cull", "SrcBlend", "DstBlend", "AlphaClip", "DoubleSided", "RenderType"):
                    if k in params and isinstance(params[k], (int, float)):
                        floats[f"_{k}"] = float(params[k])
                # Dispenser Params omits _SrcBlend/_DstBlend on opaque materials; infer from RenderType
                if "_SrcBlend" not in floats and "_RenderType" in floats:
                    if int(floats["_RenderType"]) == 0:
                        floats["_SrcBlend"] = 1.0
                        floats["_DstBlend"] = 0.0
                norm = {
                    "m_Name": m_name,
                    "m_SavedProperties": {"m_TexEnvs": tex_envs, "m_Floats": floats},
                    "Textures": entry.get("Textures") or {},
                    "Parameters": params,
                }
                combined.setdefault(m_name.lower(), norm)
    return combined


def _extract_floats(mat_data: dict) -> Dict[str, float]:
    out: Dict[str, float] = {}
    saved = mat_data.get("m_SavedProperties") if isinstance(mat_data, dict) else None
    raw = saved.get("m_Floats") if isinstance(saved, dict) else None
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, (int, float)):
                out[k] = float(v)
    elif isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            k = entry.get("Key", entry.get("first"))
            v = entry.get("Value", entry.get("second"))
            if k and isinstance(v, (int, float)):
                out[str(k)] = float(v)
    # Fallback to compact 'floats' or Dispenser 'Parameters'
    for alt_key in ("floats", "Parameters"):
        alt = mat_data.get(alt_key) if isinstance(mat_data, dict) else None
        if isinstance(alt, dict):
            for k, v in alt.items():
                if isinstance(v, (int, float)):
                    key = k if k.startswith("_") else f"_{k}"
                    out.setdefault(key, float(v))
    return out


def _index_texture_files(source_dir: str) -> Dict[str, str]:
    """Case-insensitive stem -> absolute path index for PNG/TGA/DDS files under ``source_dir``."""
    idx: Dict[str, str] = {}
    if not source_dir or not os.path.isdir(source_dir):
        return idx
    exts = {".png", ".tga", ".dds"}
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [x for x in dirs if x != "__MACOSX" and not x.startswith(".")]
        for fn in sorted(files, key=str.casefold):
            ext = os.path.splitext(fn)[1].lower()
            if ext not in exts:
                continue
            stem = os.path.splitext(fn)[0].lower()
            full = os.path.abspath(os.path.join(root, fn))
            # Prefer PNG over other formats if duplicate stems exist
            if stem not in idx or ext == ".png":
                idx[stem] = full
    return idx


def load_material_metadata(source_dir: str) -> Dict[str, Dict[str, Any]]:
    """Load and normalize ZZZ material metadata from both HJT and Dispenser folder layouts.

    Uses ``setup_wizard.utils.zzz_material_json`` when available, augmented with
    Dispenser ``*.materials.json`` combined-dict support and disk texture resolution.
    """
    loader = load_zzz_material_jsons or _fallback_load_zzz_material_jsons
    tex_env_fn = texture_environments or _fallback_texture_environments

    raw_jsons = dict(loader(source_dir))
    # Augment with Dispenser combined *.materials.json for any missing materials
    for key, val in _load_dispenser_combined_jsons(source_dir).items():
        raw_jsons.setdefault(key, val)

    tex_index = _index_texture_files(source_dir)

    # Deduplicate aliases (e.g. filename stem vs m_Name) by canonical material name
    by_canonical: Dict[str, Dict[str, Any]] = {}
    for key, data in raw_jsons.items():
        mat_name = (data.get("m_Name") or data.get("Name") or data.get("name") or key).strip()
        canon = mat_name.lower()
        if canon in by_canonical:
            continue

        slots = tex_env_fn(data) or {}
        resolved: Dict[str, Any] = {
            "main_d": None,
            "light_n": None,
            "mask_m": None,
            "mask_a": None,
            "eye_e": None,
            "face_lightmap": None,
            "matcaps": [],
            "raw_slots": {},
        }

        def _resolve_tex_name(raw_name: str) -> Optional[str]:
            if not raw_name:
                return None
            stem = PurePosixPath(raw_name.replace("\\", "/")).stem.lower()
            return tex_index.get(stem)

        for slot_name, slot_val in slots.items():
            ref = slot_val.get("m_Texture") if isinstance(slot_val, dict) else None
            if not isinstance(ref, dict) or ref.get("IsNull") is True:
                continue
            tname = (ref.get("Name") or "").strip()
            if not tname:
                continue
            fpath = _resolve_tex_name(tname)
            resolved["raw_slots"][slot_name] = {"name": tname, "path": fpath}
            sl = slot_name.lower()
            tl = tname.lower()
            if sl in ("_maintex", "maintex"):
                resolved["main_d"] = fpath
            elif sl in ("_lighttex", "lighttex", "_bumpmap", "bumpmap"):
                if "face_lightmap" in tl or "facelightmap" in tl:
                    resolved["face_lightmap"] = fpath
                else:
                    resolved["light_n"] = fpath
            elif sl in ("_otherdatatex", "otherdatatex"):
                resolved["mask_m"] = fpath
            elif sl in ("_otherdatatex2", "otherdatatex2"):
                resolved["mask_a"] = fpath
            elif sl in ("_eyecolormap", "eyecolormap"):
                resolved["eye_e"] = fpath
            elif "matcap" in sl:
                resolved["matcaps"].append({"slot": slot_name, "name": tname, "path": fpath})

        floats = _extract_floats(data)
        cull = floats.get("_Cull", 2.0)
        src_blend = floats.get("_SrcBlend", 1.0)
        dst_blend = floats.get("_DstBlend", 0.0)
        alpha_clip = floats.get("_AlphaClip", 0.0)
        double_sided = (int(round(cull)) == 0) or (int(round(floats.get("_DoubleSided", 0.0))) == 1)
        is_opaque_shader = (
            int(round(src_blend)) == 1
            and int(round(dst_blend)) == 0
            and int(round(alpha_clip)) == 0
        )

        nl = mat_name.lower()
        is_hair = any(k in nl for k in ("hair", "bang", "fur")) and "hairpin" not in nl
        is_eye = ("eye" in nl) and ("eyebrow" not in nl) and ("eyelash" not in nl)
        is_face = ("face" in nl) or ("eyebrow" in nl) or ("lash" in nl)
        is_weapon = any(k in nl for k in ("weapon", "katana", "pet", "sword"))
        has_socks_matcap = any(
            any(k in (mc["name"] or "").lower() for k in ("socks", "stocking", "tights"))
            for mc in resolved["matcaps"]
        )

        by_canonical[canon] = {
            "material_name": mat_name,
            "textures": resolved,
            "floats": {
                "_Cull": cull,
                "_SrcBlend": src_blend,
                "_DstBlend": dst_blend,
                "_AlphaClip": alpha_clip,
            },
            "is_opaque_shader": is_opaque_shader,
            "is_double_sided": double_sided,
            "is_hair_material": is_hair,
            "is_eye_material": is_eye,
            "is_face_material": is_face,
            "is_weapon_material": is_weapon,
            "has_socks_matcap": has_socks_matcap,
        }

    return by_canonical


# ---------------------------------------------------------------------------
# Pure Blender + NumPy Image I/O (Zero PIL dependency)
# ---------------------------------------------------------------------------

def _load_image_rgba_u8(filepath: str) -> Tuple[np.ndarray, int, int]:
    """Load an image via ``bpy.data.images`` in Non-Color space as ``(H, W, 4) uint8``."""
    img = bpy.data.images.load(filepath, check_existing=False)
    try:
        # Non-Color prevents sRGB->Linear conversion on raw pixel reads
        img.colorspace_settings.name = "Non-Color"
        w, h = int(img.size[0]), int(img.size[1])
        if w <= 0 or h <= 0:
            raise ValueError(f"Failed to read image dimensions from {filepath}")
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = np.clip(np.rint(buf * 255.0), 0, 255).astype(np.uint8).reshape((h, w, 4))
        return arr, w, h
    finally:
        bpy.data.images.remove(img)


def _save_image_rgba_u8(arr_u8: np.ndarray, out_path: str) -> None:
    """Save a ``(H, W, 4) uint8`` array to a PNG using ``bpy.data.images`` (no color transform)."""
    if arr_u8.ndim != 3 or arr_u8.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) RGBA array, got {arr_u8.shape}")
    h, w, _ = arr_u8.shape
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    img = bpy.data.images.new(
        name="__mhw_tex_export_tmp__",
        width=w,
        height=h,
        alpha=True,
        float_buffer=False,
    )
    try:
        img.colorspace_settings.name = "Non-Color"
        img.file_format = "PNG"
        img.filepath_raw = os.path.abspath(out_path)
        flat = (arr_u8.astype(np.float32) / 255.0).ravel()
        img.pixels.foreach_set(flat)
        img.save()
    finally:
        bpy.data.images.remove(img)


# ---------------------------------------------------------------------------
# MHW Texture Conversion Primitives
# ---------------------------------------------------------------------------

def convert_albedo_to_bml(
    src_path: str,
    out_path: str,
    flatten_alpha: bool = True,
    lift_dark_tights: bool = True,
    has_socks_matcap: bool = False,
    dark_luma_threshold: float = 15.0,
    lift_target_luma: float = 30.0,
    mmd_atlas_override_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert ZZZ ``_D`` albedo PNG to MHW-ready ``*_BML.png`` (sRGB BC7 target).

    - When ``mmd_atlas_override_path`` is supplied and exists, uses it as a zero-bake
      atlas drop-in (e.g. Official MMD ``tex/髮.png`` for shaded tights + opaque bangs).
    - Flattens soft-alpha shader masks (``1..249``) to opaque ``255`` when ``flatten_alpha=True``
      so MHW never renders stippled screen-door dither on opaque hair/cloth.
    - Lifts MatCap-dependent near-pitch-black tights (``luma < dark_luma_threshold``)
      via a smooth shadow-lift curve so legs remain legible in MHW without MatCap shaders.
    """
    used_override = False
    active_src = src_path
    if mmd_atlas_override_path and os.path.isfile(mmd_atlas_override_path):
        active_src = mmd_atlas_override_path
        used_override = True

    arr, w, h = _load_image_rgba_u8(active_src)
    orig_alpha = arr[:, :, 3].copy()
    soft_alpha_px = int(np.sum((orig_alpha > 0) & (orig_alpha < 250)))
    zero_alpha_px = int(np.sum(orig_alpha == 0))

    rgb_f = arr[:, :, :3].astype(np.float32)
    luma_before = 0.2126 * rgb_f[:, :, 0] + 0.7152 * rgb_f[:, :, 1] + 0.0722 * rgb_f[:, :, 2]

    # Detect & lift pitch-black MatCap-dependent tights (skip when using already-shaded MMD override)
    lifted_px = 0
    dark_luma_before = None
    dark_luma_after = None
    if lift_dark_tights and not used_override:
        dark_mask = (luma_before < dark_luma_threshold) & (orig_alpha >= 250)
        dark_share = float(dark_mask.mean())
        # Trigger if material declares socks MatCap OR significant near-pitch-black opaque area (>1.5%)
        if has_socks_matcap or dark_share >= 0.015:
            lifted_px = int(dark_mask.sum())
            if lifted_px > 0:
                dark_luma_before = float(luma_before[dark_mask].mean())
                # Smooth shadow-lift curve: strongest lift near black (0), tapering smoothly to 0 at threshold
                t = np.clip((dark_luma_threshold - luma_before) / max(1.0, dark_luma_threshold), 0.0, 1.0)
                smooth = t * t * (3.0 - 2.0 * t)
                boost = smooth * max(0.0, lift_target_luma - dark_luma_before)
                for ch in range(3):
                    rgb_f[:, :, ch] = np.where(dark_mask, np.clip(rgb_f[:, :, ch] + boost, 0.0, 255.0), rgb_f[:, :, ch])
                luma_after = 0.2126 * rgb_f[:, :, 0] + 0.7152 * rgb_f[:, :, 1] + 0.0722 * rgb_f[:, :, 2]
                dark_luma_after = float(luma_after[dark_mask].mean())

    out = np.empty_like(arr)
    out[:, :, :3] = np.clip(np.rint(rgb_f), 0, 255).astype(np.uint8)
    if flatten_alpha:
        out[:, :, 3] = 255
    else:
        out[:, :, 3] = orig_alpha

    _save_image_rgba_u8(out, out_path)

    return {
        "source": os.path.abspath(active_src),
        "output": os.path.abspath(out_path),
        "width": w,
        "height": h,
        "used_mmd_override": used_override,
        "alpha_flattened": bool(flatten_alpha),
        "soft_alpha_px_before": soft_alpha_px,
        "zero_alpha_px_before": zero_alpha_px,
        "alpha_min_after": int(out[:, :, 3].min()),
        "dark_tights_lifted_px": lifted_px,
        "dark_region_luma_before": round(dark_luma_before, 2) if dark_luma_before is not None else None,
        "dark_region_luma_after": round(dark_luma_after, 2) if dark_luma_after is not None else None,
    }


def convert_normal_zzz_to_mhw_nm(src_path: str, out_path: str, flip_green: bool = False) -> Dict[str, Any]:
    """Convert ZZZ ``_N`` (green-up RG + AO-packed B) to MHW ``*_NM.png`` (RG unchanged, B=0).

    Green is NOT flipped. Vanilla MHW normal maps are green-up like ZZZ's (curl test on 42 vanilla
    ``_NM``: 41 green-up; ZZZ ``_N``: 3 of 3 green-up), and vanilla ``.mod3`` files store the same
    tangent/bitangent handedness MHW Model Editor exports. ``flip_green`` is only for a source
    known to be DirectX style.

    In MHWI ``PL_Mt``, ``NormalMap.B`` drives the EFX rim/emissive mask (NOT normal Z),
    and ``_NM`` encodes as 2-channel linear ``BC5_UNORM`` (format 26, ``u32@17 = 0``,
    NEVER ``-srgb``). Zeroing ``B`` protects both intermediate inspection and BC7 fallback.
    """
    arr, w, h = _load_image_rgba_u8(src_path)
    out = np.empty_like(arr)
    out[:, :, 0] = arr[:, :, 0]                 # X unchanged
    out[:, :, 1] = (255 - arr[:, :, 1]) if flip_green else arr[:, :, 1]
    out[:, :, 2] = 0                            # Strip ZZZ AO-packed Blue (MHW PL_Mt EFX mask = 0)
    out[:, :, 3] = 255

    _save_image_rgba_u8(out, out_path)

    return {
        "source": os.path.abspath(src_path),
        "output": os.path.abspath(out_path),
        "width": w,
        "height": h,
        "mean_r": round(float(out[:, :, 0].mean()), 2),
        "mean_g_before": round(float(arr[:, :, 1].mean()), 2),
        "mean_g_after": round(float(out[:, :, 1].mean()), 2),
        "mean_b_before": round(float(arr[:, :, 2].mean()), 2),
        "mean_b_after": round(float(out[:, :, 2].mean()), 2),
        "g_flipped": bool(flip_green),
        "b_zeroed": True,
    }


def convert_masks_to_mhw_rmt(
    mask_m_path: Optional[str],
    mask_a_path: Optional[str],
    out_path: str,
    is_hair: bool = False,
    hair_roughness: float = 0.90,
    default_resolution: int = 512,
) -> Dict[str, Any]:
    """Synthesize MHW linear ``*_RMT.png`` (R=Roughness, G=Metallic, B=1.0/Occlusion, A=255).

    For hair materials, enforces flat matte roughness ``R = round(hair_roughness * 255)``
    (default ``0.90`` -> ``230/255`` per ``mhw-textures-paint/SKILL.md`` §2) so anime hair
    never produces harsh specular/moonlight sheen in game.
    """
    if mask_m_path and os.path.isfile(mask_m_path):
        m_arr, w, h = _load_image_rgba_u8(mask_m_path)
    else:
        m_arr = None
        w = h = default_resolution

    out = np.empty((h, w, 4), dtype=np.uint8)

    if is_hair:
        r_val = int(np.clip(round(hair_roughness * 255.0), 0, 255))
        out[:, :, 0] = r_val
        out[:, :, 1] = 0
        out[:, :, 2] = 255
        out[:, :, 3] = 255
        mode = "hair_matte_0.90"
    elif m_arr is not None:
        # ZZZ _M (OtherDataTex): R encodes specular/smoothness region, G encodes metallic intensity
        m_r = m_arr[:, :, 0].astype(np.float32)
        m_g = m_arr[:, :, 1].astype(np.float32)
        # Convert smoothness-like R into balanced MHW roughness [0.25..0.92]
        rough = np.clip(235.0 - 0.55 * m_r, 64.0, 235.0)
        # Keep metallic mostly where ZZZ M.G signals metal (> 20)
        metal = np.where(m_g > 20.0, np.clip(m_g * 1.15, 0.0, 255.0), 0.0)
        out[:, :, 0] = np.rint(rough).astype(np.uint8)
        out[:, :, 1] = np.rint(metal).astype(np.uint8)
        out[:, :, 2] = 255
        out[:, :, 3] = 255
        mode = "derived_from_zzz_M"
    else:
        # Matte fallback (e.g. face/skin without _M map)
        out[:, :, 0] = 215  # ~0.84 roughness
        out[:, :, 1] = 0
        out[:, :, 2] = 255
        out[:, :, 3] = 255
        mode = "matte_fallback"

    _save_image_rgba_u8(out, out_path)

    return {
        "source_m": os.path.abspath(mask_m_path) if mask_m_path and os.path.isfile(mask_m_path) else None,
        "source_a": os.path.abspath(mask_a_path) if mask_a_path and os.path.isfile(mask_a_path) else None,
        "output": os.path.abspath(out_path),
        "width": w,
        "height": h,
        "mode": mode,
        "mean_r_roughness": round(float(out[:, :, 0].mean()), 2),
        "mean_g_metallic": round(float(out[:, :, 1].mean()), 2),
        "mean_b_occlusion": round(float(out[:, :, 2].mean()), 2),
    }


# ---------------------------------------------------------------------------
# High-Level Batch Converter + TexConv Manifest Builder
# ---------------------------------------------------------------------------

def convert_character_textures(
    source_dir: str,
    out_dir: str,
    lift_matcap_tights: bool = True,
    mmd_atlas_override_path: Optional[str] = None,
    skip_weapon_materials: bool = True,
    hair_roughness: float = 0.90,
) -> Dict[str, Any]:
    """Convert all ZZZ character textures in ``source_dir`` to MHW PNGs + ``texconv_manifest.json``."""
    os.makedirs(out_dir, exist_ok=True)
    materials = load_material_metadata(source_dir)

    manifest_entries: List[Dict[str, Any]] = []
    material_reports: Dict[str, Any] = {}
    converted_bml: Dict[str, str] = {}
    converted_nm: Dict[str, str] = {}
    converted_rmt: Dict[str, str] = {}

    for canon, info in sorted(materials.items()):
        mname = info["material_name"]
        if skip_weapon_materials and info["is_weapon_material"]:
            continue

        tex = info["textures"]
        mrep: Dict[str, Any] = {
            "material_name": mname,
            "is_opaque_shader": info["is_opaque_shader"],
            "is_double_sided": info["is_double_sided"],
            "is_hair_material": info["is_hair_material"],
            "has_socks_matcap": info["has_socks_matcap"],
            "outputs": {},
        }

        # 1. Albedo -> *_BML.png
        d_path = tex.get("main_d")
        if d_path and os.path.isfile(d_path):
            d_stem = os.path.splitext(os.path.basename(d_path))[0]
            # Strip trailing _D if present for cleaner MHW naming
            base_stem = d_stem[:-2] if d_stem.lower().endswith("_d") else d_stem
            is_eye_soft = info["is_eye_material"]
            bml_key = f"{base_stem.lower()}_{'eye' if is_eye_soft else 'opaque'}"
            if bml_key not in converted_bml:
                suffix = "_Eye_BML.png" if is_eye_soft else "_BML.png"
                bml_out = os.path.join(out_dir, f"{base_stem}{suffix}")
                # Apply MMD override only to Body Map1 / socks-matcap atlas if provided
                override = (
                    mmd_atlas_override_path
                    if (mmd_atlas_override_path and (info["has_socks_matcap"] or "map1" in base_stem.lower()))
                    else None
                )
                bml_res = convert_albedo_to_bml(
                    src_path=d_path,
                    out_path=bml_out,
                    flatten_alpha=(not is_eye_soft),
                    lift_dark_tights=(lift_matcap_tights and not info["is_face_material"] and not is_eye_soft),
                    has_socks_matcap=info["has_socks_matcap"],
                    mmd_atlas_override_path=override,
                )
                converted_bml[bml_key] = bml_out
                if is_eye_soft:
                    manifest_entries.append({
                        "file": os.path.basename(bml_out),
                        "role": "albedo_eye_alpha",
                        "tex_format_id": 9,
                        "dxgi_format": "R8G8B8A8_UNORM_SRGB",
                        "u32_17_srgb": 1,
                        "texconv_args": ["-f", "R8G8B8A8_UNORM_SRGB", "-srgb", "-y"],
                        "notes": "Eye texture retains alpha for soft iris highlights; use hard-cut 0.5 per mip or separate 00700406 highlight material in MRL3.",
                        "stats": bml_res,
                    })
                else:
                    manifest_entries.append({
                        "file": os.path.basename(bml_out),
                        "role": "albedo_bml",
                        "tex_format_id": 31,
                        "dxgi_format": "BC7_UNORM_SRGB",
                        "u32_17_srgb": 1,
                        "texconv_args": ["-f", "BC7_UNORM_SRGB", "-srgb", "-y"],
                        "notes": "sRGB albedo with flattened opaque alpha (no dither speckles).",
                        "stats": bml_res,
                    })
            mrep["outputs"]["bml"] = converted_bml[bml_key]

        # 2. Normal (_N) -> *_NM.png (BC5 linear, RG kept, B zeroed)
        n_path = tex.get("light_n")
        if n_path and os.path.isfile(n_path):
            n_stem = os.path.splitext(os.path.basename(n_path))[0]
            base_stem = n_stem[:-2] if n_stem.lower().endswith("_n") else n_stem
            nm_key = base_stem.lower()
            if nm_key not in converted_nm:
                nm_out = os.path.join(out_dir, f"{base_stem}_NM.png")
                nm_res = convert_normal_zzz_to_mhw_nm(n_path, nm_out)
                converted_nm[nm_key] = nm_out
                manifest_entries.append({
                    "file": os.path.basename(nm_out),
                    "role": "normal_nm",
                    "tex_format_id": 26,
                    "dxgi_format": "BC5_UNORM",
                    "u32_17_srgb": 0,
                    "texconv_args": ["-f", "BC5_UNORM", "-y"],
                    "notes": "Linear tangent-space normal: R/G kept as in the game (MHW is green-up too), ZZZ AO-packed B zeroed (MHW PL_Mt EFX safety). NEVER pass -srgb.",
                    "stats": nm_res,
                })
            mrep["outputs"]["nm"] = converted_nm[nm_key]

        # 3. RMT (_M/_A -> *_RMT.png; hair gets dedicated 0.90 matte RMT!)
        m_path = tex.get("mask_m")
        a_path = tex.get("mask_a")
        if info["is_hair_material"]:
            rmt_stem = f"{mname}_Hair"
            rmt_key = f"hair::{rmt_stem.lower()}"
        elif m_path and os.path.isfile(m_path):
            ms = os.path.splitext(os.path.basename(m_path))[0]
            rmt_stem = ms[:-2] if ms.lower().endswith("_m") else ms
            rmt_key = f"body::{rmt_stem.lower()}"
        else:
            rmt_stem = f"{mname}"
            rmt_key = f"fallback::{rmt_stem.lower()}"

        if rmt_key not in converted_rmt:
            rmt_out = os.path.join(out_dir, f"{rmt_stem}_RMT.png")
            rmt_res = convert_masks_to_mhw_rmt(
                mask_m_path=m_path,
                mask_a_path=a_path,
                out_path=rmt_out,
                is_hair=info["is_hair_material"],
                hair_roughness=hair_roughness,
            )
            converted_rmt[rmt_key] = rmt_out
            manifest_entries.append({
                "file": os.path.basename(rmt_out),
                "role": "rmt_hair" if info["is_hair_material"] else "rmt",
                "tex_format_id": 30,
                "dxgi_format": "BC7_UNORM",
                "u32_17_srgb": 1,
                "texconv_args": ["-f", "BC7_UNORM", "-y"],
                "notes": (
                    f"Hair RMT forced matte R={round(hair_roughness*255)} ({hair_roughness:.2f} roughness) per mhw-textures-paint."
                    if info["is_hair_material"]
                    else "Linear RMT (R=roughness, G=metallic, B=1.0). NEVER pass -srgb."
                ),
                "stats": rmt_res,
            })
        mrep["outputs"]["rmt"] = converted_rmt[rmt_key]
        material_reports[mname] = mrep

    manifest = {
        "schema_version": 1,
        "source_dir": os.path.abspath(source_dir),
        "output_dir": os.path.abspath(out_dir),
        "material_count": len(material_reports),
        "texture_count": len(manifest_entries),
        "texconv_rules": {
            "albedo_bml": "texconv.exe -f BC7_UNORM_SRGB -srgb -y <file>  (MHW .tex fmt=31, u32@17=1)",
            "normal_nm": "texconv.exe -f BC5_UNORM -y <file>  (MHW .tex fmt=26, u32@17=0; NO -srgb)",
            "rmt": "texconv.exe -f BC7_UNORM -y <file>  (MHW .tex fmt=30, u32@17=1; NO -srgb)",
            "albedo_eye_alpha": "texconv.exe -f R8G8B8A8_UNORM_SRGB -srgb -y <file>  (MHW .tex fmt=9, u32@17=1)",
        },
        "textures": manifest_entries,
        "materials": material_reports,
    }

    manifest_path = os.path.join(out_dir, "texconv_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    return {
        "manifest_path": os.path.abspath(manifest_path),
        "material_count": len(material_reports),
        "texture_count": len(manifest_entries),
        "double_sided_materials": [
            m["material_name"] for m in material_reports.values() if m["is_double_sided"]
        ],
        "manifest": manifest,
    }


# ---------------------------------------------------------------------------
# Optional Kythera V2.1 Cycles Diffuse Albedo Baker (Verified Tap Fix)
# ---------------------------------------------------------------------------

def _find_light_accumulation_tap(node_tree: bpy.types.NodeTree):
    """Locate ``Light Accumulation.inputs['Diffuse Light']`` (e.g. ``Mix.013`` RGBA) inside a node tree."""
    for node in node_tree.nodes:
        is_la = (
            node.bl_idname == "ShaderNodeLightAccumulation"
            or "light accumulation" in (node.name or "").lower()
            or "light accumulation" in (node.label or "").lower()
        )
        if is_la:
            inp = node.inputs.get("Diffuse Light")
            if inp is not None and inp.is_linked:
                return node, inp.links[0].from_socket
    return None, None


def bake_kythera_diffuse_albedo(
    mesh_obj: bpy.types.Object,
    material: bpy.types.Material,
    out_path: str,
    resolution: int = 2048,
    margin: int = 8,
    samples: int = 4,
) -> Dict[str, Any]:
    """Bake a Cycles EMIT albedo from a ``Kythera's ZZZ Shader V2.1`` material.

    Raw Cycles ``EMIT`` baking on Kythera returns pure black (``0.0%`` nonzero) because
    the shader terminates in Blender 5.2+'s Eevee-only ``ShaderNodeLightAccumulation``.
    This helper clones the shader group non-destructively, taps the RGBA socket feeding
    ``Light Accumulation.inputs['Diffuse Light']`` (``Mix.013``) directly into a
    ``ShaderNodeEmission`` -> ``Group Output``, runs Cycles ``EMIT`` bake, saves the PNG,
    and restores the scene and material untouched.
    """
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("mesh_obj must be a Blender MESH object")
    if material is None or not material.node_tree:
        raise ValueError("material must have a valid node tree")

    scene = bpy.context.scene
    orig_engine = scene.render.engine
    orig_device = getattr(scene.cycles, "device", "CPU") if hasattr(scene, "cycles") else "CPU"
    orig_samples = getattr(scene.cycles, "samples", 16) if hasattr(scene, "cycles") else 16
    orig_active = bpy.context.view_layer.objects.active
    orig_selected = [o for o in bpy.context.selected_objects]

    nt = material.node_tree
    cloned_group = None
    group_node = None
    orig_group_tree = None
    bake_img = None
    bake_tex_node = None
    tapped_socket_label = None

    try:
        # 1. Find Kythera shader group node (or direct Light Accumulation node)
        target_group_node = None
        for node in nt.nodes:
            if node.type == "GROUP" and node.node_tree is not None:
                la_node, tap_sock = _find_light_accumulation_tap(node.node_tree)
                if la_node is not None and tap_sock is not None:
                    target_group_node = node
                    break

        if target_group_node is not None:
            group_node = target_group_node
            orig_group_tree = group_node.node_tree
            cloned_group = orig_group_tree.copy()
            group_node.node_tree = cloned_group

            _, tap_sock = _find_light_accumulation_tap(cloned_group)
            tapped_socket_label = f"{tap_sock.node.name}.{tap_sock.name} ({tap_sock.type})"

            emi = cloned_group.nodes.new("ShaderNodeEmission")
            emi.inputs["Strength"].default_value = 1.0
            cloned_group.links.new(tap_sock, emi.inputs["Color"])

            gout = next((n for n in cloned_group.nodes if n.type == "GROUP_OUTPUT"), None)
            if gout is None or not gout.inputs:
                raise RuntimeError("Cloned Kythera shader group has no Group Output")
            # Wire emission to first shader output socket
            out_sock = next((s for s in gout.inputs if s.type == "SHADER"), gout.inputs[0])
            for lk in list(out_sock.links):
                cloned_group.links.remove(lk)
            cloned_group.links.new(emi.outputs["Emission"], out_sock)
        else:
            # Direct node-tree fallback (no wrapper group)
            la_node, tap_sock = _find_light_accumulation_tap(nt)
            if la_node is None or tap_sock is None:
                raise RuntimeError(
                    f"Material '{material.name}' does not contain a Light Accumulation 'Diffuse Light' tap."
                )
            tapped_socket_label = f"{tap_sock.node.name}.{tap_sock.name} ({tap_sock.type})"
            emi = nt.nodes.new("ShaderNodeEmission")
            nt.links.new(tap_sock, emi.inputs["Color"])
            mout = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
            if mout is None:
                raise RuntimeError(f"Material '{material.name}' has no Material Output")
            for lk in list(mout.inputs["Surface"].links):
                nt.links.remove(lk)
            nt.links.new(emi.outputs["Emission"], mout.inputs["Surface"])

        # 2. Create bake target image and active TEX_IMAGE node
        bake_img = bpy.data.images.new(
            name="__mhw_kythera_bake__",
            width=resolution,
            height=resolution,
            alpha=True,
            float_buffer=False,
        )
        bake_img.colorspace_settings.name = "sRGB"
        bake_tex_node = nt.nodes.new("ShaderNodeTexImage")
        bake_tex_node.image = bake_img
        for n in nt.nodes:
            n.select = False
        bake_tex_node.select = True
        nt.nodes.active = bake_tex_node

        # 3. Configure Cycles CPU EMIT bake
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        mesh_obj.select_set(True)
        bpy.context.view_layer.objects.active = mesh_obj

        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.render.bake.margin = margin
        scene.render.bake.use_clear = True

        bpy.ops.object.bake(type="EMIT")

        # 4. Measure baked pixels & save PNG
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        bake_img.file_format = "PNG"
        bake_img.filepath_raw = os.path.abspath(out_path)
        bake_img.save()

        arr, w, h = _load_image_rgba_u8(out_path)
        rgb = arr[:, :, :3].astype(np.float32)
        nonzero_pct = float((rgb.max(axis=2) > 0).mean() * 100.0)
        mean_rgb = [round(float(rgb[:, :, c].mean()), 2) for c in range(3)]
        max_rgb = [round(float(rgb[:, :, c].max()), 2) for c in range(3)]

        return {
            "succeeded": nonzero_pct > 0.5,
            "material": material.name,
            "mesh": mesh_obj.name,
            "tapped_socket": tapped_socket_label,
            "output": os.path.abspath(out_path),
            "resolution": [w, h],
            "nonzero_pct": round(nonzero_pct, 2),
            "mean_rgb": mean_rgb,
            "max_rgb": max_rgb,
        }
    finally:
        # Always restore material & scene state cleanly
        if bake_tex_node is not None and bake_tex_node.name in nt.nodes:
            nt.nodes.remove(bake_tex_node)
        if group_node is not None and orig_group_tree is not None:
            group_node.node_tree = orig_group_tree
        if cloned_group is not None and cloned_group.users == 0:
            bpy.data.node_groups.remove(cloned_group)
        if bake_img is not None and bake_img.name in bpy.data.images:
            bpy.data.images.remove(bake_img)
        scene.render.engine = orig_engine
        if hasattr(scene, "cycles"):
            scene.cycles.device = orig_device
            scene.cycles.samples = orig_samples
        bpy.ops.object.select_all(action="DESELECT")
        for o in orig_selected:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if orig_active is not None and orig_active.name in bpy.data.objects:
            bpy.context.view_layer.objects.active = orig_active
