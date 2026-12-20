#!/usr/bin/env python3
"""Import the old WikiWorld wikis into Federated Wiki pages.

    python3 tools/import_wikis.py <wiki-databases.sql.gz>

Reads the `wikiscarver` database from the eies.org capture dump, the
MediaWiki 1.6.7 behind wikiworld.com/wiki (2002-2020; its history includes the
pages carried over from the earlier PhpWiki), and writes pages/<slug>.json (fedWiki `{title, story, journal}`) plus
pages/_meta.json (group, synopsis, legacy titles) for tools/build_site.py.

Every revision becomes journal actions (create / add / edit / remove) dated
with the revision's own time, so a fedWiki client replays the page's history.
Each revision's first action also carries `author` and, when there was one,
`summary` (the edit comment).

The dump itself is NOT part of this repository: it also holds user tables,
password hashes and email addresses. Only page text and authorship come out.
"""
import difflib
import hashlib
import html
import json
import re
import sys
import zlib
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sqldump  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "pages"
CAMEL = re.compile(r"(?<![\w~\[/.#:=-])([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)(?![\w\]])")


# ---------------------------------------------------------------- utilities

def as_slug(title):
    return re.sub(r"[^A-Za-z0-9-]", "", re.sub(r"\s", "-", title)).lower()


def item_id(*parts):
    return hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()[:16]


def b2s(s):
    """latin-1 carrier str -> real text (UTF-8, else Windows-1252)."""
    raw = s.encode("latin-1") if isinstance(s, str) else s
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def mw_title(raw):
    """Stored MediaWiki title -> display title ('EIES_History' -> 'EIES History')."""
    t = unquote(b2s(raw)).replace("_", " ").strip()
    t = re.sub(r"\s+", " ", t)
    return t[:1].upper() + t[1:]


def ms(ts14):
    return int(datetime.strptime(ts14, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp() * 1000)


# ---------------------------------------------------- link + inline helpers

class Linker:
    """Resolves wiki link targets to fedWiki page titles."""

    def __init__(self, titles, redirects, camel_titles):
        self.titles = titles            # set of fedWiki titles that exist
        self.by_slug = {as_slug(t): t for t in titles}
        self.redirects = redirects      # title -> title
        self.camel = camel_titles       # CamelCase word -> fedWiki title

    def resolve(self, target):
        t = target
        for _ in range(5):
            if t in self.redirects:
                t = self.redirects[t]
        if t in self.titles:
            return t
        return self.by_slug.get(as_slug(t))

    def link(self, target, label=None):
        page = self.resolve(target)
        label = (label or "").strip()
        if not page:
            return label or target
        if not label or as_slug(label) == as_slug(page) or as_slug(label) == as_slug(target):
            return f"[[{page}]]"
        if label.lower().startswith(page.lower()) and re.fullmatch(r"[a-z']{1,3}", label[len(page):]):
            return f"[[{page}]]{label[len(page):]}"   # [[War|Wars]] -> [[War]]s
        return f"{label} ([[{page}]])"


def protect(text, patterns):
    """Swap matches of the given regexes for placeholders; return (text, restore)."""
    store = []

    def keep(m):
        store.append(m.group(0))
        return f"\x00{len(store) - 1}\x00"

    for p in patterns:
        text = re.sub(p, keep, text)

    def restore(t):
        for _ in range(3):
            t = re.sub(r"\x00(\d+)\x00", lambda m: store[int(m.group(1))], t)
        return t

    return text, restore


def camel_links(text, linker):
    """Link bare CamelCase words that name an existing page (the PhpWiki habit)."""
    text, restore = protect(text, [r"\[\[[^\]]*\]\]", r"\[https?://[^\]]*\]", r"https?://\S+", r"`[^`]*`", r"<[^>]+>"])

    def repl(m):
        page = linker.camel.get(m.group(1))
        return f"[[{page}]]" if page else m.group(0)

    return restore(CAMEL.sub(repl, text))


# ------------------------------------------------------------ spam filter

SPAM_WORDS = re.compile(r"viagra|cialis|phentermine|adipex|xanax|levitra|tramadol|valium|pharmacy|casino|poker|"
                        r"ringtone|porn|\bsex\b|lolita|hentai|mattress|cigar|replica|payday|mortgage", re.I)


def is_spam(text):
    """A paragraph is spam if it hides links, or pairs spam words with several links."""
    if re.search(r"display:\s*none|overflow:\s*hidden|\[url=|<a\s+href", text, re.I):
        return True   # MediaWiki never rendered raw <a href>: only spam bots wrote it
    links = len(re.findall(r"https?://", text))
    return links >= 2 and bool(SPAM_WORDS.search(text)) and len(plain(re.sub(r"\[?https?://\S+", "", text))) < 40 * links


# ------------------------------------------------------- MediaWiki markup

INTERWIKI = {"wikipedia": "https://en.wikipedia.org/wiki/", "wp": "https://en.wikipedia.org/wiki/",
             "w": "https://en.wikipedia.org/wiki/", "meatball": "http://meatballwiki.org/wiki/",
             "wiktionary": "https://en.wiktionary.org/wiki/"}


def mw_inline(t, linker, cats):
    t = re.sub(r"<nowiki>(.*?)</nowiki>", lambda m: html.escape(m.group(1)), t, flags=re.S)
    for _ in range(3):
        t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"__[A-Z]+__", "", t)

    def wikilink(m):
        inner, suffix = m.group(1), m.group(2) or ""
        target, _, label = inner.partition("|")
        target = target.strip()
        lead_colon = target.startswith(":")
        target = target.lstrip(":")
        prefix, sep, rest = target.partition(":")
        p = prefix.strip().lower()
        if sep and p == "category":
            if not lead_colon:
                cats.append(rest.strip())
                return ""
            return (label or rest) + suffix
        if sep and p in ("image", "file", "media"):
            return f"(image: {rest.split('|')[0].strip()})"
        if sep and p in INTERWIKI:
            return f"[{INTERWIKI[p]}{rest.strip().replace(' ', '_')} {label or rest}]{suffix}"
        if sep and re.fullmatch(r"[a-z]{2,3}(-[a-z]+)?", p):
            return ""  # language link
        if target.startswith("#"):
            return (label or target[1:]) + suffix
        target = target.split("#")[0]
        return linker.link(mw_title(target), (label + suffix) if label else (target + suffix if suffix else None))

    t = re.sub(r"\[\[([^\[\]]+)\]\]([a-z]+)?", wikilink, t)
    t = re.sub(r"\[(https?://[^\s\]]+)\]", r"[\1 \1]", t)
    t = re.sub(r"''''(?!')", "'''", t)
    t = re.sub(r"'''''(.+?)'''''", r"***\1***", t)
    t = re.sub(r"'''(.+?)'''", r"**\1**", t)
    t = re.sub(r"''(.+?)''", r"*\1*", t)
    t = re.sub(r"'{2,}", "", t)   # unbalanced emphasis marks
    # MediaWiki made bare URLs clickable; fedWiki needs them bracketed.
    t, restore = protect(t, [r"\[\[[^\]]*\]\]", r"\[https?://[^\]]*\]", r"<[^>]+>"])
    t = re.sub(r"https?://[^\s<>\[\]\"']+?(?=[.,;:!?)]*(?:\s|$|<))", lambda m: f"[{m.group(0)} {m.group(0)}]", t)
    t = restore(t)
    return camel_links(t, linker)


def mw_table(lines, linker, cats):
    out, row, in_row = ["<table>"], [], False

    def cell(tag, c):
        if "|" in c and not c.lstrip().startswith("[["):
            attr, _, body = c.partition("|")
            if "[[" not in attr and "=" in attr or not attr.strip():
                c = body
        return f"<{tag}>{mw_inline(c.strip(), linker, cats)}</{tag}>"

    for ln in lines[1:]:
        s = ln.strip()
        if s.startswith("|}"):
            break
        if s.startswith("|+"):
            out.append(f"<caption>{mw_inline(s[2:].strip(), linker, cats)}</caption>")
        elif s.startswith("|-"):
            if row:
                out.append("<tr>" + "".join(row) + "</tr>")
            row = []
        elif s.startswith("!"):
            row += [cell("th", c) for c in s[1:].split("!!")]
        elif s.startswith("|"):
            row += [cell("td", c) for c in s[1:].split("||")]
        elif row:
            row[-1] = row[-1][:-5] + "<br>" + mw_inline(s, linker, cats) + row[-1][-5:]
    if row:
        out.append("<tr>" + "".join(row) + "</tr>")
    out.append("</table>")
    return "\n".join(out)


def list_line(prefix, body):
    depth = len(prefix)
    pad = "    " * (depth - 1)
    last = prefix[-1]
    if last == "*":
        return f"{pad}- {body}"
    if last == "#":
        return f"{pad}1. {body}"
    if last == ";":
        term, _, dfn = body.partition(" : ")
        return f"{pad}**{term.strip()}**" + (f" — {dfn.strip()}" if dfn else "")
    return f"{pad}> {body}" if depth == 1 else f"{pad}- {body}"


def mw_items(text, linker):
    """MediaWiki wikitext -> [(type, text)], plus categories."""
    cats = []
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"(?im)^Content-(Transfer-Encoding|Type):.*$", "", text)   # 2006 import debris
    for _ in range(3):
        text = re.sub(r"\{\{[^{}]*\}\}", "", text, flags=re.S)           # templates, incl. multi-line
    pres = []

    def pre(m):
        pres.append(html.unescape(m.group(1)).strip("\n"))
        return f"\n\x01{len(pres) - 1}\x01\n"

    text = re.sub(r"<pre>(.*?)</pre>", pre, text, flags=re.S | re.I)
    items, para, code, lst = [], [], [], []

    def flush():
        if para:
            s = mw_inline(" ".join(x.strip() for x in para), linker, cats).strip()
            if s:
                items.append(("markdown", s))
            para.clear()
        if code:
            block = "\n".join(code).rstrip()
            # MediaWiki formats space-indented lines, and here they are mostly
            # indented discussion comments: keep their links and emphasis as a
            # quote. Only markup-free, prose-free blocks (ascii art, code) stay code.
            if re.search(r"\[\[|''|https?://", block) or any(len(x.split()) > 8 for x in code):
                quoted = ["> " + mw_inline(x.strip(), linker, cats) + "  " for x in code if x.strip()]
                items.append(("markdown", "\n".join(quoted)))
            else:
                items.append(("code", block))
            code.clear()
        if lst:
            items.append(("markdown", "\n".join(lst)))
            lst.clear()

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.fullmatch(r"\x01(\d+)\x01", ln.strip())
        h = re.fullmatch(r"(={1,6})\s*(.+?)\s*\1\s*", ln)
        lm = re.match(r"([*#:;]+)\s*(.*)", ln)
        if m:
            flush(); items.append(("code", pres[int(m.group(1))]))
        elif not ln.strip():
            flush()
        elif h:
            flush()
            level = max(2, min(4, len(h.group(1))))
            s = mw_inline(h.group(2), linker, cats).strip()
            if s:
                items.append(("markdown", "#" * level + " " + s))
        elif ln.strip().startswith("{|"):
            flush()
            j = i
            while j < len(lines) and not lines[j].strip().startswith("|}"):
                j += 1
            items.append(("html", mw_table(lines[i:j + 1], linker, cats)))
            i = j
        elif re.fullmatch(r"-{4,}\s*", ln):
            flush(); items.append(("markdown", "---"))
        elif ln.startswith(" ") and not para and not lst:
            code.append(ln[1:])
        elif lm and not para:
            if code:
                flush()
            lst.append(list_line(lm.group(1), mw_inline(lm.group(2), linker, cats)))
        else:
            if code or lst:
                flush()
            para.append(ln)
        i += 1
    flush()
    if cats:
        items.append(("markdown", "Categories: " + ", ".join(dict.fromkeys(cats))))
    return items


# --------------------------------------------------------- journal builder

def build_page(title, slug, revisions):
    """revisions: [(date_ms, author, summary, [(type, text), ...])] oldest first."""
    story, journal, last_date = [], [], 0
    for n, (date, author, summary, items) in enumerate(revisions):
        date = max(date, last_date + 1)
        meta = {"author": author}
        if summary:
            meta["summary"] = summary
        acts = []
        if n == 0:
            acts.append({"type": "create", "item": {"title": title, "story": []}})
        old = [(x["type"], x["text"]) for x in story]
        ops = difflib.SequenceMatcher(None, old, items, autojunk=False).get_opcodes()
        new_story = []
        for tag, i1, i2, j1, j2 in ops:
            if tag == "equal":
                new_story.extend(story[i1:i2])
                continue
            olds, news = story[i1:i2], items[j1:j2]
            paired = min(len(olds), len(news)) if tag == "replace" else 0
            for k in range(paired):
                it = {"type": news[k][0], "id": olds[k]["id"], "text": news[k][1]}
                acts.append({"type": "edit", "id": it["id"], "item": it})
                new_story.append(it)
            for o in olds[paired:]:
                acts.append({"type": "remove", "id": o["id"]})
            for k, (typ, txt) in enumerate(news[paired:], start=paired):
                it = {"type": typ, "id": item_id(slug, date, j1 + k, txt[:40]), "text": txt}
                act = {"type": "add", "id": it["id"], "item": it}
                if new_story:
                    act["after"] = new_story[-1]["id"]
                acts.append(act)
                new_story.append(it)
        story = new_story
        if not acts:  # no visible change (e.g. a category-only or whitespace edit)
            continue
        for k, a in enumerate(acts):
            a["date"] = date + k
            if k == 0:
                a.update(meta)
        journal.extend(acts)
        last_date = date + len(acts)
    page = {"title": title, "story": story, "journal": journal}
    assert replay(page) == story, f"journal does not replay: {title}"
    return page


def replay(page):
    story = []
    for e in page["journal"]:
        t = e["type"]
        if t == "create":
            story = list(e["item"].get("story", []))
        elif t == "add":
            idx = next((j for j, x in enumerate(story) if x["id"] == e.get("after")), -1)
            story.insert(idx + 1 if "after" in e else 0, e["item"])
        elif t == "edit":
            story = [e["item"] if x["id"] == e["id"] else x for x in story]
        elif t == "remove":
            story = [x for x in story if x["id"] != e["id"]]
    return story


def plain(md):
    s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", md)
    s = re.sub(r"\[https?://\S+ ([^\]]+)\]", r"\1", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[*_`>#]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def synopsis(story):
    for it in story:
        if it["type"] == "markdown" and not it["text"].startswith(("#", "Categories:", "---")):
            s = plain(it["text"])
            if len(s) > 20:
                return s if len(s) <= 180 else s[:180].rsplit(" ", 1)[0] + "…"
    return ""


# ------------------------------------------------------------------- main

def main(dump):
    mw = sqldump.load(dump, {"page", "revision", "text"})["wikiscarver"]

    # MediaWiki: pages in the main and talk namespaces, merged by display title.
    texts = {t["old_id"]: t for t in mw["text"]}
    revs_by_page = defaultdict(list)
    for r in mw["revision"]:
        revs_by_page[r["rev_page"]].append(r)
    groups = defaultdict(list)     # display title -> [page rows]
    redirects = {}
    legacy = defaultdict(set)      # display title -> stored titles (for old URLs)
    for p in mw["page"]:
        ns = int(p["page_namespace"])
        if ns not in (0, 1):
            continue
        title = mw_title(p["page_title"])
        if ns == 1:
            title = "Talk:" + title
        groups[as_slug(title)].append((title, p))

    def mw_text(r):
        t = texts.get(r["rev_text_id"])
        if not t:
            return ""
        raw = t["old_text"].encode("latin-1")
        flags = (t.get("old_flags") or "").split(",")
        if "gzip" in flags:
            raw = zlib.decompress(raw, -15)
        return b2s(raw)

    mw_revs = {}
    for _slug, members in groups.items():
        # Pages whose titles differ only by case or space/underscore share one
        # fedWiki slug: merge their histories under the most recently edited title.
        rows = [p for _, p in members]
        revs = sorted((r for p in rows for r in revs_by_page[p["page_id"]]), key=lambda r: (r["rev_timestamp"], int(r["rev_id"])))
        newest = max(members, key=lambda tp: max((r["rev_timestamp"] for r in revs_by_page[tp[1]["page_id"]]), default=""))
        title = newest[0]
        for t, p in members:
            legacy[title].add(("Talk:" if int(p["page_namespace"]) == 1 else "") + b2s(p["page_title"]))
            if t != title:
                redirects[t] = title
        latest = revs[-1] if revs else None
        body = mw_text(latest) if latest else ""
        m = re.match(r"\s*#REDIRECT\s*\[\[([^\]|#]+)", body, re.I)
        if m:
            redirects[title] = mw_title(m.group(1))
            continue
        mw_revs[title] = revs

    titles = set(mw_revs)
    camel = {t: t for t in mw_revs if CAMEL.fullmatch(t)}
    linker = Linker(titles, redirects, camel)

    PAGES.mkdir(exist_ok=True)
    for old in PAGES.glob("*.json"):
        old.unlink()
    meta, slugs = {}, {}

    def emit(title, page, group, legacy_titles):
        slug = as_slug(title)
        if slug in slugs:
            raise SystemExit(f"slug clash: {title!r} vs {slugs[slug]!r}")
        slugs[slug] = title
        (PAGES / f"{slug}.json").write_text(json.dumps(page, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        meta[slug] = {"title": title, "group": group, "synopsis": synopsis(page["story"]),
                      "date": page["journal"][-1]["date"] if page["journal"] else 0,
                      "revisions": sum(1 for e in page["journal"] if "author" in e),
                      "legacy": sorted(legacy_titles)}

    histories = {title: [(ms(r["rev_timestamp"]), b2s(r.get("rev_user_text") or "") or "anonymous",
                          b2s(r.get("rev_comment") or ""), mw_items(mw_text(r), linker)) for r in revs]
                 for title, revs in mw_revs.items()}
    # Learn the domains spam paragraphs link to, then drop every paragraph that
    # links to one of them, in every revision, so spam is in neither story nor journal.
    domain = lambda host: ".".join(host.lower().rstrip(".").split(".")[-2:])   # spam rotates subdomains
    links_in = lambda t: {domain(d) for d in re.findall(r"https?://([\w.-]+)", t)}
    registered = lambda a: not re.fullmatch(r"[\d.]+", a)
    used_by_editors = {d for h in histories.values() for _, a, _, items in h if registered(a)
                       for _, t in items if not is_spam(t) for d in links_in(t)}
    spam_domains = {d for h in histories.values() for _, _, _, items in h for _, t in items if is_spam(t)
                    for d in links_in(t)} - used_by_editors

    def clean(items):
        return [(typ, t) for typ, t in items if not is_spam(t)
                and not any(domain(d) in spam_domains for d in re.findall(r"https?://([\w.-]+)", t))]

    skipped = []
    for title in sorted(histories):
        slug = as_slug(title)
        history = [(d, a, c, clean(items)) for d, a, c, items in histories[title]]
        final = [x for x in history[-1][3] if not x[1].startswith(("Categories:", "---"))] if history else []
        if not final or (all(x[1].startswith("#") for x in final) and not registered(history[-1][1])):
            skipped.append(title)   # empty now, or nothing left once spam is removed
            continue
        emit(title, build_page(title, slug, history), "Talk" if title.startswith("Talk:") else "WikiWorld",
             legacy[title] | {k for k, v in redirects.items() if v == title})

    (PAGES / "_meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    by_group = defaultdict(int)
    for m in meta.values():
        by_group[m["group"]] += 1
    print(f"wrote {len(meta)} pages: {dict(by_group)}; {len(redirects)} redirects folded into link targets")
    print(f"skipped {len(skipped)} empty or spam-only pages: {skipped}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
