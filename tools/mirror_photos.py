#!/usr/bin/env python3
"""Copy the photos WikiWorld's pages show into photos/, so the site no longer depends
on whitescarver.com or the Internet Archive.

    python3 tools/mirror_photos.py                 # fetch from whitescarver.com, then the Internet Archive
    python3 tools/mirror_photos.py --from DIR      # copy from a local backup first
    python3 tools/mirror_photos.py --from DIR --offline   # the backup only
    python3 tools/mirror_photos.py --no-archive    # the live whitescarver.com server only
    python3 tools/mirror_photos.py --check         # report only, change nothing

Only photos a page actually references are kept, never whole albums. A copy lands at
photos/<path on whitescarver.com>, and photos/index.json records

    photos    original URL -> path under photos/
    archived  original URL -> Internet Archive timestamp of the copy used
    missing   original URLs with no copy yet

The old whitescarver.com server still serves /albums/ and /images/ over plain HTTP
while www.whitescarver.com redirects to the Flux landing page, so the live origin is
tried first, with the Internet Archive as the fallback for anything it no longer has.

--from DIR is for the original Gallery files (for example the albums/ folder on Google
Drive, or the eies.org backup): a file is used when its path ends with the URL's path,
e.g. .../061123/S5003654.sized.jpg, or with the original's, .../061123/S5003654.jpg. An
original standing in for a Gallery .thumb or .sized copy is shrunk to that size (150 or
640 pixels) when Pillow is installed, so only small copies are kept. Rebuild the site afterwards with
tools/build_site.py; pages then serve the local copies.
"""
import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site as B  # noqa: E402

ROOT = B.ROOT
PHOTOS = B.PHOTOS
MAGIC = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF")
UA = {"User-Agent": "wikiworld-photo-mirror/1 (+https://github.com/jimscarver/wikiworld)"}
ORIGIN = "http://whitescarver.com"  # the old server still has /albums and /images over HTTP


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


GALLERY_SIZE = re.compile(r"\.(thumb|sized|highlight)(?=\.[^.]+$)")
MAX_EDGE = {"thumb": 150, "highlight": 150, "sized": 640}


def from_backup(index, rel):
    """The backup file for a photo. Gallery's .thumb/.sized copies match their original."""
    for cand in (rel, GALLERY_SIZE.sub("", rel)):
        parts = cand.split("/")
        for n in range(len(parts), 0, -1):
            hit = index.get("/".join(parts[-n:]))
            if hit:
                return hit
    return None


def from_origin(url, rel, timeout=60):
    """Fetch a photo from the still-running whitescarver.com server, or return None.

    The page URLs use www.whitescarver.com, which now redirects to a landing page; the
    files are still served by whitescarver.com itself over HTTP (HTTPS serves a Plesk
    default page). If a .thumb/.sized copy is gone, the original is fetched and shrunk.
    """
    p = urllib.parse.urlsplit(url)
    if p.netloc.lower() not in ("whitescarver.com", "www.whitescarver.com"):
        return None
    path = urllib.parse.quote(urllib.parse.unquote(p.path), safe="/")
    cands = [path]
    base = GALLERY_SIZE.sub("", path)
    if base != path:
        cands.append(base)
    for cand in cands:
        try:
            data = get(ORIGIN + cand + (("?" + p.query) if p.query else ""), timeout=timeout)
        except Exception:
            continue
        if data.startswith(MAGIC):
            got = urllib.parse.unquote(cand.lstrip("/"))
            if got != rel:
                data = shrink(data, rel)
            return data
    return None


def shrink(data, rel):
    """An original stands in for a Gallery .thumb/.sized copy at that copy's size."""
    m = GALLERY_SIZE.search(rel)
    if not m:
        return data
    try:
        import io
        from PIL import Image
    except ImportError:
        return data
    im = Image.open(io.BytesIO(data))
    im.thumbnail((MAX_EDGE[m.group(1)],) * 2)
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=85)
    return out.getvalue()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", type=Path, help="a local backup of the Gallery files")
    ap.add_argument("--check", action="store_true", help="report only")
    ap.add_argument("--offline", action="store_true", help="use --from only; no network")
    ap.add_argument("--no-archive", action="store_true", help="fetch from whitescarver.com only; skip the Internet Archive")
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
            if src.name != Path(rel).name:
                data = shrink(data, rel)
        elif not args.offline:
            data = from_origin(url, rel)
        if data is None and not args.offline and not args.no_archive:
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
