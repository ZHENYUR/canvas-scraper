#!/usr/bin/env python3
"""
Canvas LMS Bulk Slide Downloader
=================================
Works with any university running Canvas (UniMelb, Sydney, UNSW, ANU, etc.).
Reads session cookies from your logged-in browser — no API token required.

Usage:
    python canvas_scraper.py                          # Uses config.yaml
    python canvas_scraper.py --course "COMP3002"      # Filter courses
    python canvas_scraper.py --types pdf,pptx,docx    # File type filter
    python canvas_scraper.py --dry-run                # List only, no download
    python canvas_scraper.py --browser firefox        # Switch browser

Requires:
    pip install -r requirements.txt
"""

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import aiohttp
import yaml

try:
    import browser_cookie3
except ImportError:
    browser_cookie3 = None


# -----------------------------------------------------------------------------
# Auth helpers
# -----------------------------------------------------------------------------

def extract_cookies(domain: str, browser: str = 'chrome'):
    """Pull cookies for a domain (and its parent domain for SSO) from a local
    browser, returning a CookieJar that aiohttp can use across redirects.

    Many universities redirect file downloads through an SSO host
    (e.g. canvas.lms.unimelb.edu.au → lms.unimelb.edu.au → Okta).
    A flat dict only carries cookies to ONE host, so we must extract for the
    full apex domain and pass a real CookieJar so aiohttp routes cookies per
    host on redirects.
    """
    if browser_cookie3 is None:
        sys.exit("✗ browser_cookie3 not installed. Run: pip install browser-cookie3")

    fn_map = {
        'chrome':  browser_cookie3.chrome,
        'firefox': browser_cookie3.firefox,
        'safari':  browser_cookie3.safari,
        'edge':    browser_cookie3.edge,
        'brave':   browser_cookie3.brave,
        'arc':     getattr(browser_cookie3, 'arc', None),
    }
    fn = fn_map.get(browser)
    if fn is None:
        sys.exit(f"✗ Unsupported browser: {browser}")

    # Try a few domain scopes: full canvas host, parent, and apex.
    parts = domain.split('.')
    candidates = []
    for i in range(len(parts) - 1):
        candidates.append('.'.join(parts[i:]))
    # candidates = [canvas.lms.unimelb.edu.au, lms.unimelb.edu.au,
    #               unimelb.edu.au, edu.au]
    candidates = candidates[:-1]  # drop the public-suffix one

    from http.cookiejar import CookieJar
    merged = CookieJar()
    counts = {}
    for d in candidates:
        try:
            cj = fn(domain_name=d)
        except Exception as e:
            continue
        n = 0
        for c in cj:
            merged.set_cookie(c)
            n += 1
        counts[d] = n

    if not list(merged):
        sys.exit(
            f"✗ No cookies found for {domain} in {browser}. "
            f"Are you logged into Canvas in that browser?"
        )
    print(f"   cookie scopes: {counts}")
    return merged


# -----------------------------------------------------------------------------
# Scraper
# -----------------------------------------------------------------------------

class CanvasScraper:
    def __init__(
        self,
        base_url: str,
        cookies=None,  # CookieJar OR dict
        token: Optional[str] = None,
        output_dir: Path = Path('./output'),
        verbose: bool = True,
    ):
        self.base_url = base_url.rstrip('/')
        self.cookie_jar = cookies  # passed at Session level instead of per request
        self.headers = {'Authorization': f'Bearer {token}'} if token else {}
        self.output_dir = output_dir
        self.verbose = verbose
        self.manifest = []

    # ------------ HTTP ------------

    async def _api(self, session: aiohttp.ClientSession, path: str, params=None):
        """GET an API endpoint; follow Link rel=next pagination automatically."""
        url = path if path.startswith('http') else f'{self.base_url}{path}'
        async with session.get(
            url,
            params=params,
            headers=self.headers,
        ) as r:
            if r.status == 401:
                sys.exit("✗ 401 Unauthorized. Token expired or wrong cookies.")
            r.raise_for_status()
            data = await r.json()
            link = r.headers.get('Link', '')
            m = re.search(r'<([^>]+)>;\s*rel="next"', link)
            if m and isinstance(data, list):
                data.extend(await self._api(session, m.group(1)))
            return data

    # ------------ Discovery ------------

    async def list_courses(self, session):
        courses, seen = [], set()
        for state in ('active', 'completed'):
            for c in await self._api(
                session,
                f'/api/v1/courses?enrollment_state={state}&per_page=100'
            ):
                if isinstance(c, dict) and c.get('id') not in seen:
                    seen.add(c['id'])
                    courses.append(c)
        return courses

    async def list_modules(self, session, course_id):
        return await self._api(
            session,
            f'/api/v1/courses/{course_id}/modules?include[]=items&per_page=100'
        )

    async def get_page_body(self, session, course_id, page_url):
        try:
            data = await self._api(
                session,
                f'/api/v1/courses/{course_id}/pages/{page_url}'
            )
            return data.get('body') or ''
        except Exception:
            return ''

    async def get_file_info(self, session, file_id):
        try:
            return await self._api(session, f'/api/v1/files/{file_id}')
        except Exception:
            return None

    async def discover_files(self, session, course_id, module_filter=None):
        """Return {file_id: {module, title}} for every PDF/PPTX/etc. linked
        from this course (via File items AND Pages that embed file links)."""
        modules = await self.list_modules(session, course_id)
        meta = {}

        for m in modules:
            if module_filter and not re.search(module_filter, m['name'], re.I):
                continue

            for item in m.get('items', []) or []:
                t = item.get('type')
                if t == 'File':
                    match = re.search(r'files/(\d+)', item.get('url', ''))
                    if match:
                        meta[match.group(1)] = {
                            'module': m['name'],
                            'source': 'file_item',
                            'title': item.get('title', ''),
                        }
                elif t == 'Page' and item.get('page_url'):
                    body = await self.get_page_body(
                        session, course_id, item['page_url']
                    )
                    for fm in re.finditer(r'/files/(\d+)', body):
                        fid = fm.group(1)
                        if fid not in meta:
                            meta[fid] = {
                                'module': m['name'],
                                'page': item.get('title', ''),
                                'source': 'page_embed',
                            }
        return meta

    # ------------ Download ------------

    async def download_one(self, session, url, dest: Path):
        # Treat existing-but-tiny (likely-HTML login page) as not-downloaded
        if dest.exists() and dest.stat().st_size > 50 * 1024:
            return 'skipped'
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + '.part')
        async with session.get(url) as r:
            r.raise_for_status()
            # Sanity check: if Canvas redirected us to an HTML login page,
            # the response Content-Type will be text/html, not the file MIME.
            ctype = r.headers.get('Content-Type', '')
            if 'html' in ctype.lower() and not str(dest).lower().endswith('.html'):
                raise RuntimeError(
                    f'got HTML instead of file (auth issue?). final url={r.url}'
                )
            with open(tmp, 'wb') as f:
                async for chunk in r.content.iter_chunked(64 * 1024):
                    f.write(chunk)
        tmp.rename(dest)
        return 'downloaded'

    # ------------ Driver ------------

    async def run(
        self,
        course_filter=None,
        module_filter=None,
        file_types=None,
        max_concurrent=5,
        dry_run=False,
    ):
        connector = aiohttp.TCPConnector(limit=max_concurrent * 2)
        timeout = aiohttp.ClientTimeout(total=600)
        # Build an aiohttp CookieJar that preserves per-cookie domain so cookies
        # apply correctly across cross-domain redirects (Canvas → file CDN → SSO).
        cookie_jar = aiohttp.CookieJar(unsafe=True)
        jar = self.cookie_jar
        if jar is not None:
            from http.cookies import SimpleCookie
            from yarl import URL as YarlURL
            for c in jar:
                sc = SimpleCookie()
                sc[c.name] = c.value
                sc[c.name]['domain'] = c.domain
                sc[c.name]['path'] = c.path or '/'
                if c.secure:
                    sc[c.name]['secure'] = True
                # Use a response URL on the cookie's domain so aiohttp accepts
                # the Set-Cookie domain attribute correctly.
                domain = c.domain.lstrip('.')
                scheme = 'https'
                cookie_jar.update_cookies(
                    sc, response_url=YarlURL(f'{scheme}://{domain}/')
                )
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=timeout,
            cookie_jar=cookie_jar,
        ) as session:
            courses = await self.list_courses(session)
            print(f'\n📋 Found {len(courses)} active courses')

            for c in courses:
                code = c.get('course_code') or ''
                name = c.get('name') or ''
                cid = c['id']

                if course_filter and not re.search(
                    course_filter, f'{code} {name}', re.I
                ):
                    continue

                print(f'\n📚 {code} — {name} (id={cid})')
                meta = await self.discover_files(session, cid, module_filter)
                print(f'   discovered {len(meta)} candidate files')

                course_dir = self.output_dir / self._safe(code or str(cid))
                sem = asyncio.Semaphore(max_concurrent)

                async def handle(fid, info):
                    async with sem:
                        finfo = await self.get_file_info(session, fid)
                        if not finfo:
                            return
                        fname = finfo.get('display_name') or finfo.get('filename') or f'{fid}.bin'

                        if file_types and not any(
                            fname.lower().endswith('.' + t) for t in file_types
                        ):
                            return

                        # Folder structure: course_dir / module_name / file
                        module_dir = course_dir / self._safe(info.get('module', 'misc'))
                        dest = module_dir / self._safe(fname)

                        if dry_run:
                            status = 'dry-run'
                            print(f'   [{status}] {info.get("module")}/{fname}')
                        else:
                            try:
                                status = await self.download_one(
                                    session, finfo['url'], dest
                                )
                                print(f'   [{status}] {info.get("module")}/{fname}')
                            except Exception as e:
                                status = f'error: {e}'
                                print(f'   [ERROR] {fname}: {e}')

                        self.manifest.append({
                            'course': code,
                            'module': info.get('module'),
                            'page': info.get('page'),
                            'file': fname,
                            'size': finfo.get('size'),
                            'status': status,
                            'path': str(dest),
                        })

                await asyncio.gather(*[
                    handle(fid, info) for fid, info in meta.items()
                ])

        # Manifest
        if not dry_run and self.manifest:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            mpath = self.output_dir / 'manifest.json'
            with open(mpath, 'w') as f:
                json.dump(self.manifest, f, indent=2, ensure_ascii=False)
            print(f'\n📄 Manifest: {mpath}')

        # Summary
        downloaded = sum(1 for m in self.manifest if m['status'] == 'downloaded')
        skipped = sum(1 for m in self.manifest if m['status'] == 'skipped')
        errored = sum(1 for m in self.manifest if 'error' in str(m['status']))
        print(f'\n✅ Done. downloaded={downloaded} skipped={skipped} errors={errored}')

    @staticmethod
    def _safe(name: str) -> str:
        """Make a filename/folder name filesystem-safe."""
        return re.sub(r'[\/\\:*?"<>|]', '_', name).strip()[:200]


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(
        description='Bulk download lecture slides from any Canvas LMS instance.'
    )
    p.add_argument('--config', default='config.yaml',
                   help='YAML config file (default: config.yaml)')
    p.add_argument('--base-url', help='Canvas hostname (e.g. canvas.lms.unimelb.edu.au)')
    p.add_argument('--course', help='Course filter regex (matches code + name)')
    p.add_argument('--module', help='Module filter regex (e.g. "lecture|week")')
    p.add_argument('--types', default='pdf,pptx',
                   help='Comma-separated extensions to keep (default: pdf,pptx)')
    p.add_argument('--output', default='./output', help='Output directory')
    p.add_argument('--browser', default='chrome',
                   choices=['chrome', 'firefox', 'safari', 'edge', 'brave', 'arc'])
    p.add_argument('--token', help='Canvas Access Token (skips browser cookie)')
    p.add_argument('--concurrent', type=int, default=5,
                   help='Max concurrent downloads (default: 5)')
    p.add_argument('--dry-run', action='store_true',
                   help='List files without downloading')
    args = p.parse_args()

    # Load config file if present
    cfg = {}
    cfg_path = Path(args.config)
    if cfg_path.exists():
        with open(cfg_path) as f:
            cfg = yaml.safe_load(f) or {}

    base_url = args.base_url or cfg.get('base_url')
    if not base_url:
        base_url = input('Canvas hostname (e.g. canvas.lms.unimelb.edu.au): ').strip()
    if not base_url.startswith('http'):
        base_url = 'https://' + base_url
    domain = urlparse(base_url).netloc

    # Auth
    token = args.token or cfg.get('token') or os.environ.get('CANVAS_TOKEN')
    cookies = None
    if not token:
        print(f'🔑 Extracting cookies from {args.browser} for {domain} ...')
        cookies = extract_cookies(domain, args.browser)
        print(f'   got {len(cookies)} cookies')

    types = [t.strip().lower().lstrip('.') for t in args.types.split(',') if t.strip()]

    scraper = CanvasScraper(
        base_url=base_url,
        cookies=cookies,
        token=token,
        output_dir=Path(args.output),
    )

    asyncio.run(scraper.run(
        course_filter=args.course or cfg.get('course_filter'),
        module_filter=args.module or cfg.get('module_filter'),
        file_types=types,
        max_concurrent=args.concurrent,
        dry_run=args.dry_run,
    ))


if __name__ == '__main__':
    main()
