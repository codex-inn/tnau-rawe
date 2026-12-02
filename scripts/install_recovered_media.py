#!/usr/bin/env python3
"""Install the user-provided, date-mapped RAWE photo bundle into GitHub Pages."""
from __future__ import annotations
import json
import shutil
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "incoming-rawe-media.zip"
WORK = ROOT / ".incoming-rawe-media"
DATA = ROOT / "daily-activities-data.json"
MEDIA = ROOT / "media"
MANIFEST_OUT = ROOT / "media-migration-manifest.json"
PAGES_BASE = "https://codex-inn.github.io/tnau-rawe"

def fail(message: str) -> None:
    raise SystemExit("ERROR: " + message)

def main() -> None:
    if not BUNDLE.is_file():
        fail("incoming-rawe-media.zip is missing from the repository root.")
    if not DATA.is_file():
        fail("daily-activities-data.json is missing.")
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    try:
        with zipfile.ZipFile(BUNDLE) as archive:
            for info in archive.infolist():
                member = PurePosixPath(info.filename)
                if member.is_absolute() or ".." in member.parts:
                    fail("The media ZIP contains an unsafe path.")
                if info.is_dir():
                    continue
                target = WORK.joinpath(*member.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile:
        fail("incoming-rawe-media.zip is not a valid ZIP archive.")

    manifest_path = WORK / "media-migration-manifest.json"
    if not manifest_path.is_file():
        fail("The uploaded package does not contain media-migration-manifest.json.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    date_map = manifest.get("report_date_map")
    if not isinstance(date_map, dict) or not date_map:
        fail("The package does not contain a valid activity-date photo map.")

    payload = json.loads(DATA.read_text(encoding="utf-8"))
    reports = payload.get("reports")
    if not isinstance(reports, list):
        fail("daily-activities-data.json has no reports array.")

    copied = 0
    mapped_reports = 0
    mapped_dates = set()
    for row in reports:
        date = row.get("activity_date")
        source_names = date_map.get(date)
        if not source_names:
            # Keep the historic URLs as backup metadata, but avoid rendering
            # blocked Supabase URLs as broken images in the public site.
            row.setdefault("supabase_original_image_urls", row.get("image_urls", []))
            row["image_urls"] = []
            continue

        local_urls = []
        for index, _source_name in enumerate(source_names, start=1):
            rel = Path("media") / "activities" / date / f"{index:02d}.webp"
            staged = WORK / rel
            if not staged.is_file() or staged.stat().st_size == 0:
                fail(f"Missing or empty media file: {rel.as_posix()}")
            local_urls.append(f"{PAGES_BASE}/{rel.as_posix()}")
        row.setdefault("supabase_original_image_urls", row.get("image_urls", []))
        row["image_urls"] = local_urls
        row["local_media_source"] = "User-provided Paiyur WhatsApp export"
        copied += len(local_urls)
        mapped_reports += 1
        mapped_dates.add(date)

    # The repository already contains the Team Leader's standard signature asset.
    # Point existing signature records at that static file so those do not depend
    # on Supabase Storage either.
    signature_asset = ROOT / "team-leader-signature.png"
    signature_url = f"{PAGES_BASE}/team-leader-signature.png"
    if signature_asset.is_file():
        for row in reports:
            if row.get("tl_signature_url"):
                row.setdefault("supabase_original_tl_signature_url", row["tl_signature_url"])
                row["tl_signature_url"] = signature_url

    # Copy validated media into the website's published media directory.
    src_media = WORK / "media"
    if not src_media.is_dir():
        fail("The uploaded package does not contain media/ files.")
    for item in src_media.rglob("*"):
        if item.is_file():
            rel = item.relative_to(WORK)
            target = ROOT / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)

    payload["media_migration"] = {
        "status": "completed_from_user_provided_whatsapp_export",
        "reports_total": len(reports),
        "reports_with_local_images": mapped_reports,
        "images_installed": copied,
        "reports_without_recovered_images": [
            row.get("activity_date") for row in reports
            if not row.get("image_urls")
        ],
        "original_supabase_image_urls_preserved": True,
        "source": "User-provided Paiyur WhatsApp group export",
        "note": "Recovered photos are hosted on GitHub Pages. Original Supabase URLs remain in supabase_original_image_urls as backup metadata."
    }
    DATA.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    MANIFEST_OUT.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    shutil.rmtree(WORK, ignore_errors=True)
    BUNDLE.unlink()
    print(json.dumps(payload["media_migration"], ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
