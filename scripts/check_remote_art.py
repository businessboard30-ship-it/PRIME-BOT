#!/usr/bin/env python3
"""Check that every bundled card image also exists on the art host (Cloudinary) before deleting the local copies.

    python scripts/check_remote_art.py                 # uses ART_BASE_URL (same default as modules/remote_art.py)
    python scripts/check_remote_art.py --base-url https://res.cloudinary.com/<cloud>/image/upload/prime-bot

Prints one line per file and a summary. Exit code 0 only when every file is on the host, so it is safe to delete the local
copies of exactly the files it reports as OK. Needs internet access to the art host (run it on your own computer).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from modules.remote_art import ART_BASE_URL  # noqa: E402

# (folder on the host, directory to scan, filename prefix). Mirrors the resolve_art() calls in modules/.
SOURCES = [
    ("tier", ROOT, "tier"),
    ("clan", ROOT, "clan_"),
    ("godhood", ROOT, "godhood_"),
    ("welcome", ROOT, "welcome_bg_"),
    ("welcome", os.path.join(ROOT, "assets", "images"), "welcome_bg_"),
]


def local_art(sources=None):
    """[(folder, filename)] for every bundled card image still in the repo (no duplicates)."""
    seen, out = set(), []
    for folder, directory, prefix in sources or SOURCES:
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if name.startswith(prefix) and name.lower().endswith(".png") and (folder, name) not in seen:
                seen.add((folder, name))
                out.append((folder, name))
    return out


def exists(url: str, timeout: float = 20.0, opener=urllib.request.urlopen) -> bool:
    """True when the host serves the file. HEAD first, then a 1-byte GET in case HEAD is not allowed."""
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        try:
            req = urllib.request.Request(url, method=method, headers=headers)
            with opener(req, timeout=timeout) as resp:
                if getattr(resp, "status", 200) in (200, 206):
                    return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
        except Exception:
            pass
    return False


def check(base_url: str, items, opener=urllib.request.urlopen, workers: int = 8):
    base = base_url.rstrip("/")
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(exists, f"{base}/{folder}/{name}", 20.0, opener): (folder, name) for folder, name in items}
        return {futs[f]: f.result() for f in cf.as_completed(futs)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base-url", default=ART_BASE_URL)
    ap.add_argument("--github", action="store_true", help="also print GitHub Actions annotations (used by the workflow)")
    args = ap.parse_args(argv)
    items = local_art()
    if not items:
        print("No bundled card images found in the repo; nothing to check.")
        return 0
    print(f"Checking {len(items)} files against {args.base_url}\n")
    results = check(args.base_url, items)
    missing = []
    for key in sorted(results):
        ok = results[key]
        print(("OK       " if ok else "MISSING  ") + "/".join(key))
        if not ok:
            missing.append(key)
    print(f"\n{len(items) - len(missing)} of {len(items)} are on the host.")
    if args.github:
        print(f"::notice title=Art check::{len(items) - len(missing)} of {len(items)} card images are on {args.base_url}")
        for folder, name in missing:
            print(f"::error title=Art missing on host::{folder}/{name}")
        for folder, name in sorted(k for k, v in results.items() if v):
            print(f"::notice title=Art hosted::{folder}/{name}")
    if missing:
        print(f"{len(missing)} are MISSING. Upload these to the host (same folder + file name) before deleting the local copies:")
        for folder, name in missing:
            print(f"  {folder}/{name}")
        return 1
    print("Everything is hosted. The local copies can be removed safely.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
