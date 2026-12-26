# Built-in Studio Demo Attribution

All built-in Studio animation demos in `web/demos/` are derived from authentic hand-drawn 2D animation production frames released under **Creative Commons Attribution 4.0 International (CC-BY 4.0)**.

| Demo ID | Studio Title | Source Work & Scene | Director, Artist & Animator | License | Modifications |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ochy` | **Ochy-Bala** (12f) | *Ochy-Bala — Episode 1*, `project/scenes/014/extras/C.*.tif` | Anastasia Maizhegisheva · Morevna Project (with College of Culture & Arts named after G.I. Choros-Gurkin) | [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 12 acting frames cropped to 16:10 camera gate, composited onto white paper, resized to `768×480` lossless 8-bit grayscale line-art sprite sheet (`ochy_sheet.png`). |
| `morph` | **Armor Morph** (9f) | *Ochy-Bala — Episode 1*, `project/scenes/092/extras/A.*.tif` | Anastasia Maizhegisheva · Morevna Project | [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 9 transformation frames cropped to 16:10, composited onto white paper, resized to `768×480` lossless grayscale sheet (`morph_sheet.png`). |
| `warrior` | **Altai Warrior** (12f) | *Ochy-Bala — Episode 1*, `project/scenes/089/extras/A.*.tif` | Anastasia Maizhegisheva · Morevna Project | [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 12 gesture frames cropped to 16:10, composited onto white paper, resized to `768×480` lossless grayscale sheet (`warrior_sheet.png`). |
| `bull` | **Steppe Bull** (12f) | *Ochy-Bala — Episode 1*, `project/scenes/016-2/extras/E.*.tif` | Anastasia Maizhegisheva · Morevna Project | [CC-BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 12 frames aspect-padded to `768×480`, composited onto white paper as lossless grayscale sheet (`bull_sheet.png`). |

- **Canonical Source Repository:** https://gitlab.com/OpenSourceAnimation/ochy-bala-ep01
- **License Deed:** https://creativecommons.org/licenses/by/4.0/
- **Excluded trademarks:** No logos or trademarks excluded by the upstream `LICENSE` file are included in `cel-fill`.
- **Code License:** All `cel-fill` source code (`python/`, `packages/`, `web/*.{html,css,js}`, `plugins/`) remains MIT-licensed (`LICENSE`); the `CC-BY 4.0` license applies specifically to the sample line-art image sheets in `web/demos/*_sheet.png` and Studio showcase images and film in `docs/assets/`.
- **Film adaptation** The walkthrough recolors and shades the 12 drawings from scene 014. For the seal demonstration, the renderer removes 26 px of the tunic edge on the first drawing before loading the sequence into the Studio.
