#!/usr/bin/env python3
"""Install a curated RAWE gallery photo bundle into GitHub Pages."""
from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "rawe-gallery-update.zip"
WORK = ROOT / ".rawe-gallery-update"
MEDIA = ROOT / "media" / "gallery"
DATA = ROOT / "gallery-data.json"
BASE = "media/gallery"


def fail(message: str) -> None:
    raise SystemExit("ERROR: " + message)


def main() -> None:
    if not BUNDLE.is_file():
        fail(f"{BUNDLE.name} is missing from the repository root.")
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    try:
        with zipfile.ZipFile(BUNDLE) as archive:
            for info in archive.infolist():
                member = PurePosixPath(info.filename)
                if member.is_absolute() or ".." in member.parts:
                    fail("The gallery ZIP contains an unsafe path.")
                if info.is_dir():
                    continue
                target = WORK.joinpath(*member.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile:
        fail(f"{BUNDLE.name} is not a valid ZIP archive.")

    manifest_path = WORK / "gallery-update-manifest.json"
    if not manifest_path.is_file():
        fail("gallery-update-manifest.json is missing.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        fail("The gallery manifest has no media entries.")
    if manifest.get("total_media") != len(entries):
        fail("The gallery manifest media count does not match its entries.")

    prepared = []
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            fail("Invalid media entry in gallery manifest.")
        filename = item.get("filename", "")
        name = PurePosixPath(filename)
        media_type = item.get("media_type", "image")
        expected_ext = ".webp" if media_type == "image" else ".mp4" if media_type == "video" else None
        if name.name != filename or expected_ext is None or name.suffix.lower() != expected_ext or filename in seen:
            fail(f"Unsafe or invalid gallery media filename: {filename}")
        seen.add(filename)
        staged = WORK / "media" / filename
        if not staged.is_file() or staged.stat().st_size == 0:
            fail(f"Missing or empty gallery media file: media/{filename}")
        if staged.stat().st_size > 30 * 1024 * 1024:
            fail(f"Gallery media file is unexpectedly large: {filename}")
        caption = str(item.get("caption") or "").strip()
        date = str(item.get("date") or "").strip()
        if not caption:
            fail(f"Missing caption for {filename}")
        prepared.append({
            "id": str(item.get("id") or filename),
            "src": f"{BASE}/{filename}",
            "media_type": media_type,
            "caption": caption,
            "alt": str(item.get("alt") or caption),
            "date": date,
            "original_filename": str(item.get("original_filename") or "")
        })

    MEDIA.mkdir(parents=True, exist_ok=True)
    for source in entries:
        shutil.copy2(WORK / "media" / source["filename"], MEDIA / source["filename"])

    existing = {"items": []}
    if DATA.is_file():
        existing = json.loads(DATA.read_text(encoding="utf-8"))
        if not isinstance(existing, dict) or not isinstance(existing.get("items"), list):
            fail("Existing gallery-data.json has an unexpected format.")

    merged = {row.get("id"): row for row in existing["items"] if isinstance(row, dict) and row.get("id")}
    for item in prepared:
        merged[item["id"]] = item
    items = list(merged.values())
    items.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("id") or "")), reverse=True)

    payload = {
        "title": manifest.get("title", "RAWE Programme 2026 · Team Paiyur"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "photos_count": sum(1 for item in items if item.get("media_type", "image") == "image"),
        "videos_count": sum(1 for item in items if item.get("media_type") == "video"),
        "photos_and_videos_count": len(items),
        "items": items
    }
    DATA.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    shutil.rmtree(WORK, ignore_errors=True)
    BUNDLE.unlink()
    print(json.dumps({
        "status": "success",
        "new_media_installed": len(prepared),
        "new_photos_installed": sum(1 for item in prepared if item["media_type"] == "image"),
        "new_videos_installed": sum(1 for item in prepared if item["media_type"] == "video"),
        "gallery_total": len(items),
        "dates": sorted({x["date"] for x in prepared if x.get("date")})
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
