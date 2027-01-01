# Built-in Studio Demo Attribution

All built-in Studio animation demos in `web/demos/` and showcase media (`docs/assets/`, `web/showcase/`) are derived from official **VRoid Studio Sample Models** dedicated to the public domain by **pixiv Inc.** under **Creative Commons Zero 1.0 Universal (CC0 1.0)**, animated and inked to 2D line art in **Blender 5.2 Grease Pencil v3**.

| Demo ID | Studio Title | Source Sample Model | Original Publisher | License | Modifications |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `shino` | **Shino** (12f) | *Sendagaya Shino* (`Sendagaya_Shino.vrm`) | pixiv Inc. (VRoid Studio) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | 12-frame windblown hair & head-turn animation rendered to clean 2D ink line art (`kage-sen` absorbed for Browser Studio grayscale), packed as `768×480` lossless grayscale sprite sheet (`shino_sheet.png`). |
| `fumiriya` | **Fumiriya** (12f) | *Sakurada Fumiriya* (`Sakurada_Fumiriya.vrm`) | pixiv Inc. (VRoid Studio) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | 12-frame head glance & hair sway animation rendered to 2D ink line art, packed as `768×480` grayscale sprite sheet (`fumiriya_sheet.png`). |
| `vivi` | **Vivi** (12f) | *Vivi* (`Vivi.vrm`) | pixiv Inc. (VRoid Studio) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | 12-frame arm wave & blink animation rendered to 2D ink line art, packed as `768×480` grayscale sprite sheet (`vivi_sheet.png`). |
| `vita` | **Vita** (12f) | *Vita* (`Vita.vrm`) | pixiv Inc. (VRoid Studio) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | 12-frame 3/4 turn & hair sweep animation rendered to 2D ink line art, packed as `768×480` grayscale sprite sheet (`vita_sheet.png`). |

- **Official VRoid CC0 Sample Model Terms:** https://vroid.pixiv.help/hc/en-us/articles/4402614652569-Do-VRoid-Studio-s-sample-models-come-with-conditions-of-use-
- **CC0 1.0 Deed:** https://creativecommons.org/publicdomain/zero/1.0/
- **Embedded VRM License Verification:** All four source `.vrm` binaries embed `extensions.VRM.meta.licenseName = "CC0"` and `commercialUssageName = "Allow"`.
- **Code License:** Core `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/krita-cel-fill/`) is MIT-licensed ([`LICENSE`](../../LICENSE)). The Blender Extension (`plugins/blender-cel-fill/`) is GPL-3.0-or-later.
