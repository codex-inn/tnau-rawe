#!/usr/bin/env python3
"""Copy the RAWE public Storage media into this GitHub Pages repository.

The script is deliberately all-or-nothing for the JSON/HTML rewrites: it downloads
and validates every referenced object first. If Supabase returns 402 (or any
other HTTP error), it exits without changing report URLs or front-end code.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "daily-activities-data.json"
STAGING = ROOT / ".rawe-media-staging"
MEDIA_DIR = ROOT / "media"
MANIFEST = ROOT / "media-migration-manifest.json"

SOURCE_PREFIX = (
    "https://xsibfnyngjmdvspbtnfm.supabase.co"
    "/storage/v1/object/public/activity-reports/"
)
PAGES_MEDIA_BASE = "https://codex-inn.github.io/tnau-rawe/media/"
MAX_SINGLE_FILE = 90 * 1024 * 1024
MAX_TOTAL_MEDIA = 650 * 1024 * 1024

HTML_HELPER = """
const GITHUB_MEDIA_BASE='https://codex-inn.github.io/tnau-rawe/media/';
function resolveReportMedia(value){
 const raw=String(value??'');
 try{
  const u=new URL(raw,location.href);
  const marker='/storage/v1/object/public/activity-reports/';
  const index=u.pathname.indexOf(marker);
  if(index<0)return raw;
  const objectPath=u.pathname.slice(index+marker.length);
  return GITHUB_MEDIA_BASE+objectPath.split('/').map(encodeURIComponent).join('/');
 }catch(e){return raw}
}
"""

def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)

def object_path_for(url: str) -> str | None:
    if url.startswith(PAGES_MEDIA_BASE):
        return None
    parsed = urlsplit(url)
    prefix = "/storage/v1/object/public/activity-reports/"
    if parsed.hostname != "xsibfnyngjmdvspbtnfm.supabase.co" or prefix not in parsed.path:
        return None
    raw = unquote(parsed.path.split(prefix, 1)[1])
    p = PurePosixPath(raw)
    if not raw or p.is_absolute() or ".." in p.parts:
        fail(f"Unsafe media path in URL: {url}")
    return p.as_posix()

def gather_urls(rows: list[dict]) -> dict[str, str]:
    by_path: dict[str, str] = {}
    for row in rows:
        for key in ("image_urls", "pdf_url", "tl_signature_url"):
            value = row.get(key)
            values = value if key == "image_urls" and isinstance(value, list) else [value]
            for url in values:
                if not isinstance(url, str) or not url:
                    continue
                object_path = object_path_for(url)
                if object_path:
                    by_path.setdefault(object_path, url)
    return by_path

def download_one(url: str, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    request = Request(url, headers={
        "User-Agent": "RAWE-GitHub-Media-Migration/1.0",
        "Accept": "*/*",
        "Cache-Control": "no-cache",
    })
    try:
        with urlopen(request, timeout=60) as response:
            content_type = response.headers.get("Content-Type", "")
            if response.status != 200:
                fail(f"Storage returned HTTP {response.status} for {url}")
            if "text/html" in content_type.lower():
                fail(f"Storage returned HTML instead of a media file for {url}")
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_SINGLE_FILE:
                fail(f"File exceeds GitHub's safe per-file size limit: {url}")
            size = 0
            with target.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_SINGLE_FILE:
                        fail(f"File exceeds GitHub's safe per-file size limit: {url}")
                    output.write(chunk)
            if size == 0:
                fail(f"Downloaded an empty file: {url}")
            return size
    except HTTPError as exc:
        if exc.code == 402:
            fail(
                "Supabase Storage returned HTTP 402 while downloading media. "
                "The project's egress restriction is still active, so no report "
                "URLs or website files were changed. Retry this workflow after "
                "Supabase allows Storage downloads again."
            )
        fail(f"Supabase Storage returned HTTP {exc.code} for {url}")
    except (URLError, TimeoutError, OSError) as exc:
        fail(f"Could not download {url}: {exc}")

def replace_media_url(url: str) -> str:
    object_path = object_path_for(url)
    if not object_path:
        return url
    return PAGES_MEDIA_BASE + quote(object_path, safe="/._-")

def patch_file(path: Path, replacements: list[tuple[str, str]]) -> None:
    if not path.exists():
        fail(f"Expected website file is missing: {path.name}")
    original = path.read_text(encoding="utf-8")
    updated = original
    for old, new in replacements:
        if old not in updated:
            fail(f"Could not safely patch {path.name}; expected code was not found: {old[:100]}")
        updated = updated.replace(old, new)
    if updated != original:
        path.write_text(updated, encoding="utf-8")

def main() -> None:
    if not DATA_FILE.exists():
        fail("daily-activities-data.json was not found.")
    payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    rows = payload.get("reports") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        fail("daily-activities-data.json does not contain a reports array.")

    media = gather_urls(rows)
    if not media:
        fail("No Supabase Storage media URLs were found; nothing to migrate.")

    print(f"Found {len(rows)} reports and {len(media)} unique media objects.")
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True, exist_ok=True)

    total_existing = sum(p.stat().st_size for p in MEDIA_DIR.rglob("*") if p.is_file()) if MEDIA_DIR.exists() else 0
    total_new = 0
    for index, (object_path, url) in enumerate(media.items(), start=1):
        final = MEDIA_DIR / PurePosixPath(object_path)
        staged = STAGING / PurePosixPath(object_path)
        if final.exists() and final.stat().st_size > 0:
            print(f"[{index}/{len(media)}] already present: {object_path}")
            continue
        size = download_one(url, staged)
        total_new += size
        if total_existing + total_new > MAX_TOTAL_MEDIA:
            fail("Media would exceed the 650 MiB safety limit for this GitHub Pages repository.")
        print(f"[{index}/{len(media)}] downloaded {object_path} ({size:,} bytes)")

    # Only after every source file is available do we place the files in media/.
    for staged in STAGING.rglob("*"):
        if staged.is_file():
            relative = staged.relative_to(STAGING)
            final = MEDIA_DIR / relative
            final.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged), str(final))
    shutil.rmtree(STAGING, ignore_errors=True)

    # Rewrite the static backup copy so its media is independent of Supabase.
    for row in rows:
        if isinstance(row.get("image_urls"), list):
            row["image_urls"] = [replace_media_url(u) if isinstance(u, str) else u for u in row["image_urls"]]
        for key in ("pdf_url", "tl_signature_url"):
            if isinstance(row.get(key), str):
                row[key] = replace_media_url(row[key])
    DATA_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Patch the live report pages only after all assets exist in the repository.
    patch_file(ROOT / "rawe_activities", [
        ("const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';",
         "const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';\n" + HTML_HELPER.strip()),
        (".map(u=>'<img src=\"'+escapePublished(u)+'\" alt=\"Activity photo\">').join('')",
         ".map(u=>'<img src=\"'+escapePublished(resolveReportMedia(u))+'\" alt=\"Activity photo\">').join('')"),
        ("escapePublished(r.pdf_url)", "escapePublished(resolveReportMedia(r.pdf_url))"),
        ("escapePublished(r.tl_signature_url)", "escapePublished(resolveReportMedia(r.tl_signature_url))"),
    ])
    patch_file(ROOT / "report-view.html", [
        ("const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';",
         "const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';\n" + HTML_HELPER.strip()),
        ("currentPdf=x.pdf_url||'';", "currentPdf=resolveReportMedia(x.pdf_url||'');"),
        ("photos.map(u=>'<img src=\"'+esc(u)+'\" alt=\"Activity photo\" onclick=\"openPhoto(this.src)\">').join('')",
         "photos.map(u=>'<img src=\"'+esc(resolveReportMedia(u))+'\" alt=\"Activity photo\" onclick=\"openPhoto(this.src)\">').join('')"),
        ("esc(x.tl_signature_url)", "esc(resolveReportMedia(x.tl_signature_url))"),
    ])
    patch_file(ROOT / "team-leader.html", [
        ("const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';",
         "const SUPABASE_URL='https://xsibfnyngjmdvspbtnfm.supabase.co';\n" + HTML_HELPER.strip()),
        (".map(i=>'<img src=\"'+esc(i)+'\">').join('')",
         ".map(i=>'<img src=\"'+esc(resolveReportMedia(i))+'\">').join('')"),
        ("esc(x.pdf_url)", "esc(resolveReportMedia(x.pdf_url))"),
        ("esc(x.tl_signature_url)", "esc(resolveReportMedia(x.tl_signature_url))"),
    ])

    manifest = {
        "status": "complete",
        "reports": len(rows),
        "unique_media_objects": len(media),
        "downloaded_bytes_this_run": total_new,
        "media_base_url": PAGES_MEDIA_BASE,
        "completed_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))

if __name__ == "__main__":
    main()
