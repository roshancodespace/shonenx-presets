#!/usr/bin/env python3
"""Validates index.json, preset files (.sxtheme/.json), and previews in shonenx-presets."""

from __future__ import annotations

import gzip
import json
import pathlib
import re
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SXTH_MAGIC = b"SXTH"
SXTH_VERSION = 1
SXTH_FLAG_HAS_WALLPAPER = 1 << 0

MAX_SXTHEME_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_JSON_BYTES = 512 * 1024            # 512 KB
MAX_PREVIEW_BYTES = 2 * 1024 * 1024    # 2 MB
WARN_PREVIEW_BYTES = 600 * 1024        # 600 KB

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
HEX_COLOR_PATTERN = re.compile(r"^(?:0[xX]|#)?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

VALID_FORM_FACTORS = {"mobile", "desktop", "both"}
VALID_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}

VALID_ENUMS = {
    "themeMode": {"system", "light", "dark"},
    "flexScheme": {
        "deepBlue", "redM3", "sakura", "greenM3", "deepPurple", "mandyRed",
        "shadRed", "teal", "indigo", "amber", "orange", "cyan", "espresso",
        "slate", "material", "custom",
    },
    "themeVariant": {"classic", "tonalSpot", "fidelity", "vibrant", "vivid"},
    "gradientStyle": {"linear", "radial", "topGlow", "sweep"},
    "gradientDirection": {"diagonalUp", "diagonalDown", "vertical", "horizontal"},
    "gradientColorPair": {
        "surfaceContainer", "primaryInfused", "secondaryInfused", "vibrantMix",
    },
    "cardStyle": {
        "classic", "minimal", "expressive", "material", "cinematic", "neon",
        "compact", "editorial", "wideBanner", "frosted", "liquidGlass", "plainCover",
    },
    "episodeViewMode": {"classic", "grid", "box", "compact", "cover"},
    "homeHeaderStyle": {"classic", "minimal", "material", "prominent", "docked"},
}
VALID_ENUMS["continueWatchingStyle"] = VALID_ENUMS["cardStyle"]
VALID_ENUMS["continueReadingStyle"] = VALID_ENUMS["cardStyle"]

VALID_SHELL_ENUMS = {
    "layoutMode": {"floating", "docked", "hug"},
    "style": {
        "material", "materialPill", "expressive", "tonal", "frosted",
        "liquidGlass", "outlined", "minimal", "classic",
    },
    "navLabelMode": {"selected", "always", "hidden"},
    "indicatorStyle": {"pill", "dot", "outline"},
    "edge": {"auto", "top", "bottom", "left", "right"},
    "alignment": {"start", "center", "end", "spaceBetween"},
    "item": {
        "logo", "profile", "greeting", "navGroup", "navHome", "navSearch",
        "navLibrary", "navDownloads", "selectables", "actions", "settings", "divider",
    },
}


def detect_image_kind(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def normalize_hex_color(value: object) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool):
        if 0 <= value <= 0xFFFFFFFF:
            return f"0x{value:08X}"
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not HEX_COLOR_PATTERN.match(raw):
            return None
        hex_part = raw.lstrip("#")
        if hex_part.lower().startswith("0x"):
            hex_part = hex_part[2:]
        if len(hex_part) == 6:
            hex_part = "FF" + hex_part
        return f"0x{hex_part.upper()}"
    return None


def resolve_local_path(rel_path: str, label: str, errors: list[str]) -> pathlib.Path | None:
    p = pathlib.PurePosixPath(rel_path)
    if p.is_absolute() or ".." in p.parts:
        errors.append(f"{label}: unsafe relative path {rel_path!r}")
        return None
    resolved = (ROOT / rel_path).resolve()
    try:
        resolved.relative_to(ROOT.resolve())
    except ValueError:
        errors.append(f"{label}: path escapes repository root: {rel_path!r}")
        return None
    if not resolved.is_file():
        errors.append(f"{label}: missing file {rel_path!r}")
        return None
    return resolved


def decode_sxtheme(raw: bytes, label: str, errors: list[str]) -> tuple[dict | None, bool]:
    if len(raw) < 12 or not raw.startswith(SXTH_MAGIC):
        errors.append(f"{label}: missing or truncated SXTH header")
        return None, False

    version, flags, json_len = struct.unpack(">HHI", raw[4:12])
    if version != SXTH_VERSION:
        errors.append(f"{label}: unsupported .sxtheme version {version} (expected {SXTH_VERSION})")
        return None, False
    if flags & ~SXTH_FLAG_HAS_WALLPAPER:
        errors.append(f"{label}: unknown flags bits set: 0x{flags:04X}")
        return None, False

    offset = 12
    if offset + json_len > len(raw):
        errors.append(f"{label}: corrupted metadata length ({json_len} bytes exceeds file)")
        return None, False

    gz_payload = raw[offset : offset + json_len]
    offset += json_len
    try:
        meta_text = gzip.decompress(gz_payload).decode("utf-8")
        meta = json.loads(meta_text)
    except Exception as exc:
        errors.append(f"{label}: failed to decompress/parse metadata JSON: {exc}")
        return None, False

    if not isinstance(meta, dict):
        errors.append(f"{label}: metadata payload must be a JSON object")
        return None, False

    has_wallpaper = False
    if flags & SXTH_FLAG_HAS_WALLPAPER:
        has_wallpaper = True
        if offset >= len(raw):
            errors.append(f"{label}: missing embedded wallpaper chunk despite flag")
            return meta, False
        ext_len = raw[offset]
        offset += 1
        if not (1 <= ext_len <= 16) or offset + ext_len + 4 > len(raw):
            errors.append(f"{label}: corrupted embedded wallpaper header")
            return meta, False
        try:
            ext = raw[offset : offset + ext_len].decode("utf-8").lower()
        except UnicodeDecodeError:
            errors.append(f"{label}: invalid UTF-8 in embedded wallpaper extension")
            return meta, False
        offset += ext_len
        if ext not in VALID_IMAGE_EXTS:
            errors.append(f"{label}: unsupported embedded wallpaper extension {ext!r}")
        img_len = struct.unpack(">I", raw[offset : offset + 4])[0]
        offset += 4
        if img_len == 0 or offset + img_len > len(raw):
            errors.append(f"{label}: corrupted embedded wallpaper payload length ({img_len})")
            return meta, False
        img_bytes = raw[offset : offset + img_len]
        offset += img_len
        detected = detect_image_kind(img_bytes)
        normalized_ext = "jpg" if ext == "jpeg" else ext
        if detected is None:
            errors.append(f"{label}: embedded wallpaper bytes are not a recognized image format")
        elif detected != normalized_ext:
            errors.append(
                f"{label}: embedded wallpaper extension {ext!r} does not match content ({detected})"
            )

    if offset != len(raw):
        errors.append(f"{label}: unexpected trailing data ({len(raw) - offset} bytes)")

    return meta, has_wallpaper


def validate_metadata(meta: dict, entry: dict, has_embedded_wp: bool, label: str, errors: list[str]) -> None:
    for field, allowed in VALID_ENUMS.items():
        if field in meta and meta[field] not in allowed:
            errors.append(f"{label}: invalid {field}={meta[field]!r}")

    # Check consistency with index.json
    for field in ("id", "name", "description", "author", "version", "formFactor"):
        if field in meta and meta[field] != entry.get(field):
            errors.append(
                f"{label}: metadata {field}={meta[field]!r} differs from index.json {field}={entry.get(field)!r}"
            )

    if "previewColors" in meta:
        meta_colors = [normalize_hex_color(c) for c in meta["previewColors"]]
        idx_colors = [normalize_hex_color(c) for c in entry.get("previewColors", [])]
        if meta_colors != idx_colors:
            errors.append(
                f"{label}: metadata previewColors={meta_colors} differs from index.json {idx_colors}"
            )

    # Check shell schema
    shell = meta.get("shell")
    if shell is not None:
        if not isinstance(shell, dict):
            errors.append(f"{label}: shell must be an object")
        else:
            for key in ("layoutMode", "style", "navLabelMode", "indicatorStyle"):
                if key in shell and shell[key] not in VALID_SHELL_ENUMS[key]:
                    errors.append(f"{label}: invalid shell.{key}={shell[key]!r}")
            for bar_key in ("primaryBar", "secondaryBar"):
                bar = shell.get(bar_key)
                if bar is None:
                    continue
                if not isinstance(bar, dict):
                    errors.append(f"{label}: shell.{bar_key} must be an object")
                    continue
                if "modules" in bar or "stackMode" in bar:
                    errors.append(
                        f"{label}: shell.{bar_key} uses legacy 'modules'/'stackMode'; migrate to 'containers'"
                    )
                if "edge" in bar and bar["edge"] not in VALID_SHELL_ENUMS["edge"]:
                    errors.append(f"{label}: invalid shell.{bar_key}.edge={bar['edge']!r}")
                if "alignment" in bar and bar["alignment"] not in VALID_SHELL_ENUMS["alignment"]:
                    errors.append(
                        f"{label}: invalid shell.{bar_key}.alignment={bar['alignment']!r}"
                    )
                if "thickness" in bar:
                    t = bar["thickness"]
                    if not isinstance(t, (int, float)) or not (42.0 <= t <= 80.0):
                        errors.append(
                            f"{label}: shell.{bar_key}.thickness={t!r} outside valid range [42, 80]"
                        )
                containers = bar.get("containers")
                if containers is not None:
                    if not isinstance(containers, list):
                        errors.append(f"{label}: shell.{bar_key}.containers must be a list")
                    else:
                        for c_idx, container in enumerate(containers):
                            if not isinstance(container, dict):
                                errors.append(
                                    f"{label}: shell.{bar_key}.containers[{c_idx}] must be an object"
                                )
                                continue
                            items = container.get("items")
                            if not isinstance(items, list) or not items:
                                errors.append(
                                    f"{label}: shell.{bar_key}.containers[{c_idx}].items must be a non-empty list"
                                )
                                continue
                            for item in items:
                                if item not in VALID_SHELL_ENUMS["item"]:
                                    errors.append(
                                        f"{label}: invalid shell item {item!r} in {bar_key}.containers[{c_idx}]"
                                    )

    # Check optional hasWallpaper accuracy in index.json
    wp_obj = meta.get("wallpaper")
    meta_wp_url = wp_obj.get("imageUrl") if isinstance(wp_obj, dict) else None
    has_any_wp = has_embedded_wp or bool(meta_wp_url) or bool(entry.get("wallpaperUrl"))
    if "hasWallpaper" in entry:
        if not isinstance(entry["hasWallpaper"], bool):
            errors.append(f"{label}: index.json hasWallpaper must be a boolean")
        elif entry["hasWallpaper"] != has_any_wp:
            errors.append(
                f"{label}: index.json hasWallpaper={entry['hasWallpaper']} does not match actual wallpaper presence ({has_any_wp})"
            )


def main() -> int:
    errors: list[str] = []
    warnings: list[str] = []

    index_path = ROOT / "index.json"
    if not index_path.is_file():
        print("ERROR: index.json not found")
        return 1

    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: invalid index.json: {exc}")
        return 1

    if not isinstance(data, dict):
        print("ERROR: index.json root must be a JSON object")
        return 1

    presets = data.get("presets")
    if not isinstance(presets, list) or not presets:
        print("ERROR: index.json must contain a non-empty 'presets' list")
        return 1

    seen_ids: set[str] = set()
    referenced_presets: set[pathlib.Path] = set()
    referenced_previews: set[pathlib.Path] = set()

    for i, entry in enumerate(presets):
        if not isinstance(entry, dict):
            errors.append(f"presets[{i}]: entry must be a JSON object")
            continue

        pid = entry.get("id")
        if not isinstance(pid, str) or not ID_PATTERN.match(pid):
            errors.append(f"presets[{i}]: invalid or missing id {pid!r} (expected {ID_PATTERN.pattern})")
            continue
        if pid in seen_ids:
            errors.append(f"presets[{i}]: duplicate id {pid!r}")
            continue
        seen_ids.add(pid)

        for req in ("name", "description", "author", "presetUrl"):
            val = entry.get(req)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{pid}: missing or empty required field {req!r}")

        version = entry.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            errors.append(f"{pid}: version must be a positive integer (got {version!r})")

        ff = entry.get("formFactor")
        if ff not in VALID_FORM_FACTORS:
            errors.append(f"{pid}: invalid formFactor {ff!r} (expected {sorted(VALID_FORM_FACTORS)})")

        colors = entry.get("previewColors")
        if not isinstance(colors, list) or not colors:
            errors.append(f"{pid}: previewColors must be a non-empty list")
        else:
            for c in colors:
                if normalize_hex_color(c) is None:
                    errors.append(f"{pid}: invalid color {c!r} in previewColors")

        preset_url = entry.get("presetUrl", "")
        if isinstance(preset_url, str) and preset_url and not preset_url.startswith(("http://", "https://")):
            target = resolve_local_path(preset_url, f"{pid}.presetUrl", errors)
            if target is not None:
                referenced_presets.add(target)
                raw = target.read_bytes()
                if target.suffix == ".sxtheme":
                    if len(raw) > MAX_SXTHEME_BYTES:
                        errors.append(f"{pid}: {preset_url} exceeds {MAX_SXTHEME_BYTES // (1024 * 1024)} MB limit")
                    meta, has_wp = decode_sxtheme(raw, pid, errors)
                    if meta is not None:
                        validate_metadata(meta, entry, has_wp, pid, errors)
                elif target.suffix == ".json":
                    if len(raw) > MAX_JSON_BYTES:
                        errors.append(f"{pid}: {preset_url} exceeds {MAX_JSON_BYTES // 1024} KB limit")
                    try:
                        meta = json.loads(raw.decode("utf-8"))
                    except Exception as exc:
                        errors.append(f"{pid}: invalid JSON in {preset_url}: {exc}")
                        meta = None
                    if isinstance(meta, dict):
                        has_wp = bool(meta.get("embeddedWallpaperBase64"))
                        validate_metadata(meta, entry, has_wp, pid, errors)
                    elif meta is not None:
                        errors.append(f"{pid}: preset JSON must be an object")
                else:
                    errors.append(f"{pid}: unsupported preset file extension {target.suffix!r}")

        preview_url = entry.get("previewImageUrl")
        if isinstance(preview_url, str) and preview_url and not preview_url.startswith(("http://", "https://")):
            preview_target = resolve_local_path(preview_url, f"{pid}.previewImageUrl", errors)
            if preview_target is not None:
                referenced_previews.add(preview_target)
                raw_img = preview_target.read_bytes()
                if len(raw_img) > MAX_PREVIEW_BYTES:
                    errors.append(
                        f"{pid}: preview {preview_url} is {len(raw_img) // 1024} KB (limit {MAX_PREVIEW_BYTES // 1024} KB)"
                    )
                elif len(raw_img) > WARN_PREVIEW_BYTES:
                    warnings.append(
                        f"{pid}: preview {preview_url} is {len(raw_img) // 1024} KB (consider compressing below {WARN_PREVIEW_BYTES // 1024} KB)"
                    )
                if detect_image_kind(raw_img) is None:
                    errors.append(f"{pid}: preview {preview_url} is not a valid image file")

    # Check for orphaned files
    for folder, referenced in (("presets", referenced_presets), ("previews", referenced_previews)):
        dir_path = ROOT / folder
        if not dir_path.is_dir():
            continue
        for path in sorted(dir_path.iterdir()):
            if path.is_file() and not path.name.startswith(".") and path.resolve() not in referenced:
                errors.append(f"orphaned file not referenced by index.json: {folder}/{path.name}")

    for w in warnings:
        print(f"WARN: {w}")

    if errors:
        for e in errors:
            print(f"ERROR: {e}")
        print(f"\nFAILED: {len(errors)} error(s) found.")
        return 1

    print(f"OK: Validated {len(presets)} preset(s) in index.json ({len(warnings)} warning(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
