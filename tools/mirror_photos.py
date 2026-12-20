#!/usr/bin/env python3
"""Copy the photos WikiWorld's pages show into photos/, so the site no longer depends
on whitescarver.com (gone) or the Internet Archive.

    python3 tools/mirror_photos.py                 # fetch from the Internet Archive
    python3 tools/mirror_photos.py --from DIR      # copy from a local backup first
    python3 tools/mirror_photos.py --check         # report only, change nothing

Only photos a page actually references are kept, never whole albums. A copy lands at
photos/<path on whitescarver.com>, and photos/index.json records

    photos    original URL -> path under photos/
    archived  original URL -> Internet Archive timestamp of the copy used
    missing   original URLs with no copy yet

--from DIR is for the original Gallery files (for example the albums/ directory of the
eies.org backup): a file is used when its path ends with the URL's path after the
album root, e.g. .../albums/061123/S5003654.sized.jpg. Rebuild the site afterwards with
tools/build_site.py; pages then serve the local copies.
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site as B  # noqa: E402

ROOT = B.ROOT
PHOTOS = B.PHOTOS
MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8")
UA = {"User-Agent": "wikiworld-photo-mirror/1 (+https://github.com/jimscarver/wikiworld)"}


def referenced():
    urls = []
    for f in sorted((ROOT / "pages").glob("*.json")):
        if f.name == "_meta.json":
            continue
        for u in B.old_photos(json.loads(f.read_text(encoding="utf-8"))):
            if u not in urls:
                urls.append(u)
    return urls


def local_path(url):
    return urllib.parse.unquote(urllib.parse.urlsplit(url).path.lstrip("/"))


def get(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def archived_stamp(url):
    q = urllib.parse.quote(url.split("://", 1)[1], safe="")
    for _ in range(3):
        try:
            d = json.loads(get(f"https://archive.org/wayback/available?timeout=30&url={q}"))
            if "error" not in d:
                c = d.get("archived_snapshots", {}).get("closest") or {}
                return c.get("timestamp", "") if c.get("available") else ""
        except Exception:
            pass
        time.sleep(3)
    return None  # unknown: try again next run


def from_backup(index, rel):
    parts = rel.split("/")
    for n in range(len(parts) - 1, 0, -1):
        hit = index.get("/".join(parts[-n:]))
        if hit:
            return hit
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", type=Path, help="a local backup of the Gallery files")
    ap.add_argument("--check", action="store_true", help="report only")
    args = ap.parse_args()

    f = PHOTOS / "index.json"
    man = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    man.setdefault("photos", {}); man.setdefault("archived", {})
    urls = referenced()

    backup = {}
    if args.source:
        for p in args.source.rglob("*"):
            if p.is_file():
                rel = p.relative_to(args.source).as_posix()
                for n in range(1, rel.count("/") + 2):
                    backup.setdefault("/".join(rel.split("/")[-n:]), p)

    got = 0
    for url in urls:
        rel = local_path(url)
        dest = PHOTOS / rel
        if man["photos"].get(url) and dest.exists():
            continue
        data = None
        src = from_backup(backup, rel) if backup else None
        if src:
            data = src.read_bytes()
        else:
            stamp = man["archived"].get(url)
            if stamp is None or stamp == "":
                stamp = archived_stamp(url)
                if stamp is not None:
                    man["archived"][url] = stamp
            if stamp and not args.check:
                try:
                    data = get(f"https://web.archive.org/web/{stamp}id_/{url}", timeout=120)
                except Exception as e:
                    print(f"  failed {url}: {e}", file=sys.stderr)
        if data and data.startswith(MAGIC) and not args.check:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            man["photos"][url] = rel
            got += 1
            print(f"  copied {rel}")

    man["missing"] = [u for u in urls if u not in man["photos"]]
    man["photos"] = {u: man["photos"][u] for u in urls if u in man["photos"]}
    man["archived"] = {u: s for u, s in man["archived"].items() if u in urls}
    if not args.check:
        PHOTOS.mkdir(exist_ok=True)
        f.write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(urls)} photos referenced: {len(man['photos'])} copied ({got} new), "
          f"{sum(1 for u in man['missing'] if man['archived'].get(u))} more in the archive, "
          f"{sum(1 for u in man['missing'] if not man['archived'].get(u))} with no copy found")


if __name__ == "__main__":
    main()
