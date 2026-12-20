# WikiWorld

[WikiWorld](https://wikiworld.com) was a public wiki run by Jim Whitescarver and
friends from 2002 to 2020. This repository restores it as a static
[Federated Wiki](http://fed.wiki.org), served by GitHub Pages.

- **1,038 pages** from the MediaWiki at `wikiworld.com/wiki` (2002–2020), plus a
  new *Welcome Visitors* page.
- **Full history:** every MediaWiki revision is replayed as fedWiki journal
  actions (`create` / `add` / `edit` / `remove`) dated with the revision's time.
  The first action of each revision also carries `author` and, when there was
  one, `summary` (the edit comment).
- **Plain fedWiki JSON** at the site root: `/<slug>.json` and
  `/system/sitemap.json`, so any fedWiki client, or a quantum-os room
  (`/wiki import-site https://wikiworld.com/system/sitemap.json`), can read it.
- **Old links work:** `wikiworld.com/wiki/index.php/<Title>`, `/wiki/<Title>`
  and `?title=<Title>` are sent to the same page by `404.html`.

## Layout

| Path | What |
|---|---|
| `pages/<slug>.json` | the page set of record (indented, easy to diff) |
| `pages/_meta.json` | group, synopsis, revision count and old MediaWiki titles per page |
| `<slug>.json`, `system/sitemap.json` | the published fedWiki pages (built) |
| `index.html` | the interactive reader (`/#/<slug>`) |
| `view/<slug>/` | each page as plain HTML; `view/` lists all pages (built) |
| `wiki/render/`, `wiki/nav.json`, `wiki/search.json`, `wiki/legacy.json` | reader data (built) |
| `tools/import_wikis.py` | MediaWiki dump → `pages/` |
| `tools/build_site.py` | `pages/` → the site |
| `photos/`, `tools/mirror_photos.py` | copies of the photos pages show (see below) |

## Rebuild the site

    python3 -m pip install --target .wiki-libs markdown
    PYTHONPATH=.wiki-libs python3 tools/build_site.py

Edit a page by changing `pages/<slug>.json` (or exporting it from a fedWiki or
quantum-os room into that file), then rebuild and commit.

## Re-import from the dump

    python3 tools/import_wikis.py wiki-databases-corrected.sql.gz

The dump comes from the encrypted 2026-11-15 eies.org capture; it is **not** in
this repository because it also holds user tables, password hashes and email
addresses. Only page text and edit authorship come out of it. Re-importing
overwrites `pages/`, so any hand edits there are lost.

What the import does to the content:

- Pages whose titles differ only by case, or by space versus underscore
  (leftovers of a 2006 import), are merged into one page with a combined history.
- Redirect pages become link targets, not pages.
- Spam is removed from every revision, so it appears in neither the page nor its
  journal. That means paragraphs with hidden links or raw `<a href>` tags,
  link-farm paragraphs, and anything linking to a domain only spammers used.
  Pages left empty, or holding nothing but spam, are skipped.
- CamelCase words that name an existing page become links again, as they were in
  the original PhpWiki the content came from.
- Main and talk pages are kept; user, template and MediaWiki system pages are not.

## Photos

WikiWorld's pages showed photos from Jim's Gallery at whitescarver.com. `www.whitescarver.com`
now redirects to a landing page, but the old server still serves `/albums/` and `/images/`
over plain HTTP at `whitescarver.com`, so the mirror tool fetches referenced photos from
there first and falls back to a local backup or the Internet Archive for anything it no
longer has. The build shows them as pictures: from `photos/` when a copy is kept there,
otherwise from the Internet Archive's copy. Links into the old Gallery go to the archived
album, and the generated [Gallery](https://wikiworld.com/view/gallery/) page collects every
photo by album with the pages that use it. Only photos a page references are kept.

    python3 tools/mirror_photos.py                # copy from whitescarver.com, then the Internet Archive
    python3 tools/mirror_photos.py --from albums/ # copy from a local backup of the Gallery
    python3 tools/mirror_photos.py --no-archive   # whitescarver.com only
    PYTHONPATH=.wiki-libs python3 tools/build_site.py

`photos/index.json` lists what is copied, what the archive has, and what is still missing.
The **Mirror photos** workflow runs the first command on GitHub and commits the copies.
