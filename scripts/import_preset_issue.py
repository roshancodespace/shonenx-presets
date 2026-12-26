#!/usr/bin/env python3
"""Imports a ShonenX preset from a GitHub Issue Form submission into the repo."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import pathlib
import re
import struct
import subprocess
import sys
import urllib.parse
import urllib.request

from PIL import Image

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import validate_presets as vp  # noqa: E402

ALLOWED_DOWNLOAD_HOSTS = (
    "github.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
    "user-images.githubusercontent.com",
    "github-production-user-asset-6210df.s3.amazonaws.com",
)
MAX_PREVIEW_DOWNLOAD_BYTES = 12 * 1024 * 1024
MAX_PREVIEW_DIMENSION = 1920


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if not slug or not slug[0].isalnum():
        slug = "preset"
    return slug[:48].rstrip("_")


def unique_slug(base: str, existing_ids: set[str]) -> str:
    if base not in existing_ids:
        return base
    n = 2
    while f"{base}_{n}" in existing_ids:
        n += 1
    return f"{base}_{n}"


def parse_issue_form(body: str) -> dict[str, str]:
    """Parses GitHub Issue Form markdown sections ('### Heading\\nvalue')."""
    sections: dict[str, str] = {}
    current_key: str | None = None
    lines: list[str] = []
    for line in body.splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            if current_key is not None:
                sections[current_key] = "\n".join(lines).strip()
            current_key = m.group(1).strip().lower()
            lines = []
        elif current_key is not None:
            lines.append(line)
    if current_key is not None:
        sections[current_key] = "\n".join(lines).strip()
    return sections


def get_section(sections: dict[str, str], *prefixes: str) -> str:
    for prefix in prefixes:
        p = prefix.lower()
        for k, v in sections.items():
            if k == p or k.startswith(p):
                return "" if v == "_No response_" else v.strip()
    return ""


def extract_first_url(text: str) -> str | None:
    # Markdown image or link first
    md_match = re.search(r"!?\[[^\]]*\]\((https?://[^)\s]+)\)", text)
    if md_match:
        return md_match.group(1)
    # HTML img tag (GitHub mobile sometimes emits <img src="..." />)
    html_match = re.search(r'src=["\'](https?://[^"\'\s]+)["\']', text)
    if html_match:
        return html_match.group(1)
    # Bare URL
    bare_match = re.search(r"(https?://\S+)", text)
    if bare_match:
        return bare_match.group(1).rstrip(").,>")
    return None


def is_allowed_host(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host in ALLOWED_DOWNLOAD_HOSTS:
        return True
    return host.endswith(".githubusercontent.com") or host.startswith("github-production-user-asset-")


def download_bytes(url: str, max_bytes: int) -> tuple[bytes, str]:
    if not is_allowed_host(url):
        raise ValueError(
            f"Refusing to download from non-GitHub host: {urllib.parse.urlparse(url).hostname!r}. "
            "Please attach the file directly to the GitHub issue."
        )
    req = urllib.request.Request(url, headers={"User-Agent": "shonenx-presets-bot/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()
        if not is_allowed_host(final_url):
            # Allow Azure/GitHub blob redirect hosts only if served over HTTPS from GitHub release/attachment storage
            parsed_final = urllib.parse.urlparse(final_url)
            if parsed_final.scheme != "https" or not (parsed_final.hostname or "").endswith(
                (".amazonaws.com", ".githubusercontent.com", ".github.com")
            ):
                raise ValueError(f"Unexpected redirect host: {parsed_final.hostname!r}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Downloaded file exceeds limit of {max_bytes // (1024 * 1024)} MB")
            chunks.append(chunk)
        return b"".join(chunks), final_url


def extract_json_block(text: str) -> dict | None:
    m = re.search(r"```(?:json)?\s*\n(\{.*?\})\s*\n```", text, re.S)
    candidate = m.group(1) if m else (text if text.lstrip().startswith("{") else None)
    if not candidate:
        return None
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("Pasted preset JSON must be an object")
    return data


def read_sxtheme_parts(raw: bytes) -> tuple[int, dict, str | None, bytes | None]:
    errors: list[str] = []
    meta, has_wp = vp.decode_sxtheme(raw, "submission", errors)
    if errors or meta is None:
        raise ValueError("; ".join(errors) if errors else "Invalid .sxtheme file")
    ver, _flags, jlen = struct.unpack(">HHI", raw[4:12])
    offset = 12 + jlen
    ext: str | None = None
    img: bytes | None = None
    if has_wp:
        ext_len = raw[offset]
        offset += 1
        ext = raw[offset : offset + ext_len].decode("utf-8").lower()
        offset += ext_len
        img_len = struct.unpack(">I", raw[offset : offset + 4])[0]
        offset += 4
        img = raw[offset : offset + img_len]
    return ver, meta, ext, img


def write_sxtheme(path: pathlib.Path, ver: int, meta: dict, ext: str | None, img: bytes | None) -> None:
    json_bytes = json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")
    gz_json = gzip.compress(json_bytes, compresslevel=9, mtime=0)
    has_wp = bool(img)
    out = bytearray(vp.SXTH_MAGIC)
    out += struct.pack(">HHI", ver, vp.SXTH_FLAG_HAS_WALLPAPER if has_wp else 0, len(gz_json))
    out += gz_json
    if has_wp and ext:
        ext_bytes = ext.lower().lstrip(".").encode("utf-8")[:16]
        out += struct.pack("B", len(ext_bytes))
        out += ext_bytes
        out += struct.pack(">I", len(img))
        out += img
    path.write_bytes(bytes(out))


def optimize_preview_png(raw: bytes, out_path: pathlib.Path) -> None:
    im = Image.open(io.BytesIO(raw))
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (14, 14, 20, 255))
        im = Image.alpha_composite(bg, rgba).convert("RGB")
    else:
        im = im.convert("RGB")

    if max(im.size) > MAX_PREVIEW_DIMENSION:
        scale = MAX_PREVIEW_DIMENSION / max(im.size)
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS)

    quantized = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
    quantized.save(out_path, "PNG", optimize=True, compress_level=9)

    if out_path.stat().st_size > vp.MAX_PREVIEW_BYTES:
        # Step down resolution once if still over hard limit
        scale = 1280 / max(im.size)
        if scale < 1.0:
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS)
            quantized = im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.FLOYDSTEINBERG)
            quantized.save(out_path, "PNG", optimize=True, compress_level=9)


def fetch_issue(issue_number: int, repo: str | None) -> dict:
    cmd = ["gh", "api"]
    if repo:
        cmd.append(f"repos/{repo}/issues/{issue_number}")
    else:
        cmd.append(f"repos/{{owner}}/{{repo}}/issues/{issue_number}")
    result = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def import_from_issue_data(issue: dict, root: pathlib.Path = ROOT) -> dict:
    body = issue.get("body") or ""
    author_login = (issue.get("user") or {}).get("login") or "community"
    author_tag = f"@{author_login}"

    sections = parse_issue_form(body)
    preset_name = " ".join(get_section(sections, "preset name").split())
    description = " ".join(get_section(sections, "description").split())
    form_factor = get_section(sections, "form factor").lower()
    preset_field = get_section(sections, "preset file")
    preview_field = get_section(sections, "preview screenshot", "preview image")

    if not preset_name:
        raise ValueError("Missing 'Preset Name' section in issue body.")
    if not description:
        raise ValueError("Missing 'Description' section in issue body.")
    if form_factor not in vp.VALID_FORM_FACTORS:
        raise ValueError(f"Invalid 'Form Factor': {form_factor!r} (expected one of {sorted(vp.VALID_FORM_FACTORS)}).")
    if not preset_field:
        raise ValueError("Missing 'Preset File' attachment or JSON block.")

    index_path = root / "index.json"
    index_data = json.loads(index_path.read_text(encoding="utf-8"))
    existing_ids = {e.get("id", "") for e in index_data.get("presets", [])}
    preset_id = unique_slug(slugify(preset_name), existing_ids)

    preset_url = extract_first_url(preset_field)
    presets_dir = root / "presets"
    previews_dir = root / "previews"
    presets_dir.mkdir(parents=True, exist_ok=True)
    previews_dir.mkdir(parents=True, exist_ok=True)

    is_sxtheme = False
    sx_ver = vp.SXTH_VERSION
    wp_ext: str | None = None
    wp_img: bytes | None = None

    if preset_url:
        raw, final_url = download_bytes(preset_url, vp.MAX_SXTHEME_BYTES)
        if raw.startswith(vp.SXTH_MAGIC):
            is_sxtheme = True
            sx_ver, meta, wp_ext, wp_img = read_sxtheme_parts(raw)
        elif raw.lstrip().startswith((b"<!DOCTYPE", b"<html")):
            raise ValueError(
                "GitHub returned a webpage instead of the attached file. "
                "Please re-attach the .sxtheme file or paste JSON directly."
            )
        else:
            if len(raw) > vp.MAX_JSON_BYTES:
                raise ValueError(f"JSON preset exceeds {vp.MAX_JSON_BYTES // 1024} KB limit.")
            meta = json.loads(raw.decode("utf-8"))
            if not isinstance(meta, dict):
                raise ValueError(f"Preset JSON from {final_url} must be an object.")
    else:
        meta = extract_json_block(preset_field)
        if meta is None:
            raise ValueError("No attachment URL or valid JSON block found under 'Preset File'.")

    version = meta.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        version = 2

    # Normalize embedded metadata to match index.json
    meta["id"] = preset_id
    meta["name"] = preset_name
    meta["description"] = description
    meta["author"] = author_tag
    meta["version"] = version
    meta["formFactor"] = form_factor

    raw_colors = meta.get("previewColors")
    norm_colors = []
    if isinstance(raw_colors, list):
        norm_colors = [c for c in (vp.normalize_hex_color(x) for x in raw_colors) if c is not None]
    if not norm_colors:
        norm_colors = ["0xFF3D5AFE", "0xFF00E676", "0xFF1E1E2E"]

    if is_sxtheme:
        preset_rel = f"presets/{preset_id}.sxtheme"
        write_sxtheme(root / preset_rel, sx_ver, meta, wp_ext, wp_img)
        has_wallpaper = bool(wp_img)
    else:
        preset_rel = f"presets/{preset_id}.json"
        (root / preset_rel).write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        has_wallpaper = bool(meta.get("embeddedWallpaperBase64"))

    wp_obj = meta.get("wallpaper")
    if isinstance(wp_obj, dict) and wp_obj.get("imageUrl"):
        has_wallpaper = True

    preview_rel: str | None = None
    preview_url = extract_first_url(preview_field) if preview_field else None
    if preview_url:
        img_raw, _ = download_bytes(preview_url, MAX_PREVIEW_DOWNLOAD_BYTES)
        if vp.detect_image_kind(img_raw) is None:
            raise ValueError("Attached preview screenshot is not a valid PNG/JPG/WebP/GIF image.")
        preview_rel = f"previews/{preset_id}.png"
        optimize_preview_png(img_raw, root / preview_rel)

    entry: dict = {
        "id": preset_id,
        "name": preset_name,
        "description": description,
        "author": author_tag,
        "version": version,
        "formFactor": form_factor,
        "previewColors": norm_colors,
        "presetUrl": preset_rel,
        "hasWallpaper": has_wallpaper,
    }
    if preview_rel:
        entry["previewImageUrl"] = preview_rel

    index_data["presets"].append(entry)
    index_path.write_text(json.dumps(index_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "preset_id": preset_id,
        "preset_name": preset_name,
        "author": author_tag,
        "form_factor": form_factor,
        "preset_path": preset_rel,
        "preview_path": preview_rel or "",
        "has_wallpaper": str(has_wallpaper).lower(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Import a preset from a GitHub issue submission.")
    parser.add_argument("--issue", type=int, help="GitHub issue number")
    parser.add_argument("--repo", help="GitHub repo (owner/name)")
    parser.add_argument("--issue-json", type=pathlib.Path, help="Read issue JSON from file (for local testing)")
    args = parser.parse_args()

    if args.issue_json:
        issue = json.loads(args.issue_json.read_text(encoding="utf-8"))
    elif args.issue:
        issue = fetch_issue(args.issue, args.repo)
    else:
        parser.error("Provide either --issue or --issue-json")

    result = import_from_issue_data(issue)
    print(json.dumps(result, indent=2))

    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as fh:
            for k, v in result.items():
                fh.write(f"{k}={v}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
