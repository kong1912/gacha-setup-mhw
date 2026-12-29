"""JSON-driven MHW: Iceborne texture converter and Kythera Cycles albedo baker.

Pure Blender (``bpy``) + ``numpy`` + Python standard library implementation.
Zero external ``PIL``/Pillow dependencies so it runs cleanly inside Blender 4.2-5.3+.

Designed for integration into ``setup_wizard/mhw_integration/mhw_textures.py``
of the ``PaoloESAN/gacha-setup`` MHW fork, while also supporting standalone use.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import bpy
import numpy as np

from .mhw_materials import BLEND, CUT, canonical_material_name, load_material_metadata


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
# Matcap tights: find the exact texture area instead of touching every dark pixel
# ---------------------------------------------------------------------------

LINING_PALETTE_IMAGE = "MHW_Cloth_InnerLining_BML"

LEG_BONE_KEYWORDS = ("thigh", "calf", "knee")


def _mesh_islands(me, weld: bool = True) -> Dict[int, List[int]]:
    """Polygon indices per connected piece. ``weld`` joins pieces across UV seams (same position)."""
    parent = list(range(len(me.vertices)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: Dict[tuple, int] = {}
    for v in me.vertices if weld else ():
        key = tuple(round(c * 20000) for c in v.co)
        parent[find(v.index)] = find(seen.setdefault(key, v.index))
    for p in me.polygons:
        for vi in p.vertices[1:]:
            parent[find(vi)] = find(p.vertices[0])
    out: Dict[int, List[int]] = {}
    for p in me.polygons:
        out.setdefault(find(p.vertices[0]), []).append(p.index)
    return out


def _raster_uv(me, poly_indices, w: int, h: int, pad: int = 6) -> np.ndarray:
    """Boolean ``(H, W)`` mask of the texels these polygons use (rows bottom-up like Blender pixels)."""
    mask = np.zeros((h, w), bool)
    uv = me.uv_layers[0].data
    for pi in poly_indices:
        loops = me.polygons[pi].loop_indices
        pts = np.array([uv[li].uv[:] for li in loops], dtype=np.float64)
        pts -= np.floor(pts.mean(axis=0))
        pts *= (w, h)
        for k in range(1, len(pts) - 1):
            a, b, c = pts[0], pts[k], pts[k + 1]
            x0, y0 = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
            x1, y1 = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
            den = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
            if abs(den) < 1e-9:
                continue
            gy, gx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
            px, py = gx + 0.5, gy + 0.5
            u = ((px - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (py - a[1])) / den
            v = ((b[0] - a[0]) * (py - a[1]) - (px - a[0]) * (b[1] - a[1])) / den
            hit = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
            mask[gy[hit] % h, gx[hit] % w] = True
    for _ in range(pad):  # bleed into the gutter so mipmaps do not pull the old black back in
        grown = mask.copy()
        grown[1:] |= mask[:-1]
        grown[:-1] |= mask[1:]
        grown[:, 1:] |= mask[:, :-1]
        grown[:, :-1] |= mask[:, 1:]
        mask = grown
    return mask


def find_tights_masks(meshes, materials: Dict[str, Dict[str, Any]], max_luma: float = 8.0) -> Dict[str, np.ndarray]:
    """``{albedo path: mask}`` of near-black leg pieces whose material relies on a socks/tights matcap."""
    masks: Dict[str, np.ndarray] = {}
    for obj in meshes or []:
        if obj.type != "MESH" or not obj.data.uv_layers or obj.name.startswith("MHW_Outline_"):
            continue
        me = obj.data
        slot_path = {}
        for i, m in enumerate(me.materials):
            info = materials.get(canonical_material_name(m.name)) if m else None
            path = info["textures"].get("main_d") if info and info["has_socks_matcap"] else None
            if path and os.path.isfile(path):
                slot_path[i] = path
        if not slot_path:
            continue
        leg = {g.index for g in obj.vertex_groups if any(k in g.name.lower() for k in LEG_BONE_KEYWORDS)}
        images = {p: _load_image_rgba_u8(p) for p in set(slot_path.values())}
        uv = me.uv_layers[0].data
        found = []
        for polys in _mesh_islands(me).values():
            polys = [pi for pi in polys if me.polygons[pi].material_index in slot_path]
            if not polys:
                continue
            verts = {vi for pi in polys for vi in me.polygons[pi].vertices}
            leg_w = sum(g.weight for vi in verts for g in me.vertices[vi].groups if g.group in leg)
            if leg_w < 0.4 * len(verts):
                continue
            path = slot_path[me.polygons[polys[0]].material_index]
            arr, w, h = images[path]
            luma = []
            for pi in polys:
                c = np.mean([uv[li].uv[:] for li in me.polygons[pi].loop_indices], axis=0) % 1.0
                luma.append(float(arr[int(c[1] * h) % h, int(c[0] * w) % w, :3] @ np.array([0.2126, 0.7152, 0.0722])))
            if np.median(luma) > max_luma:
                continue
            found.append((sum(me.polygons[pi].area for pi in polys), path, polys, w, h))
        # Straps and buckles on the leg can be black on purpose: only the big pieces are tights
        biggest = max((f[0] for f in found), default=0.0)
        for area, path, polys, w, h in found:
            if area >= 0.2 * biggest:
                m = _raster_uv(me, polys, w, h)
                masks[path] = masks[path] | m if path in masks else m
    return masks


# ---------------------------------------------------------------------------
# MHW Texture Conversion Primitives
# ---------------------------------------------------------------------------

def convert_albedo_to_bml(
    src_path: str,
    out_path: str,
    alpha_mode: str = "opaque",
    alpha_cutoff: float = 0.5,
    tights_mask: Optional[np.ndarray] = None,
    lift_target_luma: float = 30.0,
    lift_knee_luma: float = 90.0,
    mmd_atlas_override_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert a game colour picture to MHW-ready ``*_BML.png`` (sRGB BC7 target).

    - ``mmd_atlas_override_path``: optional official MMD atlas used instead of ``src_path``.
    - ``alpha_mode``: ``opaque`` (alpha 255, no dither), ``cut`` (alpha-clipped lace / cards, hard cut
      at the material's own cutoff), ``keep`` / ``soft`` (alpha untouched: eyes / see-through cloth).
    - ``tights_mask``: texels of matcap tights (``find_tights_masks``). Only these are brightened, with
      one straight curve (black -> ``lift_target_luma``, unchanged from ``lift_knee_luma`` up), so darker
      paint always stays darker than lighter paint.
    """
    used_override = bool(mmd_atlas_override_path and os.path.isfile(mmd_atlas_override_path))
    active_src = mmd_atlas_override_path if used_override else src_path

    arr, w, h = _load_image_rgba_u8(active_src)
    alpha = arr[:, :, 3]
    soft_alpha_px = int(np.sum((alpha > 0) & (alpha < 250)))
    zero_alpha_px = int(np.sum(alpha == 0))
    out = arr.copy()

    lifted_px = 0
    luma_before = luma_after = None
    if tights_mask is not None and not used_override and tights_mask.shape == (h, w):
        weights = np.array([0.2126, 0.7152, 0.0722], np.float32)
        rgb = arr[tights_mask][:, :3].astype(np.float32)
        luma = rgb @ weights
        boost = np.maximum(0.0, lift_target_luma * (1.0 - luma / lift_knee_luma))
        lifted = np.clip(rgb + boost[:, None], 0, 255)
        out[tights_mask, :3] = np.rint(lifted).astype(np.uint8)
        lifted_px = int((boost > 0).sum())
        luma_before, luma_after = round(float(luma.mean()), 2), round(float((lifted @ weights).mean()), 2)

    if alpha_mode == "opaque":
        out[:, :, 3] = 255
    elif alpha_mode == "cut":
        out[:, :, 3] = np.where(alpha >= alpha_cutoff * 255.0, 255, 0).astype(np.uint8)

    _save_image_rgba_u8(out, out_path)

    return {
        "source": os.path.abspath(active_src),
        "output": os.path.abspath(out_path),
        "width": w,
        "height": h,
        "used_mmd_override": used_override,
        "alpha_mode": alpha_mode,
        "soft_alpha_px_before": soft_alpha_px,
        "zero_alpha_px_before": zero_alpha_px,
        "alpha_min_after": int(out[:, :, 3].min()),
        "tights_lifted_px": lifted_px,
        "tights_luma_before": luma_before,
        "tights_luma_after": luma_after,
    }


def convert_normal_to_mhw_nm(src_path: str, out_path: str, flip_green: bool = False) -> Dict[str, Any]:
    """Convert a game normal map to MHW ``*_NM.png`` (R = X, G = Y green-up, B = 0).

    Vanilla MHW normal maps are green-up (curl test on 42 vanilla ``_NM``: 41 green-up), and vanilla
    ``.mod3`` files store the same tangent/bitangent handedness MHW Model Editor exports. The Unity
    games are green-up too and stay as they are; the Unreal games (Wuthering Waves, Neverness to
    Everness, Silver Palace) are green-down and need ``flip_green``.

    Some packs (Punishing: Gray Raven) store X in the alpha channel and leave red white; that is
    recognised from the picture itself.

    In MHWI ``PL_Mt``, ``NormalMap.B`` drives the EFX rim/emissive mask (NOT normal Z),
    and ``_NM`` encodes as 2-channel linear ``BC5_UNORM`` (format 26, ``u32@17 = 0``,
    NEVER ``-srgb``). Zeroing ``B`` protects both intermediate inspection and BC7 fallback.
    """
    arr, w, h = _load_image_rgba_u8(src_path)
    sample = arr[::max(1, h // 512), ::max(1, w // 512)]
    red = sample[:, :, 0]
    x_in_alpha = bool(red.mean() > 240 and red.std() < 3 and sample[:, :, 3].std() > 0.5)
    out = np.empty_like(arr)
    out[:, :, 0] = arr[:, :, 3] if x_in_alpha else arr[:, :, 0]
    out[:, :, 1] = (255 - arr[:, :, 1]) if flip_green else arr[:, :, 1]
    out[:, :, 2] = 0                            # Games pack Z, shadow or roughness here (MHW PL_Mt EFX mask = 0)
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
        "x_was_in_alpha": x_in_alpha,
        "b_zeroed": True,
    }


def convert_masks_to_mhw_rmt(
    mask_m_path: Optional[str],
    mask_a_path: Optional[str],
    out_path: str,
    is_hair: bool = False,
    hair_roughness: float = 0.90,
    default_resolution: int = 16,
    derive_from_mask: bool = False,
) -> Dict[str, Any]:
    """Write MHW linear ``*_RMT.png`` (R=roughness, G=metallic, B=translucency, A=255).

    B is **translucency** in MHW, not occlusion, so it stays 0 (vanilla body RMT median B = 0).
    The games' mask pictures (ZZZ ``_M`` / ``_A``) are cel-shader masks, not PBR maps, so by default every material gets the
    flat matte RMT used by the toon recipe (hair ``0.90``, everything else ``1.0``).
    ``derive_from_mask=True`` guesses metal/roughness from ``_M`` and is an experiment only.
    """
    use_mask = bool(derive_from_mask and not is_hair and mask_m_path and os.path.isfile(mask_m_path))
    if use_mask:
        m_arr, w, h = _load_image_rgba_u8(mask_m_path)
        rough = np.clip(235.0 - 0.55 * m_arr[:, :, 0].astype(np.float32), 64.0, 235.0)
        m_g = m_arr[:, :, 1].astype(np.float32)
        metal = np.where(m_g > 20.0, np.clip(m_g * 1.15, 0.0, 255.0), 0.0)
        mode = "guessed_from_zzz_M"
    else:
        w = h = default_resolution
        rough = np.full((h, w), round((hair_roughness if is_hair else 1.0) * 255.0), np.float32)
        metal = np.zeros((h, w), np.float32)
        mode = "hair_matte" if is_hair else "matte"

    out = np.zeros((h, w, 4), dtype=np.uint8)
    out[:, :, 0] = np.rint(np.clip(rough, 0, 255)).astype(np.uint8)
    out[:, :, 1] = np.rint(metal).astype(np.uint8)
    out[:, :, 3] = 255
    _save_image_rgba_u8(out, out_path)

    return {
        "source_m": os.path.abspath(mask_m_path) if use_mask else None,
        "output": os.path.abspath(out_path),
        "width": w,
        "height": h,
        "mode": mode,
        "mean_r_roughness": round(float(out[:, :, 0].mean()), 2),
        "mean_g_metallic": round(float(out[:, :, 1].mean()), 2),
        "mean_b_translucency": 0.0,
    }


# ---------------------------------------------------------------------------
# Silver Palace static bakes (embers/emissive + toon highlights)
# ---------------------------------------------------------------------------

def _norm_key(name) -> str:
    return re.sub(r"[\s_]+", "", str(name)).lower()


def _find_param(mapping, *names, default=None):
    """Case/space/underscore-insensitive lookup in a material parameter dict."""
    if not mapping:
        return default
    index = {_norm_key(k): k for k in mapping}
    for n in names:
        k = index.get(_norm_key(n))
        if k is not None:
            return mapping[k]
    return default


def _color_floats(colors, *names, default=(0.0, 0.0, 0.0, 1.0)):
    v = _find_param(colors, *names)
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        return np.array([float(x) for x in v[:3]], dtype=np.float32)
    if isinstance(v, dict) and all(c in v for c in "RGB"):
        return np.array([float(v["R"]), float(v["G"]), float(v["B"])], dtype=np.float32)
    return np.array(default[:3], dtype=np.float32)


def _slot_path(raw_slots, *names) -> Optional[str]:
    """Resolve a texture path by its material slot name (case/space insensitive)."""
    low = {_norm_key(k): v for k, v in (raw_slots or {}).items()}
    for n in names:
        item = low.get(_norm_key(n))
        if isinstance(item, dict):
            p = item.get("path")
            if p and os.path.isfile(p):
                return p
    return None


def _srgb_to_linear(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)


def _smoothstep(x, edge0, edge1):
    span = float(edge1) - float(edge0)
    if abs(span) < 1e-8:
        return (np.asarray(x) >= edge1).astype(np.float32)
    t = np.clip((np.asarray(x, dtype=np.float32) - edge0) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _resize_nearest(arr: np.ndarray, h: int, w: int) -> np.ndarray:
    if arr.shape[0] == h and arr.shape[1] == w:
        return arr
    ys = np.clip((np.arange(h) * arr.shape[0] // max(h, 1)), 0, arr.shape[0] - 1)
    xs = np.clip((np.arange(w) * arr.shape[1] // max(w, 1)), 0, arr.shape[1] - 1)
    return arr[np.ix_(ys, xs)]


def _sample_luma(noise_u8: np.ndarray, h: int, w: int, scale_u: float, scale_v: float,
                 off_u: float = 0.0, off_v: float = 0.0) -> np.ndarray:
    """UV-tile a texture at the output resolution and return a 0..1 luminance field."""
    nh, nw = noise_u8.shape[:2]
    u = ((np.arange(w, dtype=np.float32) + 0.5) / max(w, 1) * float(scale_u) + off_u) % 1.0
    v = ((np.arange(h, dtype=np.float32) + 0.5) / max(h, 1) * float(scale_v) + off_v) % 1.0
    xi = np.clip((u * nw).astype(np.int32), 0, nw - 1)
    yi = np.clip((v * nh).astype(np.int32), 0, nh - 1)
    samp = noise_u8[np.ix_(yi, xi)].astype(np.float32) / 255.0
    if samp.ndim == 3:
        return samp[..., :3] @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    return samp


def bake_emissive_texture(info: Dict[str, Any], out_path: str, frame: float = 0.0) -> Optional[Dict[str, Any]]:
    """Bake an MHW sRGB ``*_EMI.png`` from a source emissive/fire mask.

    Silver Palace materials with ``Emissive Fire Mask``/``PM_Emissive`` and the source ``Embers``
    parameters (Fire Color 1/2/3, Fire Strength in Light/Shade, Fire_TillingRG_SpeedBA, Distortion Map)
    use the same formula as Gacha Setup's ``SP Embers`` node group, rendered at one static frame.
    Materials with a plain emissive map (eyes) are copied as-is.
    """
    tex = info.get("textures") or {}
    colors = info.get("colors") or {}
    scalars = info.get("scalars") or {}
    raw = tex.get("raw_slots") or {}
    em_path = tex.get("emission") or _slot_path(raw, "Emissive Fire Mask", "PM_Emissive", "EmissiveMap")
    if not em_path or not os.path.isfile(em_path):
        return None

    arr, w, h = _load_image_rgba_u8(em_path)
    has_fire = bool(_find_param(colors, "Fire Color 2", "Fire Color 1", "Fire Color 3") is not None
                    or _find_param(scalars, "Fire Strength in Light", "Fire Strength in Shade") is not None)

    if not has_fire:
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[..., :3] = arr[..., :3]
        out[..., 3] = 255
        _save_image_rgba_u8(out, out_path)
        return {
            "source": os.path.abspath(em_path), "output": os.path.abspath(out_path),
            "mode": "emissive_copy", "width": w, "height": h,
            "mean_rgb": [round(float(out[..., c].mean()), 2) for c in range(3)],
            "max_rgb": [int(out[..., c].max()) for c in range(3)],
            "coverage_pct": round(float((out[..., :3].max(axis=2) > 8).mean() * 100.0), 2),
        }

    mask = arr[..., 0].astype(np.float32) / 255.0
    coal = _color_floats(colors, "Fire Color 1", "FireColor1", default=(0.19, 0.038, 0.004))
    flame = _color_floats(colors, "Fire Color 2", "FireColor2", default=(0.82, 0.13, 0.014))
    core = _color_floats(colors, "Fire Color 3", "FireColor3", default=(1.0, 1.0, 0.0))

    noise_path = _slot_path(raw, "Distortion Map", "T_Lava_Noise")
    if noise_path and os.path.isfile(noise_path):
        noise_arr, _, _ = _load_image_rgba_u8(noise_path)
    else:
        noise_arr = np.full((16, 16, 4), 128, dtype=np.uint8)
        noise_arr[..., 3] = 255

    tiling = _find_param(colors, "Fire_TillingRG_SpeedBA")
    if isinstance(tiling, (list, tuple)) and len(tiling) >= 4:
        scale_u = float(tiling[0]) if float(tiling[0]) > 0 else 6.0
        scale_v = float(tiling[1]) if float(tiling[1]) > 0 else 4.0
        speed_u, speed_v = float(tiling[2]), float(tiling[3])
        off_u, off_v = speed_u * float(frame) / 24.0, speed_v * float(frame) / 24.0
    else:
        scale_u, scale_v, off_u, off_v = 6.0, 4.0, 0.0, 0.0

    noise = _sample_luma(noise_arr, h, w, scale_u, scale_v, off_u, off_v)
    heat = mask * (noise * 1.55 + 0.84)
    t1 = _smoothstep(heat, 0.01, 0.32)[..., None]
    colour = coal[None, None, :] * (1.0 - t1) + flame[None, None, :] * t1
    t2 = _smoothstep(heat, 0.33, 1.22)[..., None]
    colour = colour * (1.0 - t2) + core[None, None, :] * t2

    strength = float(_find_param(scalars, "Fire Strength in Light", default=3.0))
    strength = max(0.5, min(8.0, strength))
    glow = _smoothstep(heat, 0.009, 0.43)
    radiance = colour * (glow * strength)[..., None] / max(1.0, strength)

    out = np.empty((h, w, 4), dtype=np.uint8)
    srgb = _linear_to_srgb(np.clip(radiance, 0.0, 1.0))
    out[..., :3] = np.rint(srgb * 255.0).astype(np.uint8)
    out[..., 3] = 255
    _save_image_rgba_u8(out, out_path)
    return {
        "source": os.path.abspath(em_path),
        "noise_source": os.path.abspath(noise_path) if noise_path else None,
        "output": os.path.abspath(out_path),
        "mode": "sp_embers_static",
        "width": w, "height": h,
        "tiling": [scale_u, scale_v],
        "frame": float(frame),
        "fire_colors_rgb": [coal.tolist(), flame.tolist(), core.tolist()],
        "fire_strength_light": strength,
        "mean_rgb": [round(float(out[..., c].mean()), 2) for c in range(3)],
        "max_rgb": [int(out[..., c].max()) for c in range(3)],
        "coverage_pct": round(float((out[..., :3].max(axis=2) > 8).mean() * 100.0), 2),
    }


def bake_toon_hair_highlights(bml_path: str, info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Paint static Kajiya highlight bands into a hair ``*_BML.png`` from the source masks/colours."""
    if not info.get("is_hair_material"):
        return None
    raw = (info.get("textures") or {}).get("raw_slots") or {}
    colors = info.get("colors") or {}
    mask_path = _slot_path(raw, "SpecularMask", "Anisotropy Mask", "Aniso Mask")
    if not mask_path or not os.path.isfile(mask_path):
        return None
    arr, w, h = _load_image_rgba_u8(bml_path)
    m_arr, _, _ = _load_image_rgba_u8(mask_path)
    m_arr = _resize_nearest(m_arr, h, w).astype(np.float32) / 255.0
    primary = m_arr[..., 1]
    secondary = m_arr[..., 2]

    inner = _color_floats(colors, "Kajiya1_Inner Color", "Kajiya1_InnerColor", default=(0.80, 0.75, 0.72))
    edge = _color_floats(colors, "Kajiya1_Edge Color", "Kajiya1_EdgeColor", default=(0.60, 0.49, 0.44))
    k2 = _color_floats(colors, "Kajiya2_Color", "Kajiya2Color", default=(0.74, 0.50, 0.42))
    col1 = edge * 0.35 + inner * 0.65

    base_lin = _srgb_to_linear(arr[..., :3].astype(np.float32) / 255.0)
    out_lin = base_lin.copy()
    for mask, amount, col in ((primary, 0.40, col1), (secondary, 0.24, k2)):
        eff = np.clip(mask * amount, 0.0, 1.0)[..., None]
        out_lin = 1.0 - (1.0 - out_lin) * (1.0 - col[None, None, :] * eff)
    out = arr.copy()
    out[..., :3] = np.rint(_linear_to_srgb(np.clip(out_lin, 0.0, 1.0)) * 255.0).astype(np.uint8)
    out[..., 3] = 255
    _save_image_rgba_u8(out, bml_path)
    return {
        "output": os.path.abspath(bml_path),
        "mask_source": os.path.abspath(mask_path),
        "mode": "sp_toon_hair_highlights",
        "primary_px": int((primary > 0.1).sum()),
        "secondary_px": int((secondary > 0.1).sum()),
    }


def composite_emissive_into_bml(bml_path: str, emi_path: str, gain: float = 0.95) -> Dict[str, Any]:
    """Add a black-backed emissive map (static embers) into a BML albedo.

    MHW PL_Mt has one emissive slot and the anime single-texture recipe sets EmissiveMap = Albedo, so
    the baked glow has to live in the BML itself; otherwise the rest of the outfit loses its self-glow.
    """
    bml, w, h = _load_image_rgba_u8(bml_path)
    emi, ew, eh = _load_image_rgba_u8(emi_path)
    if (eh, ew) != (h, w):
        emi = _resize_nearest(emi, h, w)
    base_lin = _srgb_to_linear(bml[..., :3].astype(np.float32) / 255.0)
    emi_lin = _srgb_to_linear(emi[..., :3].astype(np.float32) / 255.0)
    out_lin = np.clip(base_lin + emi_lin * float(gain), 0.0, 1.0)
    out = bml.copy()
    out[..., :3] = np.rint(_linear_to_srgb(out_lin) * 255.0).astype(np.uint8)
    _save_image_rgba_u8(out, bml_path)
    changed = float((emi[..., :3].max(axis=2) > 8).mean() * 100.0)
    return {
        "bml_output": os.path.abspath(bml_path),
        "emissive_source": os.path.abspath(emi_path),
        "mode": "add_embers_into_bml",
        "gain": float(gain),
        "glow_coverage_pct": round(changed, 2),
        "mean_rgb_after": [round(float(out[..., c].mean()), 2) for c in range(3)],
    }


def _toon_outline_tint(materials: Dict[str, Dict[str, Any]]) -> Optional[tuple]:
    """Warm dark ink from Silver Palace PowerOutlineColor; None keeps the default ink."""
    for info in materials.values():
        if info.get("game") != "SILVER_PALACE":
            continue
        col = _find_param(info.get("colors") or {}, "PowerOutlineColor")
        if isinstance(col, (list, tuple)) and len(col) >= 3:
            power = np.rint(_linear_to_srgb(np.clip(np.array(col[:3], dtype=np.float32), 0.0, 1.0)) * 255.0)
            ink = np.array([48.0, 48.0, 56.0], dtype=np.float32)
            tint = ink * 0.76 + power * 0.24
            return tuple(int(v) for v in np.rint(np.clip(tint, 0, 255)))
    return None


# ---------------------------------------------------------------------------
# High-Level Batch Converter + TexConv Manifest Builder
# ---------------------------------------------------------------------------

def _write_shell_textures(meshes, out_dir: str, outline_ink: Optional[tuple] = None) -> List[Dict[str, Any]]:
    """Small textures for the parts this add-on builds itself: outline ink and cloth lining."""
    names = {m.name.split(".")[0] for o in meshes if o.type == "MESH" for m in o.data.materials if m}
    entries: List[Dict[str, Any]] = []

    def add(fname, px, role, dxgi, fmt, srgb, notes):
        _save_image_rgba_u8(px, os.path.join(out_dir, fname))
        entries.append({
            "file": fname,
            "role": role,
            "tex_format_id": fmt,
            "dxgi_format": dxgi,
            "u32_17_srgb": 1,
            "texconv_args": ["-f", dxgi] + (["-srgb"] if srgb else []) + ["-y"],
            "notes": notes,
            "stats": {"width": px.shape[1], "height": px.shape[0]},
        })

    def flat(rgb, size=16):
        px = np.empty((size, size, 4), np.uint8)
        px[...] = (*rgb, 255)
        return px

    if any(n.startswith("MHW_Out") for n in names):
        # (48, 48, 56) is the preview ink (0.03, 0.03, 0.04 linear)
        add("MHW_Outline_BML.png", flat(outline_ink or (48, 48, 56)), "albedo_bml", "BC7_UNORM_SRGB", 31, True,
            "Outline ink" + (" tinted from PowerOutlineColor." if outline_ink else "."))
        add("MHW_Outline_RMT.png", flat((250, 0, 0)), "rmt", "BC7_UNORM", 30, False, "Outline: fully matte.")
    img = bpy.data.images.get(LINING_PALETTE_IMAGE)
    if img is not None and any(n == "MHW_Cloth_InnerLining" for n in names):
        w, h = img.size
        buf = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(buf)
        px = np.rint(np.clip(buf, 0, 1) * 255).astype(np.uint8).reshape(h, w, 4)
        add(LINING_PALETTE_IMAGE + ".png", px, "albedo_bml", "BC7_UNORM_SRGB", 31, True,
            "Cloth lining colours, one flat cell per cloth piece: no mipmaps needed.")
        add("MHW_Cloth_InnerLining_RMT.png", flat((255, 0, 0)), "rmt", "BC7_UNORM", 30, False, "Lining: fully matte.")
    return entries


def convert_character_textures(
    source_dir: str,
    out_dir: str,
    lift_matcap_tights: bool = True,
    mmd_atlas_override_path: Optional[str] = None,
    skip_weapon_materials: bool = True,
    hair_roughness: float = 0.90,
    derive_rmt_from_mask: bool = False,
    meshes=None,
    bake_sp_embers: bool = False,
    bake_toon_look: bool = False,
) -> Dict[str, Any]:
    """Convert all character textures in ``source_dir`` to MHW PNGs + ``texconv_manifest.json``.

    ``meshes`` (the prepared scene) limits the work to materials that are still used and tells the
    tights fix where the legs are. Without it every material converts and tights stay as they are.
    ``bake_sp_embers`` bakes a static Silver Palace embers/fire emissive ``*_EMI.png`` per fire material;
    ``bake_toon_look`` paints static Kajiya hair highlights and tints outlines with PowerOutlineColor.
    """
    os.makedirs(out_dir, exist_ok=True)
    materials = load_material_metadata(source_dir)
    skipped: List[str] = []
    if meshes:
        used = {canonical_material_name(m.name) for o in meshes if o.type == "MESH" for m in o.data.materials if m}
        if used & set(materials):
            skipped = sorted(v["material_name"] for k, v in materials.items() if k not in used)
            materials = {k: v for k, v in materials.items() if k in used}
    tights = find_tights_masks(meshes, materials) if (lift_matcap_tights and meshes) else {}

    manifest_entries: List[Dict[str, Any]] = []
    material_reports: Dict[str, Any] = {}
    converted_bml: Dict[str, str] = {}
    converted_nm: Dict[str, str] = {}
    converted_rmt: Dict[str, str] = {}
    converted_emi: Dict[str, str] = {}
    baked_toon_bml = set()
    composited_embers_bml = set()

    for canon, info in sorted(materials.items()):
        mname = info["material_name"]
        if skip_weapon_materials and info["is_weapon_material"]:
            continue

        tex = info["textures"]
        mrep: Dict[str, Any] = {
            "material_name": mname,
            "surface": info["surface"],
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
            # Only Zenless paints soft iris highlights into the alpha of a solid eye
            is_eye_soft = info["is_eye_material"] and info["game"] in ("ZENLESS_ZONE_ZERO", "UNKNOWN")
            alpha_mode = "keep" if is_eye_soft else {CUT: "cut", BLEND: "soft"}.get(info["surface"], "opaque")
            bml_key = f"{base_stem.lower()}_{alpha_mode}"
            if bml_key not in converted_bml:
                suffix = {"keep": "_Eye_BML.png", "soft": "_Soft_BML.png", "cut": "_Cut_BML.png", "opaque": "_BML.png"}[alpha_mode]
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
                    alpha_mode=alpha_mode,
                    alpha_cutoff=info["floats"]["_Cutoff"],
                    tights_mask=tights.get(d_path),
                    mmd_atlas_override_path=override,
                )
                converted_bml[bml_key] = bml_out
                if (bake_toon_look and info["game"] == "SILVER_PALACE"
                        and info["is_hair_material"] and bml_key not in baked_toon_bml):
                    toon_bake = bake_toon_hair_highlights(bml_out, info)
                    if toon_bake:
                        mrep["toon_hair_bake"] = toon_bake
                    baked_toon_bml.add(bml_key)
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
                        "notes": (
                            "sRGB albedo, alpha hard-cut at the game's own cutoff; needs a cutout material."
                            if alpha_mode == "cut" else
                            "sRGB albedo with its see-through parts kept; needs a blended material."
                            if alpha_mode == "soft" else "sRGB albedo with opaque alpha (no dither speckles)."
                        ),
                        "stats": bml_res,
                    })
            mrep["outputs"]["bml"] = converted_bml[bml_key]
            if bake_sp_embers and info["game"] == "SILVER_PALACE":
                emi_key = f"{base_stem.lower()}_emi"
                if emi_key not in converted_emi:
                    emi_out = os.path.join(out_dir, f"{base_stem}_EMI.png")
                    ember = bake_emissive_texture(info, emi_out)
                    if ember:
                        converted_emi[emi_key] = emi_out
                        manifest_entries.append({
                            "file": os.path.basename(emi_out),
                            "role": "emissive_emi",
                            "tex_format_id": 31,
                            "dxgi_format": "BC7_UNORM_SRGB",
                            "u32_17_srgb": 1,
                            "texconv_args": ["-f", "BC7_UNORM_SRGB", "-srgb", "-y"],
                            "notes": (
                                "Static Silver Palace Embers/fire glow baked into a separate emissive map; "
                                "bind to tEmissiveMap with bBaseColorEmissive=0 and keep tAlbedoMap on the BML."
                                if ember["mode"] == "sp_embers_static" else
                                "Source emissive map copied as a separate emissive texture (eyes)."
                            ),
                            "stats": ember,
                        })
                if emi_key in converted_emi:
                    mrep["outputs"]["emi"] = converted_emi[emi_key]
                    bml_path = converted_bml[bml_key]
                    if bml_path not in composited_embers_bml and any(
                            "sp_embers_static" in str(e.get("stats", {}).get("mode", ""))
                            for e in manifest_entries if e.get("file") == os.path.basename(converted_emi[emi_key])):
                        mrep["embers_bml_composite"] = composite_emissive_into_bml(
                            bml_path, converted_emi[emi_key])
                        composited_embers_bml.add(bml_path)
        elif info["base_color"]:
            # No picture at all: the game paints the part in one plain colour
            out_path = os.path.join(out_dir, f"{mname}_Flat_BML.png")
            px = np.full((16, 16, 4), 255, np.uint8)
            linear = np.clip(info["base_color"][:3], 0.0, 1.0)
            srgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
            px[..., :3] = np.rint(srgb * 255.0)
            _save_image_rgba_u8(px, out_path)
            manifest_entries.append({
                "file": os.path.basename(out_path),
                "role": "albedo_bml",
                "tex_format_id": 31,
                "dxgi_format": "BC7_UNORM_SRGB",
                "u32_17_srgb": 1,
                "texconv_args": ["-f", "BC7_UNORM_SRGB", "-srgb", "-y"],
                "notes": "The game has no picture for this part, only this colour.",
                "stats": {"width": 16, "height": 16, "alpha_mode": "opaque"},
            })
            mrep["outputs"]["bml"] = out_path

        # 2. Normal (_N) -> *_NM.png (BC5 linear, RG kept, B zeroed)
        n_path = tex.get("light_n")
        if n_path and os.path.isfile(n_path):
            n_stem = os.path.splitext(os.path.basename(n_path))[0]
            base_stem = n_stem[:-2] if n_stem.lower().endswith("_n") else n_stem
            nm_key = base_stem.lower()
            if nm_key not in converted_nm:
                nm_out = os.path.join(out_dir, f"{base_stem}_NM.png")
                nm_res = convert_normal_to_mhw_nm(n_path, nm_out, flip_green=info["normal_green_down"])
                converted_nm[nm_key] = nm_out
                manifest_entries.append({
                    "file": os.path.basename(nm_out),
                    "role": "normal_nm",
                    "tex_format_id": 26,
                    "dxgi_format": "BC5_UNORM",
                    "u32_17_srgb": 0,
                    "texconv_args": ["-f", "BC5_UNORM", "-y"],
                    "notes": "Linear tangent-space normal, green-up like vanilla MHW, B zeroed (MHW PL_Mt EFX safety). NEVER pass -srgb.",
                    "stats": nm_res,
                })
            mrep["outputs"]["nm"] = converted_nm[nm_key]

        # 3. RMT (flat matte; hair gets its own 0.90 one)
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
                derive_from_mask=derive_rmt_from_mask,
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
                    else "Linear RMT (R=roughness, G=metallic, B=translucency=0). NEVER pass -srgb."
                ),
                "stats": rmt_res,
            })
        mrep["outputs"]["rmt"] = converted_rmt[rmt_key]
        material_reports[mname] = mrep

    if meshes:
        manifest_entries.extend(_write_shell_textures(
            meshes, out_dir,
            outline_ink=_toon_outline_tint(materials) if bake_toon_look else None,
        ))

    manifest = {
        "schema_version": 1,
        "game": next((m["game"] for m in materials.values()), "UNKNOWN"),
        "source_dir": os.path.abspath(source_dir),
        "output_dir": os.path.abspath(out_dir),
        "material_count": len(material_reports),
        "skipped_unused_materials": skipped,
        "texture_count": len(manifest_entries),
        "texconv_rules": {
            "albedo_bml": "texconv.exe -f BC7_UNORM_SRGB -srgb -y <file>  (MHW .tex fmt=31, u32@17=1)",
            "normal_nm": "texconv.exe -f BC5_UNORM -y <file>  (MHW .tex fmt=26, u32@17=0; NO -srgb)",
            "rmt": "texconv.exe -f BC7_UNORM -y <file>  (MHW .tex fmt=30, u32@17=1; NO -srgb)",
            "albedo_eye_alpha": "texconv.exe -f R8G8B8A8_UNORM_SRGB -srgb -y <file>  (MHW .tex fmt=9, u32@17=1)",
            "emissive_emi": "texconv.exe -f BC7_UNORM_SRGB -srgb -y <file>  (MHW .tex fmt=31, u32@17=1)",
        },
        "bake_options": {
            "bake_sp_embers": bool(bake_sp_embers),
            "bake_toon_look": bool(bake_toon_look),
            "emissive_baked": sorted(os.path.basename(p) for p in converted_emi.values()),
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
