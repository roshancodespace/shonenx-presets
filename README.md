# ShonenX Presets

Official community & curated theme, wallpaper, card style, and app shell presets for **ShonenX**.

This repository is built directly into ShonenX under **Settings → Theme → Presets → Repos** as the default official repository.

## Using Custom Repositories in ShonenX

1. Open **Settings → Theme → Theme Presets → Repos**.
2. Tap **+** and enter `owner/repo` (e.g. `roshancodespace/shonenx-presets`), a GitHub repo URL, or a direct `index.json` raw URL.
3. Tap any preset and choose which sections to apply (**Theme & Colors**, **Background / Wallpaper**, **Card & List Styles**, **App Shell**).

## Submitting a Preset from Your Phone (No PR Needed)

1. Export your preset from ShonenX (**Export .sxtheme** or **Copy JSON**).
2. Open a new [**Submit Preset** issue](https://github.com/roshancodespace/shonenx-presets/issues/new?template=submit_preset.yml).
3. Fill in the name, description, and form factor, then attach your `.sxtheme` (or paste JSON) and an optional screenshot.
4. Once a maintainer adds the `approved` label, a GitHub Action automatically compresses the preview, validates the preset, and opens a Pull Request crediting you.

## Contributing a Preset (PR Guide)

1. Export your preset from ShonenX:
   - Use **Export .sxtheme** (lossless binary bundle, includes embedded wallpaper with zero quality loss) **or** **Copy JSON** (for lightweight presets or presets using a `wallpaperUrl`).
2. Fork this repository and add your preset file to `presets/<your_preset_id>.sxtheme` or `presets/<your_preset_id>.json`.
3. *(Recommended)* Add a preview screenshot to `previews/<your_preset_id>.png`.
4. Add an entry to `index.json`:

```json
{
  "id": "your_unique_id",
  "name": "Your Preset Name",
  "description": "Short description of the look and feel.",
  "author": "@your_github",
  "version": 2,
  "formFactor": "both",
  "hasWallpaper": true,
  "previewColors": ["0xFF3D5AFE", "0xFF00E676", "0xFF1E1E2E"],
  "previewImageUrl": "previews/your_preset_id.png",
  "presetUrl": "presets/your_preset_id.sxtheme"
}
```

### `formFactor` Values
- `"mobile"` — Designed for phone/portrait screens
- `"desktop"` — Designed for wide screens / desktop layouts
- `"both"` — Looks great on both mobile and desktop

5. Open a Pull Request! CI (`scripts/validate_presets.py`) automatically validates `index.json`, `.sxtheme` integrity & embedded wallpapers, metadata/ID consistency, enum values, shell schema (`containers`), file size limits, and orphaned files.
