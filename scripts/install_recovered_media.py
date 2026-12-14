#!/usr/bin/env python3
"""Install the user-provided, date-mapped RAWE photo bundle into GitHub Pages."""
from __future__ import annotations
import json
import shutil
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "rawe-activity-update-nov27-dec10.zip"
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

    # Validate every date's files before modifying report records.
    urls_by_date = {}
    for date, source_names in date_map.items():
        if not isinstance(source_names, list) or not source_names:
            fail(f"Invalid or empty photo list for {date}.")
        local_urls = []
        for index, _source_name in enumerate(source_names, start=1):
            rel = Path("media") / "activities" / date / f"{index:02d}.webp"
            staged = WORK / rel
            if not staged.is_file() or staged.stat().st_size == 0:
                fail(f"Missing or empty media file: {rel.as_posix()}")
            local_urls.append(f"{PAGES_BASE}/{rel.as_posix()}")
        urls_by_date[date] = local_urls

    # Preserve older reports and their already-installed GitHub images.
    # Only dates explicitly present in this ZIP are updated.
    for row in reports:
        date = row.get("activity_date")
        if date in urls_by_date:
            original = row.get("image_urls") or []
            if any(isinstance(u, str) and "xsibfnyngjmdvspbtnfm.supabase.co" in u for u in original):
                row.setdefault("supabase_original_image_urls", original)
            row["image_urls"] = urls_by_date[date]
            row["local_media_source"] = "User-provided Paiyur WhatsApp export"

    # Append or refresh the six report entries supplied with this ZIP.
    new_reports = manifest.get("new_reports", [])
    if not isinstance(new_reports, list):
        fail("new_reports must be a list in the media manifest.")
    existing_by_date = {row.get("activity_date"): row for row in reports}
    added = 0
    for incoming in new_reports:
        if not isinstance(incoming, dict):
            fail("Every new report entry must be an object.")
        date = incoming.get("activity_date")
        if date not in urls_by_date:
            fail(f"New report {date} has no matching photo list.")
        row = dict(incoming)
        row["image_urls"] = urls_by_date[date]
        row["local_media_source"] = "User-provided Paiyur WhatsApp export"
        existing = existing_by_date.get(date)
        if existing is not None:
            # Preserve the original identifier if this date was already entered.
            keep_id = existing.get("id")
            existing.update(row)
            if keep_id is not None:
                existing["id"] = keep_id
        else:
            reports.append(row)
            existing_by_date[date] = row
            added += 1

    # Keep the public archive newest-first, matching the existing page layout.
    reports.sort(key=lambda row: str(row.get("activity_date") or ""), reverse=True)
    if reports:
        payload["updated_at"] = max(str(row.get("activity_date") or "") for row in reports)

    # Copy validated media into the website's published media directory.
    # Preserve original per-report signatures; the uploaded WhatsApp archive
    # does not provide validated signature image files.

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

    local_report_rows = [
        row for row in reports
        if any(isinstance(url, str) and url.startswith(PAGES_BASE + "/media/") for url in (row.get("image_urls") or []))
    ]
    total_local_images = sum(
        1 for row in reports for url in (row.get("image_urls") or [])
        if isinstance(url, str) and url.startswith(PAGES_BASE + "/media/")
    )
    payload["media_migration"] = {
        "status": "completed_from_user_provided_whatsapp_export",
        "reports_total": len(reports),
        "reports_with_local_images": len(local_report_rows),
        "images_installed": total_local_images,
        "reports_added_this_batch": added,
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
