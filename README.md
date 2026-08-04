# canvas-scraper

Bulk-download every lecture slide from your university's Canvas LMS, organized
into per-course / per-week folders, in one command.

No access token required — the script reads your existing browser session
cookies, so as long as you're logged into Canvas in Chrome / Firefox / Safari /
Edge, it just works.

Tested on **macOS 14+** with Chrome. Should also work on Linux and Windows
(see [Platform support](#platform-support) below).

---

## Why

Many Canvas instances (UniMelb among them) disable student-generated Personal
Access Tokens, so the usual `curl -H "Authorization: Bearer ..."` approach is
blocked. This tool sidesteps that by reusing your browser's logged-in session.

Pages with embedded file links (the most common pattern at UniMelb) are
parsed automatically — you get every PDF the lecturer linked, not just the
ones uploaded as "File" items.

---

## Quick start

```bash
git clone https://github.com/ZHENYUR/canvas-scraper.git
cd canvas-scraper
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp config.example.yaml config.yaml
# edit config.yaml: set base_url to your Canvas hostname

python canvas_scraper.py --dry-run        # preview what would be downloaded
python canvas_scraper.py --output ./slides
```

Output layout:

```
slides/
├── COMP30024_2026_SM1/
│   └── Lectures/
│       ├── week01.pdf
│       └── ...
├── COMP30023_2026_SM1/
│   └── Week 1/
│       └── ...
└── manifest.json          # log of every file pulled
```

---

## Configuration

`config.yaml` (gitignored — copy from `config.example.yaml`):

```yaml
base_url: canvas.lms.unimelb.edu.au

# Optional Canvas Personal Access Token (skips browser-cookie path)
# token: 1234~AbCdEf...

# Optional regex filters
# course_filter: "COMP3002[0-9]"
# module_filter: "lecture|week|syllabus"
```

CLI flags override the YAML:

| Flag | Effect |
|---|---|
| `--base-url HOST` | Canvas hostname (e.g. `canvas.lms.unimelb.edu.au`) |
| `--course REGEX` | Restrict to courses whose code/name matches |
| `--module REGEX` | Restrict to module names matching |
| `--types pdf,pptx,zip` | Comma-separated file extensions to keep |
| `--output DIR` | Where to write (default `./output`) |
| `--browser chrome\|firefox\|safari\|edge\|brave\|arc` | Which browser to read cookies from |
| `--token TOKEN` | Use a Canvas access token instead of browser cookies |
| `--concurrent N` | Max concurrent downloads (default 5) |
| `--dry-run` | List files but don't download |

---

## How it works

1. **Auth via browser cookie.** `browser-cookie3` reads cookies for the
   Canvas hostname *and its parent domains* — important because Canvas file
   URLs frequently redirect through an SSO host (e.g. UniMelb redirects
   `canvas.lms.unimelb.edu.au` → `lms.unimelb.edu.au` for SSO). Cookies are
   loaded into an `aiohttp.CookieJar` so they're attached per-host across
   redirects.

2. **Discover files.** For each active course the script:
   - Lists modules via `/api/v1/courses/{id}/modules?include[]=items`.
   - For `File` items: extract the file ID directly.
   - For `Page` items: fetch the page body and regex `/files/(\d+)` out of
     the HTML — Canvas Pages routinely link PDFs that wouldn't appear in
     the Files index.

3. **Download.** Each file's `display_name` and signed `url` are pulled from
   `/api/v1/files/{id}`. Downloads run concurrently with a semaphore.
   Existing files >50 KB are skipped, so re-runs are cheap.

4. **Sanity check.** If a download returns `Content-Type: text/html`, the
   script aborts that file (almost certainly an SSO bounce, not the PDF).

---

## Platform support

| OS / Browser | Status |
|---|---|
| macOS / Chrome | ✅ tested |
| macOS / Firefox | likely works (Firefox stores cookies in plain SQLite, no Keychain prompt) |
| macOS / Safari | likely works via `--browser safari` |
| Linux / Chrome | should work — `browser-cookie3` supports it |
| Linux / Firefox | should work |
| Windows / Chrome | should work — `browser-cookie3` decrypts via DPAPI |
| Windows / Firefox | should work |

The first time you run with `--browser chrome` on **macOS**, the OS will
prompt for Keychain access to "Chrome Safe Storage". Click **Always Allow**.
This is normal — Chrome encrypts cookies at rest and the decryption key
lives in Keychain.

On Linux you may need `python3-keyring` / `secretstorage` so `browser-cookie3`
can read GNOME-keyring / KWallet. Run errors here usually point at that.

If you'd rather not give Python any keychain access, generate a Canvas
Personal Access Token (Settings → Approved Integrations) and pass it via
`--token` or `CANVAS_TOKEN=...` env var. Note: many institutions disable
student-generated tokens.

---

## Tested universities

- University of Melbourne — `canvas.lms.unimelb.edu.au`

Should work on any Canvas instance, including:

- `*.instructure.com` (the standard Canvas cloud host)
- Most Australian Go8 universities that use Canvas
- US universities on Canvas

If you try another and it works (or doesn't), open an issue.

---

## Post-processing: filename cleanup

Canvas filenames are messy (`week04-alphabeta.pdf`, `2026-WK7-DNS-Mail-RPC.pdf`,
`COMP30027-13-ClassifierCombination_v2026.pdf`, …). After downloading,
`examples/rename_unimelb_2026_s1.py` shows one approach to normalising them
into a consistent `W{NN}_{Topic}.pdf` / `Lec_{Topic}.pdf` scheme.

```bash
python examples/rename_unimelb_2026_s1.py --root ./slides             # dry-run
python examples/rename_unimelb_2026_s1.py --root ./slides --apply     # execute
```

Treat it as a template — copy and edit `AI_MAP`, `ML_MAP`, and `cs_rename()`
to match your subjects. It detects collisions before doing anything.

---

## Lecture recordings: `echo360_scraper.py`

Canvas exposes lecture capture as an embedded LTI tool, so the recordings never
appear in the Files API and `canvas_scraper.py` cannot see them. `echo360_scraper.py`
talks to Echo360 directly instead, reusing the same browser-session trick.

```bash
python echo360_scraper.py --dry-run                    # list + size estimate
python echo360_scraper.py --output ./recordings        # download everything
python echo360_scraper.py --section "COMP30024"        # one subject
python echo360_scraper.py --quality sd                 # ~4x smaller
```

| Flag | Effect |
|---|---|
| `--host HOST` | Echo360 hostname (default `echo360.net.au`; also `.org`, `.org.uk`, `.ca`) |
| `--output DIR` | Where to write (default `./recordings`) |
| `--quality hd\|sd` | `hd` = 720p, `sd` = 360p (roughly a quarter of the bytes) |
| `--streams both\|primary\|secondary` | `primary` = lecturer camera, `secondary` = screen/slides |
| `--section REGEX` | Restrict to sections whose name matches |
| `--dry-run` | List lessons and estimate total size |

Each lesson lands in `{SECTION}/{NNN}_{date}_{title}/`, with a `manifest.jsonl`
logging every file.

**Two streams per lesson.** Echo360 records the lecturer and the projected
screen separately. `secondary` (the screen) is usually the one worth keeping;
`--streams secondary` roughly halves the download.

**Size.** Budget ~0.5 GB per lesson at HD with both streams. A full degree's
worth of recordings runs into the hundreds of gigabytes — check `--dry-run`
first.

**Resume.** Existing files whose size matches the manifest are skipped, so
re-running the same command continues where it stopped. The media manifest for
each lesson is re-fetched immediately before download, which refreshes the
short-lived CloudFront signing cookies — that is what lets multi-hour runs
survive.

**Keep the machine awake.** On macOS, tie a `caffeinate` assertion to the
download so it releases itself when the run finishes:

```bash
python echo360_scraper.py --output ./recordings & caffeinate -i -m -w $!
```

---

## Limitations

- Files behind quizzes or embedded LTI tools aren't reachable via the Canvas API
  — that's what `echo360_scraper.py` is for, at least for lecture capture.
- Kaltura and Panopto recordings aren't supported.
- Rate limit: default 5 concurrent connections. Bump with `--concurrent`,
  but be respectful — Canvas does throttle.

---

## License

MIT — see [LICENSE](./LICENSE).
