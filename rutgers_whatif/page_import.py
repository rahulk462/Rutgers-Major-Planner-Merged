"""Import Degree Navigator pages that the student captured in their own browser.

The hosted site can't log in to Degree Navigator for anyone (that would mean handling their NetID,
password and Duo). Instead the student logs in to Degree Navigator themselves, and the "Send to
Rutgers Major Planner" browser extension or bookmarklet hands the page they are looking at to the
planner tab. Saved pages (File > Save Page As) can be uploaded too. The page's HTML goes through the
same parser as the scraper (:mod:`dn_parse`), so a captured page and a scraped page give the same
record.

On the hosted site and GitHub Pages this runs in the visitor's browser (Pyodide); the HTML never
reaches a server. Each captured page is kept under ``data/raw/browser/`` (one file per page address,
so sending a page again replaces it), and every import re-parses all kept pages: send your audit,
then your course history, and the record holds both.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse

from . import config, dn_parse, storage

MAX_PAGES = 30                  # kept pages; more than any one student needs
MAX_PAGE_BYTES = 8_000_000      # one page's HTML after cleanup
SOURCE = "degree_navigator"

# Markup the parser never needs. Dropping it keeps the saved copy small and leaves out page scripts and
# ASP.NET hidden fields (view state, request tokens).
_STRIP = [
    re.compile(r"<script\b[^>]*>.*?</script\s*>", re.I | re.S),
    re.compile(r"<style\b[^>]*>.*?</style\s*>", re.I | re.S),
    re.compile(r"<noscript\b[^>]*>.*?</noscript\s*>", re.I | re.S),
    re.compile(r"<input\b[^>]*\btype\s*=\s*[\"']?hidden[^>]*>", re.I),
    re.compile(r"<link\b[^>]*>", re.I),
]


def browser_dir():
    return config.RAW_DIR / "browser"


def clean_html(html: str) -> str:
    for rx in _STRIP:
        html = rx.sub("", html)
    return html


def _page_key(url: str, html: str) -> str:
    """Same page address -> same file, so re-sending a page replaces it. No address: key by content."""
    u = urlparse(url or "")
    if u.scheme in ("http", "https") and u.netloc:
        basis = f"{u.netloc.lower()}{u.path}?{u.query}"
    else:
        basis = "upload:" + hashlib.sha1(html.encode("utf-8", "replace")).hexdigest()
    return hashlib.sha1(basis.encode()).hexdigest()[:16]


def _safe_url(url: str) -> str:
    """One line, no comment terminator: it goes into an HTML comment at the top of the saved file."""
    return re.sub(r"\s+", " ", str(url or "")).replace("--", "-")[:300]


def validate(pages) -> list[dict]:
    if not isinstance(pages, list) or not pages:
        raise ValueError("no pages to import")
    out = []
    for p in pages[:MAX_PAGES]:
        if not isinstance(p, dict) or not isinstance(p.get("html"), str) or not p["html"].strip():
            raise ValueError("each page needs its HTML")
        html = clean_html(p["html"])
        if len(html.encode("utf-8", "replace")) > MAX_PAGE_BYTES:
            raise ValueError("that page is too large to be a Degree Navigator page")
        out.append({"url": str(p.get("url") or ""), "title": str(p.get("title") or "")[:200], "html": html})
    return out


def parse_pages(pages: list[dict]) -> dict:
    """Parse pages without saving: what the planner would read from them."""
    courses, reqs, per_page = [], [], []
    selectors = dn_parse.load_selectors(config.DATA_DIR / "dn_selectors.json")
    for p in pages:
        r = dn_parse.parse_html(p["html"], source=p.get("title") or p.get("url") or "page", selectors=selectors)
        courses += r["courses"]
        reqs += r["requirements"]
        per_page.append({"url": p.get("url", ""), "title": p.get("title", ""), "program": r["program"],
                         "courses": len(r["courses"]), "requirements": len(r["requirements"])})
    return {"courses": dn_parse.dedupe_courses(courses), "requirements": reqs, "pages": per_page}


def kept_pages() -> list[dict]:
    d = browser_dir()
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.html"), key=lambda f: f.stat().st_mtime):
        text = f.read_text(errors="replace")
        m = re.match(r"<!-- source: (.*?) \| title: (.*?) -->\n", text)
        out.append({"file": f.name, "url": m.group(1) if m else "", "title": m.group(2) if m else "",
                    "html": text[m.end():] if m else text})
    return out


def clear(record: bool = False) -> int:
    """Forget captured pages; with ``record``, also the classes loaded from Degree Navigator (not yours)."""
    import json

    d = browser_dir()
    n = 0
    if d.exists():
        for f in d.glob("*.html"):
            f.unlink()
            n += 1
    if record and config.AUDIT_JSON.exists():
        try:
            src = json.loads(config.AUDIT_JSON.read_text()).get("source")
        except ValueError:
            src = None
        if src == SOURCE:
            config.AUDIT_JSON.unlink()
    return n


def import_pages(pages, replace: bool = False, dry_run: bool = False) -> dict:
    """Parse captured pages; unless ``dry_run``, keep them and save the record from every kept page.

    ``replace``: forget pages captured earlier first (a fresh start). Classes you added by hand are
    never touched; they live in ``manual_courses.json``.
    """
    pages = validate(pages)
    if dry_run:
        r = parse_pages(pages)
        return {"saved": False, "courses": [c.to_dict() for c in r["courses"]],
                "requirements": len(r["requirements"]), "pages": r["pages"]}
    fresh = parse_pages(pages)
    if not fresh["courses"] and not fresh["requirements"]:
        # Not an audit page: keep nothing, and leave the existing record alone.
        raise ValueError("No classes or requirements found on that page. Open your degree audit or your "
                         "course history in Degree Navigator and send that page.")
    config.ensure_dirs()
    d = browser_dir()
    d.mkdir(parents=True, exist_ok=True)
    if replace:
        clear()
    for p in pages:
        header = f"<!-- source: {_safe_url(p['url'])} | title: {_safe_url(p['title']).replace('|', '/')} -->\n"
        (d / f"{_page_key(p['url'], p['html'])}.html").write_text(header + p["html"])
    kept = kept_pages()
    while len(kept) > MAX_PAGES:                       # drop the oldest
        (d / kept.pop(0)["file"]).unlink()
    r = parse_pages(kept)
    audit = storage.save(r["courses"], r["requirements"], source=SOURCE)
    return {"saved": True, "courses": audit["courses"], "requirements": len(audit["requirements"]),
            "pages": r["pages"], "fetched_at": audit["fetched_at"]}


def status() -> dict:
    return {"pages": [{"url": p["url"], "title": p["title"]} for p in kept_pages()]}
