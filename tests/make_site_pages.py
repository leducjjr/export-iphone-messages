"""Build the website's readable copies of the README and the changelog, plus sitemap.xml and robots.txt, and the
archive's own Help page text (HELP_HTML in export_iphone_messages.py, between the <help-html> markers).

Links into GitHub open the GitHub app (and its sign-in screen) on phones, so the website keeps its own
copies: docs/guide.html (the README's user-facing sections) and docs/changes.html (CHANGELOG.md). They are
made from README.md and CHANGELOG.md; never edit them by hand. Run after changing either file:

    python tests/make_site_pages.py            (writes the pages)
    python tests/make_site_pages.py --check    (exit code 1 if anything is out of date or a link is broken;
                                                the smoke test runs this)

Standard library only.
"""
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "export_iphone_messages.py"
DOCS = ROOT / "docs"
REPO = "https://github.com/leducjjr/export-iphone-messages"
SITE = "https://exportiphonemessages.org/"    # the custom domain (docs/CNAME)
SITE_PAGES = ("index.html", "guide.html", "changes.html")   # the pages listed in sitemap.xml
SKIP_SECTIONS = {"Development"}                # README sections for contributors, not users
SKIP_LINES = re.compile(r"^(<img |<br |\*\*Website:\*\*)")
GITHUB_FILES = re.compile(r"^(LICENSE|install\.ps1|install\.sh|export_iphone_messages\.(py|bat|sh))$")


# ---------------------------------------------------------------- versions

def versions():
    """(latest released version, whether there are unreleased changes) from CHANGELOG.md."""
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    m = re.search(r"^## v(\d+\.\d+\.\d+)", text, re.M)
    unreleased = re.search(r"^## Unreleased\s*\n(.*?)(?=^## )", text, re.M | re.S)
    pending = bool(unreleased and re.search(r"^\s*[-*] ", unreleased.group(1), re.M))
    return (m.group(1) if m else ""), pending


# ---------------------------------------------------------------- Markdown

def slug(text, seen):
    """GitHub's heading anchors: lower case, punctuation dropped, spaces to hyphens, -1, -2 for repeats."""
    plain = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    plain = re.sub(r"[`*]", "", plain).strip().lower()
    s = re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")
    n = seen.get(s, 0)
    seen[s] = n + 1
    return s if n == 0 else f"{s}-{n}"


def link_target(url, page):
    """Where a README/CHANGELOG link should go on the website."""
    if url.startswith(("http://", "https://", "mailto:")):
        return url
    path, _, anchor = url.partition("#")
    if not path:                                                       # #section of the README
        return f"#{anchor}" if page in ("guide", "app") else f"guide.html#{anchor}"
    if path == "README.md":
        return (f"#{anchor}" if anchor else "#") if page == "app" else "guide.html" + (f"#{anchor}" if anchor else "")
    web = SITE if page == "app" else ""                                # the archive is offline: use the website
    if path == "CHANGELOG.md":
        return web + "changes.html" + (f"#{anchor}" if anchor else "")
    if path.startswith("docs/"):
        return web + path[5:]
    if GITHUB_FILES.match(path):
        return f"{REPO}/blob/main/{path}"
    return None                                                        # other repo files: no link (text kept)


def inline(text, page):
    keep = []

    def hold(s):
        keep.append(s)
        return f"\x00{len(keep) - 1}\x00"
    t = re.sub(r"`([^`]+)`", lambda m: hold(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text)
    t = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", lambda m: "" if page == "app" else hold(   # no screenshots offline
        f'<img src="{html.escape(link_target(m.group(2), page) or m.group(2))}" alt="{html.escape(m.group(1))}" '
        f'loading="lazy">'), t)

    def a(m):
        label, target = m.group(1), link_target(m.group(2), page)
        if target is None:
            return label
        return hold(f'<a href="{html.escape(target)}">') + label + hold("</a>")
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", a, t)
    t = re.sub(r"<(https?://[^>\s]+)>", lambda m: hold(f'<a href="{html.escape(m.group(1))}">'
                                                       f'{html.escape(m.group(1))}</a>'), t)
    t = html.escape(t, quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], t)


def split_row(line):
    """Table cells, ignoring | inside `code`."""
    cells, cur, code = [], "", False
    for ch in line.strip().strip("|"):
        if ch == "`":
            code = not code
        if ch == "|" and not code:
            cells.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return cells + [cur.strip()]


LIST = re.compile(r"^( *)([-*]|\d+\.) (.*)")


def render_list(items, page):
    """items: [indent, kind, text]. Deeper items nest inside the item before them."""
    out, i = [], 0

    def level(indent):
        nonlocal i
        kind = items[i][1]
        parts = [f"<{kind}>"]
        while i < len(items) and items[i][0] == indent:
            parts.append("<li>" + inline(items[i][2], page))
            i += 1
            if i < len(items) and items[i][0] > indent:
                parts.append(level(items[i][0]))
            parts.append("</li>")
        parts.append(f"</{kind}>")
        return "".join(parts)
    while i < len(items):
        out.append(level(items[i][0]))
    return "\n".join(out)


def markdown(text, page, seen, shift=0):
    """Enough Markdown for this project's README and changelog: headings, paragraphs, nested lists,
    tables, fenced code blocks, rules, bold, italics, code, links and images."""
    lines = text.splitlines()
    out, para, i = [], [], 0

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para), page) + "</p>")
            para.clear()
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            flush()
            lang = line[3:].strip()
            code = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            cls = f' class="lang-{html.escape(lang)}"' if lang else ""
            out.append(f"<pre{cls}><code>{html.escape(chr(10).join(code), quote=False)}</code></pre>")
            continue
        if not line.strip() or SKIP_LINES.match(line):
            flush()
            i += 1
            continue
        m = re.match(r"(#{1,6}) (.*)", line)
        if m:
            flush()
            level = min(len(m.group(1)) + shift, 6)
            out.append(f'<h{level} id="{slug(m.group(2), seen)}">{inline(m.group(2), page)}</h{level}>')
            i += 1
            continue
        if re.match(r"^-{3,}\s*$", line):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if line.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            head, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
            th = "".join(f"<th>{inline(c, page)}</th>" for c in head)
            trs = "".join("<tr>" + "".join(f"<td>{inline(c, page)}</td>" for c in r) + "</tr>" for r in body)
            out.append(f'<div class="tablewrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>')
            continue
        if LIST.match(line):
            flush()
            items = []
            while i < len(lines):
                cur = lines[i]
                lm = LIST.match(cur)
                if lm:
                    items.append([len(lm.group(1)), "ol" if lm.group(2)[0].isdigit() else "ul", lm.group(3)])
                elif cur.startswith("  ") and cur.strip() and items:
                    items[-1][2] += " " + cur.strip()          # continuation of the item above
                elif not cur.strip() and i + 1 < len(lines) and LIST.match(lines[i + 1]):
                    pass                                       # blank line between items
                else:
                    break
                i += 1
            out.append(render_list(items, page))
            continue
        para.append(line.strip())
        i += 1
    flush()
    return "\n".join(out)


def readme_sections():
    """The README without its title, logo and contributor-only sections."""
    text = (ROOT / "README.md").read_text("utf-8")
    text = re.sub(r"\A.*?^# [^\n]*\n", "", text, count=1, flags=re.M | re.S)
    parts = re.split(r"(?m)^(?=## )", text)
    keep = [p for p in parts if not (p.startswith("## ") and p[3:].splitlines()[0].strip() in SKIP_SECTIONS)]
    return "".join(keep)


# ---------------------------------------------------------------- pages

def frame(title, description, here, body):
    current = ' aria-current="page"'           # (no backslashes inside f-string braces: Python 3.9)
    nav = "".join(
        f'<a href="{href}"{current if key == here else ""}>{label}</a>'
        for key, href, label in (("home", "index.html", "Home"), ("guide", "guide.html", "Guide"),
                                 ("changes", "changes.html", "What's new"), ("install", "index.html#install", "Install"),
                                 ("github", REPO, "GitHub")))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} - Export iPhone Messages</title>
<meta name="description" content="{html.escape(description)}">
<link rel="icon" href="images/logo.svg" type="image/svg+xml">
<link rel="stylesheet" href="site.css">
</head>
<body>
<!-- Made by tests/make_site_pages.py from README.md and CHANGELOG.md. Don't edit by hand. -->
<a class="skip" href="#main">Skip to content</a>
<header class="top">
  <div class="wrap">
    <a class="brand" href="index.html"><img src="images/logo.svg" alt="">Export iPhone Messages</a>
    <nav aria-label="Pages">{nav}</nav>
  </div>
</header>
<main id="main" class="doc">
  <div class="wrap">
{body}
  </div>
</main>
<footer>
  <div class="wrap">
    <p>Free under the <a href="{REPO}/blob/main/LICENSE">MIT license</a>, by
      <a href="https://github.com/leducjjr">leducjjr</a>.</p>
    <p>Not affiliated with Apple. iPhone and iMessage are trademarks of Apple Inc.</p>
  </div>
</footer>
</body>
</html>
"""


def pages():
    version, pending = versions()
    since = (' plus the changes listed as Unreleased on <a href="changes.html">What\'s new</a>') if pending else ""
    seen = {}
    guide_body = markdown(readme_sections(), "guide", seen)
    toc = "".join(f'<li><a href="#{a}">{t}</a></li>'
                  for a, t in re.findall(r'<h2 id="([^"]+)">(.*?)</h2>', guide_body))
    guide = (f'<p class="docnote">This is the same text as the project\'s README on GitHub, for version {version}'
             f'{since}. Screenshots use made-up demo data.</p>\n'
             f'<h1>Guide</h1>\n'
             '<input id="helpSearch" type="search" autocomplete="off" spellcheck="false"\n'
             '  placeholder="Search the Guide, for example: messages deleted from my phone" aria-label="Search the Guide">\n'
             '<div id="helpResults" class="helpresults" hidden aria-live="polite"></div>\n'
             f'<nav class="toc" aria-label="Contents"><b>Contents</b><ol>{toc}</ol></nav>\n'
             f'<div id="helpBody">\n{guide_body}\n</div>\n'
             f'<script>{help_search_js()}</script>')
    changes = (ROOT / "CHANGELOG.md").read_text("utf-8")
    changes = re.sub(r"\A# .*\n", "", changes, count=1)
    changes_body = (f'<p class="docnote">Every release, newest first. This is the same text as CHANGELOG.md on '
                    f'GitHub; the newest release is {version}.</p>\n'
                    f"<h1>What's new</h1>\n" + markdown(changes, "changes", {}))
    urls = "".join(f"  <url><loc>{SITE}{'' if p == 'index.html' else p}</loc></url>\n" for p in SITE_PAGES)
    sitemap = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")
    # Search engines may read everything but the notes for developers and the font files.
    hidden = sorted(f"Disallow: /{f.name}\n" for f in DOCS.glob("*.md")) + ["Disallow: /fonts/\n"]
    robots = "User-agent: *\n" + "".join(hidden) + f"\nSitemap: {SITE}sitemap.xml\n"
    return {
        "sitemap.xml": sitemap,
        "robots.txt": robots,
        "guide.html": frame("Guide", "How to install and use Export iPhone Messages: every feature, setup on "
                            "Windows, Mac and Linux, options, evidence and troubleshooting.", "guide", guide),
        "changes.html": frame("What's new", "Every Export iPhone Messages release and what changed.", "changes",
                              changes_body),
    }


def help_search_js():
    """The archive's Help search, copied from export_iphone_messages.py so both stay the same."""
    code = SCRIPT.read_text("utf-8")
    return re.search(r'HELP_SEARCH_JS = r"""\n(.*?)"""', code, re.S).group(1)


def script_with_help():
    """export_iphone_messages.py with HELP_HTML and HELP_VERSION rebuilt from README.md (images left out: the
    archive is offline; links to the changelog and screenshots go to the website)."""
    version, _ = versions()
    body = markdown(readme_sections(), "app", {})
    assert '"""' not in body and not body.endswith("\\"), "README text would break the Python string"
    code = SCRIPT.read_text("utf-8")
    known = re.findall(r"^- \*\*(.+?)\*\*", (ROOT / "CHANGELOG.md").read_text("utf-8"), re.M)
    known = list(dict.fromkeys(known))            # every changelog item this copy already has (Check for updates)
    new = (f'# <help-html> (written by tests/make_site_pages.py from README.md and CHANGELOG.md: don\'t edit by hand)\n'
           f'HELP_VERSION = "{version}"\nKNOWN_CHANGES = {json.dumps(known, ensure_ascii=False)}\n'
           f'HELP_HTML = r"""\n{body}\n"""\n# </help-html>')
    return re.sub(r"# <help-html>.*?# </help-html>", lambda m: new, code, count=1, flags=re.S)


def broken_links(built):
    """Links between the website's pages that point at a page or #anchor that doesn't exist."""
    files = dict(built)
    for name in ("index.html",):
        files[name] = (DOCS / name).read_text("utf-8")
    ids = {name: set(re.findall(r'\bid="([^"]+)"', text)) for name, text in files.items()}
    bad = []
    for name, text in files.items():
        for href in re.findall(r'href="([^"]+)"', text):
            if re.match(r"(https?:|mailto:)", href) or href.endswith(".css") or href.endswith(".svg"):
                continue
            page, _, anchor = href.partition("#")
            page = page or name
            if page not in ids:
                if not (DOCS / page).exists():
                    bad.append(f"{name}: {href}")
                continue
            if anchor and anchor not in ids[page]:
                bad.append(f"{name}: {href}")
        for src in re.findall(r'<img src="([^"]+)"', text):
            if not src.startswith("http") and not (DOCS / src).exists():
                bad.append(f"{name}: image {src}")
    return bad


def main():
    check = "--check" in sys.argv
    built = pages()
    stale = []
    code = script_with_help()
    if code != SCRIPT.read_text("utf-8"):
        if check:
            stale.append("export_iphone_messages.py (Help text)")
        else:
            SCRIPT.write_text(code, "utf-8", newline="\n")
            print("wrote", SCRIPT.relative_to(ROOT), "(Help text)")
    for name, text in built.items():
        path = DOCS / name
        if check:
            if not path.exists() or path.read_text("utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, "utf-8", newline="\n")
            print("wrote", path.relative_to(ROOT))
    bad = broken_links(built)
    if bad:
        print("Broken website links:\n  " + "\n  ".join(bad))
    if stale:
        print("Out of date (run python tests/make_site_pages.py):", ", ".join(stale))
    if bad or stale:
        sys.exit(1)


if __name__ == "__main__":
    main()
