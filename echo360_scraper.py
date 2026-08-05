#!/usr/bin/env python3
"""
Bulk-download Echo360 lecture recordings using your browser session.

Canvas hides lecture capture behind an LTI tool, so the recordings never appear
in the Canvas Files API — canvas_scraper.py cannot see them. This script talks
to Echo360 directly instead.

Auth reuses your logged-in browser session (same trick as canvas_scraper.py),
so no access token is needed. Each lesson's media manifest is re-fetched right
before downloading, which also refreshes the short-lived CloudFront signing
cookies — that is what lets a multi-hour run survive.

Quick start:

    python echo360_scraper.py --dry-run
    python echo360_scraper.py --output ./recordings

Output layout:

    recordings/
    └── COMP30024_2026_SM1/
        └── 001_2026-03-04_Week 1 Lecture/
            ├── primary_720p.mp4      # lecturer camera
            └── secondary_720p.mp4    # screen / slides capture
    manifest.jsonl
"""
import argparse
import gzip
import http.cookiejar
import json
import os
import re
import time
import urllib.request

import browser_cookie3

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# Regional Echo360 hosts. Pick the one your institution uses (check the URL when
# you open a recording from Canvas).
KNOWN_HOSTS = [
    "echo360.net.au",   # Australia (UniMelb, most Go8)
    "echo360.org.au",   # Australia (legacy)
    "echo360.org",      # US
    "echo360.org.uk",   # UK
    "echo360.ca",       # Canada
]


def build_opener(host, browser):
    """Seed a cookie jar from the browser, then let it absorb Set-Cookie.

    Absorbing matters: /lesson/{id}/media hands back fresh CloudFront
    signing cookies, and those are what authorise the actual media fetch.
    """
    jar = http.cookiejar.CookieJar()
    loader = getattr(browser_cookie3, browser)
    for cookie in loader(domain_name=host):
        jar.set_cookie(cookie)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", UA), ("Accept", "application/json, */*")]
    return opener


def api(opener, base, path, tries=3):
    for attempt in range(tries):
        try:
            with opener.open(base + path, timeout=60) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def safe(text, limit=60):
    text = re.sub(r'[/\\:*?"<>|]', "-", str(text or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:limit] or "untitled"


def pick_quality(files, want_hd):
    """Echo360 ships each stream at several resolutions; take the extreme one."""
    videos = [f for f in (files or []) if f.get("width")]
    if not videos:
        return None
    videos.sort(key=lambda f: f.get("width", 0))
    return videos[-1] if want_hd else videos[0]


def file_url(entry):
    for key in ("s3Url", "directUri", "uri", "url"):
        if entry.get(key):
            return entry[key]
    for value in entry.values():
        if isinstance(value, str) and value.startswith("http") and ".mp4" in value:
            return value
    return None


def download(opener, url, dest, expected):
    if os.path.exists(dest):
        have = os.path.getsize(dest)
        # Sizes can drift slightly between manifest and delivered bytes.
        if expected and abs(have - expected) < 65536:
            print(f"  SKIP  {os.path.basename(dest)} ({have / 1e6:.0f}MB)", flush=True)
            return "skip", have
    tmp = dest + ".part"
    for attempt in range(3):
        try:
            started = time.time()
            got = 0
            with opener.open(url, timeout=120) as resp, open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
            os.replace(tmp, dest)
            elapsed = max(time.time() - started, 0.01)
            print(f"  OK    {os.path.basename(dest)} {got / 1e6:.0f}MB "
                  f"{got / 1e6 / elapsed:.1f}MB/s", flush=True)
            return "ok", got
        except Exception as exc:
            print(f"  RETRY {os.path.basename(dest)} "
                  f"({attempt + 1}/3, {type(exc).__name__})", flush=True)
            time.sleep(3 * (attempt + 1))
    print(f"  FAIL  {os.path.basename(dest)}", flush=True)
    if os.path.exists(tmp):
        os.remove(tmp)
    return "fail", 0


def main():
    ap = argparse.ArgumentParser(
        description="Bulk-download Echo360 lecture recordings.")
    ap.add_argument("--host", default="echo360.net.au",
                    help=f"Echo360 hostname. Known: {', '.join(KNOWN_HOSTS)}")
    ap.add_argument("--browser", default="chrome",
                    choices=["chrome", "firefox", "safari", "edge", "brave", "arc"])
    ap.add_argument("--output", default="./recordings")
    ap.add_argument("--quality", choices=["hd", "sd"], default="hd",
                    help="hd is roughly 4x the bytes of sd")
    ap.add_argument("--streams", choices=["both", "primary", "secondary"],
                    default="both",
                    help="primary=lecturer camera, secondary=screen capture")
    ap.add_argument("--section", help="Regex; only sections whose name matches")
    ap.add_argument("--dry-run", action="store_true",
                    help="List what would be downloaded, with a size estimate")
    args = ap.parse_args()

    base = f"https://{args.host}"
    opener = build_opener(args.host, args.browser)
    want_hd = args.quality == "hd"

    sections = []
    for block in api(opener, base, "/user/enrollments")["data"]:
        for sec in block.get("userSections", []):
            if not sec.get("lessonCount"):
                continue
            if args.section and not re.search(args.section, sec.get("sectionName", ""), re.I):
                continue
            sections.append(sec)
    sections.sort(key=lambda s: s.get("sectionName", ""))

    total_lessons = sum(s["lessonCount"] for s in sections)
    print(f"Found {len(sections)} sections / {total_lessons} lessons "
          f"(quality={args.quality}, streams={args.streams})\n", flush=True)

    if not args.dry_run:
        os.makedirs(args.output, exist_ok=True)
        manifest = open(os.path.join(args.output, "manifest.jsonl"), "a",
                        encoding="utf-8")

    stats = {"ok": 0, "skip": 0, "fail": 0}
    # Counted separately from failures: a scheduled slot with no recording
    # (public holiday, capture never ran, lecturer pulled an unedited take) is
    # not an error, but it must not be invisible either — otherwise a run that
    # silently missed lessons still reports fail=0.
    lessons_seen = lessons_with_media = 0
    no_media = []
    total_bytes = 0
    started = time.time()

    for idx, sec in enumerate(sections, 1):
        name = sec.get("sectionName") or sec.get("courseCode") or "section"
        print(f"[{idx}/{len(sections)}] {name} — {sec.get('courseName', '')} "
              f"({sec['lessonCount']} lessons)", flush=True)
        sec_dir = os.path.join(args.output, safe(name))

        try:
            syllabus = api(opener, base, f"/section/{sec['sectionId']}/syllabus")["data"]
        except Exception as exc:
            print(f"  syllabus failed ({type(exc).__name__}), skipping", flush=True)
            continue

        for n, item in enumerate(syllabus, 1):
            lesson = (item.get("lesson") or {}).get("lesson") or {}
            lesson_id = lesson.get("id")
            if not lesson_id:
                continue
            date = (lesson.get("timing") or {}).get("start", "")[:10]
            title = safe(lesson.get("displayName") or lesson.get("name") or f"lesson{n}", 50)
            lessons_seen += 1

            try:
                media = api(opener, base, f"/lesson/{lesson_id}/media")["data"]
            except Exception as exc:
                print(f"  [{n}] media failed ({type(exc).__name__})", flush=True)
                stats["fail"] += 1
                continue

            current = None
            for block in media:
                current = (((block.get("video") or {}).get("media") or {})
                           .get("media") or {}).get("current")
                if current:
                    break
            if not current:
                no_media.append(f"{name} [{n}] {date} {title}")
                print(f"  [{n}] {title} — no media available", flush=True)
                continue
            lessons_with_media += 1

            targets = []
            if args.streams in ("both", "primary"):
                chosen = pick_quality(current.get("primaryFiles"), want_hd)
                if chosen:
                    targets.append(("primary", chosen))
            if args.streams in ("both", "secondary"):
                chosen = pick_quality(current.get("secondaryFiles"), want_hd)
                if chosen:
                    targets.append(("secondary", chosen))
            if not targets:
                continue

            if args.dry_run:
                size = sum(t[1].get("size", 0) for t in targets)
                total_bytes += size
                print(f"  [dry-run] {date} {title} "
                      f"({len(targets)} streams, {size / 1e6:.0f}MB)", flush=True)
                continue

            lesson_dir = os.path.join(sec_dir, f"{n:03d}_{date}_{title}")
            os.makedirs(lesson_dir, exist_ok=True)
            print(f"  [{n}/{len(syllabus)}] {date} {title}", flush=True)

            for kind, entry in targets:
                url = file_url(entry)
                if not url:
                    print(f"  no URL for {kind} stream", flush=True)
                    stats["fail"] += 1
                    continue
                dest = os.path.join(lesson_dir, f"{kind}_{entry.get('height', '')}p.mp4")
                status, size = download(opener, url, dest, entry.get("size"))
                stats[status] += 1
                total_bytes += size
                manifest.write(json.dumps(
                    {"section": name, "lesson": title, "date": date, "kind": kind,
                     "status": status, "bytes": size, "path": dest},
                    ensure_ascii=False) + "\n")
                manifest.flush()

    elapsed = time.time() - started
    if args.dry_run:
        print(f"\nWould download ~{total_bytes / 1e9:.0f} GB")
        if no_media:
            print(f"{len(no_media)} scheduled lessons have no recording:")
            for line in no_media:
                print(f"  {line}")
        return

    manifest.close()
    # Lead with lesson coverage, not file counts. A run can finish with
    # fail=0 and still be missing lessons, which is the failure mode that
    # actually matters when you are archiving a degree.
    print(f"\nLessons: {lessons_with_media}/{lessons_seen} had recordings")
    print(f"Files:   ok={stats['ok']} skip={stats['skip']} fail={stats['fail']} "
          f"— {total_bytes / 1e9:.1f} GB in {elapsed / 3600:.1f}h")
    if no_media:
        print(f"\n{len(no_media)} scheduled lessons had no recording "
              f"(public holidays, captures that never ran, withdrawn takes):")
        for line in no_media:
            print(f"  {line}")
    if stats["fail"]:
        print(f"\n{stats['fail']} files failed. Re-run the same command to "
              f"retry them; completed files are skipped.")


if __name__ == "__main__":
    main()
