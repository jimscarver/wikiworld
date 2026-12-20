#!/usr/bin/env python3
"""Build the static WikiWorld Federated Wiki from pages/*.json.

    python3 -m pip install --target .wiki-libs markdown
    PYTHONPATH=.wiki-libs python3 tools/build_site.py

Inputs
  pages/<slug>.json      fedWiki pages (from tools/import_wikis.py, or edited by hand)
  pages/_meta.json       group, synopsis and old MediaWiki titles per page

Outputs (all at the site root, which is what fedWiki clients expect)
  /<slug>.json           the page itself
  /system/sitemap.json   the whole site, for fedWiki and quantum-os room import
  /view/<slug>/          the page as plain HTML;  /view/ lists every page
  /wiki/render/<slug>.html, /wiki/nav.json, /wiki/search.json   for the reader (/index.html)
  /wiki/legacy.json      old MediaWiki title -> slug, used by /404.html so links
                         to wikiworld.com/wiki/index.php/<Title> still arrive
"""
import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

try:
    import markdown
except ImportError:
    sys.exit(__doc__)

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "pages"
SITE = "https://wikiworld.com"
REPO = "https://github.com/jimscarver/wikiworld"
WELCOME = "welcome-visitors"


def as_slug(title):
    return re.sub(r"[^A-Za-z0-9-]", "", re.sub(r"\s", "-", title)).lower()


def plain(md):
    s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", md)
    s = re.sub(r"\[https?://\S+ ([^\]]+)\]", r"\1", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[*_`>#|]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def welcome_page(count, oldest, newest):
    text = [
        "## WikiWorld",
        "WikiWorld was a public wiki at wikiworld.com, run by Jim Whitescarver and friends from 2002 to 2020: "
        "discussions of economics, law, religion, science, governance and the future, written by "
        "KenSchry, StarPilot, [[JimScarver]], [[BillScarver]] and many others.",
        f"This is the wiki restored as a static [http://fed.wiki.org Federated Wiki]: {count} pages, "
        f"each with its full edit history ({oldest}–{newest}) kept as the page's fedWiki journal, "
        "so any fedWiki client can replay how a page grew.",
        "Start at the old front page, [[HomePage]], or browse [all pages](/view/).",
        "## What changed in the move",
        "- Spam that bots added over the years has been removed from every page and its history.\n"
        "- CamelCase words that name a page are links again, as they were in the original PhpWiki.\n"
        "- Pages that were empty, or held nothing but spam, were left out.\n"
        "- Old links to `wikiworld.com/wiki/index.php/<Page>` still find their page.",
        f"The pages are ordinary fedWiki JSON. Import the whole site into a quantum-os room with "
        f"`/wiki import-site {SITE}/system/sitemap.json`, or fork pages into your own fedWiki. "
        f"The source and the import tools are at [{REPO} github.com/jimscarver/wikiworld].",
    ]
    story = [{"type": "markdown", "id": f"w{i:02d}" + "0" * 13, "text": t} for i, t in enumerate(text)]
    date = 1797724800000  # 2026-12-20
    journal = [{"type": "create", "item": {"title": "Welcome Visitors", "story": []}, "date": date}]
    for i, it in enumerate(story):
        a = {"type": "add", "id": it["id"], "item": it, "date": date + i + 1}
        if i:
            a["after"] = story[i - 1]["id"]
        journal.append(a)
    return {"title": "Welcome Visitors", "story": story, "journal": journal}


def render_story(page, title_to_slug):
    md = markdown.Markdown(extensions=["extra", "sane_lists"])

    def internal(m):
        title = m.group(1).strip()
        slug = title_to_slug.get(title) or (as_slug(title) if as_slug(title) in title_to_slug.values() else None)
        if slug:
            return f'<a class="internal" href="#/{slug}" data-slug="{slug}">{html.escape(title)}</a>'
        return f'<span class="missing">{html.escape(title)}</span>'

    def external(m):
        return f'<a href="{html.escape(m.group(1))}" target="_blank" rel="noopener nofollow">{html.escape(m.group(2))}</a>'

    def links(text):
        text = re.sub(r"\[\[([^\]]+)\]\]", internal, text)
        return re.sub(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", external, text)

    out = []
    for item in page["story"]:
        typ, text = item.get("type"), item.get("text", "")
        if typ == "code":
            out.append(f"<pre><code>{html.escape(text)}</code></pre>")
        elif typ == "html":
            safe = re.sub(r"<\s*(script|style|iframe|object|embed)\b.*?(</\s*\1\s*>|$)", "", text, flags=re.S | re.I)
            safe = re.sub(r"\son\w+\s*=", " data-x=", safe, flags=re.I)
            out.append(f'<div class="html-item">{links(safe)}</div>')
        else:
            md.reset()
            body = md.convert(links(text))
            body = re.sub(r"<\s*(script|style|iframe|object|embed)\b.*?(</\s*\1\s*>|$)", "", body, flags=re.S | re.I)
            body = re.sub(r"\son\w+\s*=", " data-x=", body, flags=re.I)
            out.append(body)
    return "\n".join(out)


def shell(title, description, canonical, body, json_url=""):
    alt = f'<link rel="alternate" type="application/json" href="{html.escape(json_url)}" title="fedWiki JSON">' if json_url else ""
    return f"""<!DOCTYPE html>
<html lang="en-US">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>{html.escape(title)} — WikiWorld</title>
    <meta name="description" content="{html.escape(description)}" />
    <link rel="canonical" href="{html.escape(canonical)}" />
    {alt}
    <link rel="stylesheet" href="/assets/wiki.css" />
  </head>
  <body>
    <header class="top">
      <a class="brand" href="/">Wiki<span>World</span></a>
      <nav class="top-links" aria-label="Site">
        <a href="/view/">All pages</a>
        <a href="/#/homepage">HomePage</a>
        <a href="/">Interactive reader</a>
      </nav>
    </header>
    <main>
      <p class="eyebrow">Federated Wiki</p>
      <h1>{html.escape(title)}</h1>
      {body}
    </main>
  </body>
</html>
"""


def history_line(page):
    authors, first, last = [], None, None
    for e in page["journal"]:
        if "author" in e:
            if e["author"] not in authors:
                authors.append(e["author"])
            first = first or e["date"]
            last = e["date"]
    if not authors:
        return ""
    year = lambda ms: str(1970 + int(ms // 31556952000))
    named = [a for a in authors if not re.fullmatch(r"[\d.]+", a)]
    anon = len(authors) - len(named)
    who = ", ".join(named[:8]) + (f" and {len(named) - 8} more" if len(named) > 8 else "")
    if anon:
        who += (" and " if who else "") + f"{anon} anonymous editor{'s' if anon > 1 else ''}"
    span = year(first) if year(first) == year(last) else f"{year(first)}–{year(last)}"
    revs = sum(1 for e in page["journal"] if "author" in e)
    return f"{revs} revision{'s' if revs > 1 else ''}, {span}, by {html.escape(who)}."


def main():
    meta = json.loads((PAGES / "_meta.json").read_text(encoding="utf-8"))
    pages = {}
    for slug in meta:
        pages[slug] = json.loads((PAGES / f"{slug}.json").read_text(encoding="utf-8"))
    dates = [e["date"] for p in pages.values() for e in p["journal"] if "author" in e]
    year = lambda ms: 1970 + int(ms // 31556952000)
    pages[WELCOME] = welcome_page(len(pages), year(min(dates)), year(max(dates)))
    meta[WELCOME] = {"title": "Welcome Visitors", "group": "Start here", "synopsis": "WikiWorld (2002–2020), restored as a Federated Wiki.", "legacy": []}

    title_to_slug = {p["title"]: s for s, p in pages.items()}
    assert len(title_to_slug) == len(pages), "duplicate titles"

    for d in ("view", "wiki/render", "system", "assets"):
        shutil.rmtree(ROOT / d, ignore_errors=True) if d in ("view", "wiki/render") else None
        (ROOT / d).mkdir(parents=True, exist_ok=True)
    for old in ROOT.glob("*.json"):
        old.unlink()

    sitemap, search, legacy = [], [], {}
    for slug, page in sorted(pages.items(), key=lambda kv: kv[1]["title"].lower()):
        m = meta[slug]
        raw = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
        (ROOT / f"{slug}.json").write_text(raw + "\n", encoding="utf-8")
        story_html = render_story(page, title_to_slug)
        hist = history_line(page)
        reader_html = story_html + (f'\n<p class="history">{hist}</p>' if hist else "")
        (ROOT / "wiki/render" / f"{slug}.html").write_text(reader_html, encoding="utf-8")
        static = re.sub(r'href="#/([^"]+)"', r'href="/view/\1/"', story_html)
        foot = (f'<footer class="page-foot"><p>{hist}</p>' if hist else '<footer class="page-foot">') + (
            f'<p class="meta"><a href="/{slug}.json">Page JSON</a> · <a href="/#/{slug}">Interactive reader</a> · '
            f'<a href="{REPO}/issues/new?title={quote("Wiki: " + page["title"], safe="")}">Report an issue</a></p></footer>')
        (ROOT / "view" / slug).mkdir(parents=True, exist_ok=True)
        (ROOT / "view" / slug / "index.html").write_text(
            shell(page["title"], m.get("synopsis", ""), f"{SITE}/view/{slug}/", f'<article class="article">{static}</article>{foot}',
                  f"{SITE}/{slug}.json"), encoding="utf-8")
        links = {}
        for it in page["story"]:
            for t in re.findall(r"\[\[([^\]]+)\]\]", it.get("text", "")):
                if t in title_to_slug:
                    links.setdefault(title_to_slug[t], it["id"])
        date = page["journal"][-1]["date"]
        sitemap.append({"slug": slug, "title": page["title"], "date": date, "synopsis": m.get("synopsis", ""), "links": links})
        text = " ".join(plain(it.get("text", "")) for it in page["story"])
        search.append({"slug": slug, "title": page["title"], "synopsis": m.get("synopsis", ""), "group": m["group"], "text": text[:3000]})
        for t in m.get("legacy", []):
            legacy[t] = slug

    # Reader navigation: a short list; search and /view/ reach everything else.
    most_revised = sorted((s for s in meta if s != WELCOME and meta[s]["group"] == "WikiWorld"),
                          key=lambda s: -meta[s].get("revisions", 0))[:30]
    nav = {"groups": [{"title": "Start here", "slugs": [WELCOME, "homepage"]},
                      {"title": "Most edited", "slugs": sorted(most_revised, key=lambda s: pages[s]["title"].lower())}]}

    (ROOT / "system" / "sitemap.json").write_text(json.dumps(sitemap, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    (ROOT / "wiki" / "search.json").write_text(json.dumps(search, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    (ROOT / "wiki" / "nav.json").write_text(json.dumps(nav, indent=1) + "\n", encoding="utf-8")
    (ROOT / "wiki" / "legacy.json").write_text(json.dumps(legacy, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    groups = {}
    for e in sitemap:
        groups.setdefault(meta[e["slug"]]["group"], []).append(e)
    order = ["Start here", "WikiWorld", "Talk"]
    chunks = []
    for g in sorted(groups, key=lambda g: order.index(g) if g in order else 9):
        chunks.append(f'<section><h2>{html.escape(g)} ({len(groups[g])})</h2><ul class="index">')
        for e in groups[g]:
            chunks.append(f'<li><a href="/view/{e["slug"]}/">{html.escape(e["title"])}</a><span>{html.escape(e["synopsis"])}</span></li>')
        chunks.append("</ul></section>")
    lede = ('<p class="lede">Every page of WikiWorld, as ordinary Federated Wiki JSON. '
            'The whole site is at <a href="/system/sitemap.json">system/sitemap.json</a>.</p>')
    (ROOT / "view" / "index.html").write_text(shell("All Pages", "Every page in WikiWorld.", f"{SITE}/view/", lede + "".join(chunks)), encoding="utf-8")
    print(f"built {len(sitemap)} pages")


if __name__ == "__main__":
    main()
