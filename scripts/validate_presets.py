#!/usr/bin/env python3
"""Validates index.json and referenced preset files in shonenx-presets."""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VALID_FORM_FACTORS = {"mobile", "desktop", "both"}
SXTH_MAGIC = b"SXTH"


def main() -> int:
    index_path = ROOT / "index.json"
    if not index_path.exists():
        print("ERROR: index.json not found")
        return 1

    data = json.loads(index_path.read_text(encoding="utf-8"))
    presets = data.get("presets")
    if not isinstance(presets, list) or not presets:
        print("ERROR: index.json must contain a non-empty 'presets' list")
        return 1

    seen_ids = set()
    for i, entry in enumerate(presets):
        pid = entry.get("id")
        if not pid or pid in seen_ids:
            print(f"ERROR: duplicate or missing id at index {i}: {pid!r}")
            return 1
        seen_ids.add(pid)

        ff = entry.get("formFactor")
        if ff not in VALID_FORM_FACTORS:
            print(f"ERROR: {pid} has invalid formFactor {ff!r} (expected {VALID_FORM_FACTORS})")
            return 1

        preset_url = entry.get("presetUrl", "")
        if not preset_url:
            print(f"ERROR: {pid} missing presetUrl")
            return 1

        if not preset_url.startswith(("http://", "https://")):
            target = ROOT / preset_url
            if not target.exists():
                print(f"ERROR: {pid} references missing file {preset_url}")
                return 1
            raw = target.read_bytes()
            if target.suffix == ".sxtheme":
                if not raw.startswith(SXTH_MAGIC):
                    print(f"ERROR: {preset_url} does not have valid SXTH magic header")
                    return 1
            else:
                json.loads(raw.decode("utf-8"))

        preview_url = entry.get("previewImageUrl")
        if preview_url and not preview_url.startswith(("http://", "https://")):
            if not (ROOT / preview_url).exists():
                print(f"ERROR: {pid} references missing preview {preview_url}")
                return 1

    print(f"OK: Validated {len(presets)} preset(s) in index.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
