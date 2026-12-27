---
title: "MHW: Iceborne Mode"
description: "Prepare Genshin, Star Rail, Zenless Zone Zero, Wuthering Waves and other game characters in Blender for Monster Hunter World: Iceborne armor mods."
---

# MHW: Iceborne Mode

**MHW: Iceborne Mode** is an extra in the fork [kong1912/gacha-setup-mhw](https://github.com/kong1912/gacha-setup-mhw). It is not part of the original Gacha Setup. It gets a game character ready to be turned into a Monster Hunter World: Iceborne armor mod.

:::caution[Tested in game]
Sparxie (Honkai: Star Rail), Chisa (Wuthering Waves) and Anna (Wuthering Waves) have been checked in game. Anna's look and the rest of her movement passed; her long back-hair physics still needs tuning. The other games have only been checked in Blender 5.3.1, with 12 characters from 10 games.
:::

## What it does

- Works out which game the character is from and imports it.
- Deletes weapons and the shadow and effect layers that MHW would draw as solid shapes.
- Adds an inside to open coats and skirts.
- Builds dark anime outlines.
- Converts color, normal and roughness textures to PNG files for MHW.
- Writes a check report.

## Games tried

Genshin Impact, Honkai: Star Rail, Honkai Impact 3rd, Zenless Zone Zero, Punishing: Gray Raven, Wuthering Waves, Neverness to Everness, Arknights: Endfield, Honkai: Nexus Anima and Silver Palace.

## Use it

1. Install the fork as described in its [guide](https://github.com/kong1912/gacha-setup-mhw/blob/main/MHW_FORK_README.md#installation).
2. Open the **Scripting** tab in Blender and paste this in the Python console, with your own paths:

```python
import bpy
bpy.ops.mhw_gacha.run_zzz_mhw_prep(
    filepath=r"C:\path\to\Character.zip",
    output_textures_dir=r"C:\path\to\mhw_textures",
    clear_scene_first=True,  # empties the open scene first
)
```

3. Look at the model and at the report, and delete extra props you don't want.

## What it does not do

It does not make a finished mod. The hunter skeleton, armor pieces, face, cloth physics and export to `.mod3`, `.mrl3` and `.tex` are separate steps. The [full guide](https://github.com/kong1912/gacha-setup-mhw/blob/main/MHW_FORK_README.md#what-it-does-not-do-yet) lists them.
