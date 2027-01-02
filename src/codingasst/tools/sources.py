"""Lookup tools for mcp_server.py: Wikipedia, DevDocs, MDN, Stack Overflow, PyPI, npm and Reddit."""
import json
import re
from functools import lru_cache
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import requests

LIMIT = 8000


def get(url, **params):
    res = requests.get(url, params=params or None, timeout=30,
                       headers={"User-Agent": "codingasst/1.0 (personal coding assistant)"})
    res.raise_for_status()
    return res


def wikipedia(to_text, query="", title="", lang="en"):
    if not re.fullmatch(r"[a-z-]{2,12}", lang):
        raise ValueError("lang is a language code such as en or ta")
    params = {"action": "query", "format": "json", "prop": "extracts|info", "inprop": "url",
              "explaintext": 1, "redirects": 1}
    if title:
        params["titles"] = title  # the whole article
    else:
        params.update(generator="search", gsrsearch=query, gsrlimit=3, exintro=1, exlimit=3)
    pages = get(f"https://{lang}.wikipedia.org/w/api.php", **params).json() \
        .get("query", {}).get("pages", {}).values()
    return "\n\n".join(
        f"{p['title']}\n{p.get('fullurl', '')}\n{p.get('extract', '')[:LIMIT if title else 1500]}"
        for p in sorted(pages, key=lambda p: p.get("index", 0)) if "missing" not in p) or "No article."


@lru_cache(maxsize=1)
def docsets():
    return [d["slug"] for d in get("https://devdocs.io/docs.json").json()]


@lru_cache(maxsize=8)
def doc_index(slug):
    return get(f"https://documents.devdocs.io/{slug}/index.json").json()["entries"]


def version_key(slug):
    return [int(n) for n in re.findall(r"\d+", slug)]


# Names people and models use that differ from the DevDocs slug
DOC_ALIASES = {"js": "javascript", "ts": "typescript", "py": "python", "python3": "python",
               "node.js": "node", "nodejs": "node", "reactjs": "react", "react.js": "react",
               "vue.js": "vue", "vuejs": "vue", "golang": "go", "c++": "cpp",
               "postgres": "postgresql",
               "java": "openjdk", "jdk": "openjdk", "javase": "openjdk", "java_se": "openjdk",
               "java se": "openjdk"}
FILLER = {"a", "an", "the", "how", "to", "in", "of", "for", "with", "use", "using",
          "function", "method", "class", "docs", "documentation"}


def search_entries(entries, query, names):
    """Best matches first. Punctuation is ignored and not every word has to match."""
    def split(text):
        return re.findall(r"[a-z0-9_]+", text.lower())

    words = [w for w in split(query) if w not in FILLER and w not in names] or split(query)
    if not words:
        return entries[:20]
    scored = []
    for e in entries:
        name = " ".join(split(e["name"]))
        count = sum(w in name for w in words)
        if count:
            scored.append((-count, name != " ".join(words), len(e["name"]), len(scored), e))
    scored.sort(key=lambda item: item[:4])
    return [item[4] for item in scored[:20]]


def devdocs(to_text, doc, query="", path=""):
    slugs, asked = docsets(), doc.lower().strip()
    doc = DOC_ALIASES.get(asked, asked)
    # Also accept a full DevDocs link as the path
    path = re.sub(r"^https?://(?:documents\.)?devdocs\.io/[^/]+/", "", path.strip())
    if doc not in slugs:  # "python" means the newest python~x.y
        versions = [s for s in slugs if s.split("~")[0] == doc]
        if not versions:
            close = [s for s in slugs if doc in s][:20]
            return f"No docset '{doc}'. Similar: {', '.join(close) or 'none'}"
        doc = max(versions, key=version_key)
    if path:
        page = path.split("#")[0].removesuffix(".html")
        if ".." in page or not re.fullmatch(r"[\w./~%()+,!@$'=:-]+", page):
            raise ValueError("Use a path returned by a devdocs search")
        res = get(f"https://documents.devdocs.io/{doc}/{quote(page, safe='/~()!$,=:@%')}.html")
        res.encoding = "utf-8"
        markup, anchor = res.text, path.partition("#")[2]
        # Long pages: start at the section the search result pointed to
        found = anchor and re.search(rf"""<[^<>]*\bid=["']{re.escape(anchor)}["']""", markup)
        if found:
            markup = markup[found.start():]
        return f"{doc}: {path}\n{to_text(markup)}"
    hits = search_entries(doc_index(doc), query, {asked, doc.split("~")[0]})
    return f"Docset {doc}. Read one with 'path':\n" + (
        "\n".join(f"{e['name']}  ->  {e['path']}" for e in hits) or (
            "No matching entry. DevDocs is mostly API reference, not tutorials: "
            "search for a class or function name."))


def mdn(to_text, query):
    found = get("https://developer.mozilla.org/api/v1/search", q=query, locale="en-US").json()
    return "\n\n".join(f"{d['title']}\nhttps://developer.mozilla.org{d['mdn_url']}\n{d['summary']}"
                       for d in found["documents"][:5]) or "No results."


def stackoverflow(to_text, query="", id=""):
    api = "https://api.stackexchange.com/2.3"
    if id:
        if not id.isdigit():
            raise ValueError("id must be a question number")
        items = get(f"{api}/questions/{id}/answers", site="stackoverflow", sort="votes",
                    order="desc", pagesize=3, filter="withbody").json()["items"]
        return "\n\n".join(f"Answer, score {a['score']}{' (accepted)' if a['is_accepted'] else ''}\n"
                           f"{to_text(a['body'])[:2500]}" for a in items) or "No answers."
    items = get(f"{api}/search/advanced", q=query, site="stackoverflow", sort="relevance",
                order="desc", pagesize=6).json()["items"]
    return "\n\n".join(f"id {q['question_id']}  score {q['score']}  answers {q['answer_count']}\n"
                       f"{to_text(q['title'])}\n{q['link']}" for q in items) or "No results."


def package(to_text, name, registry="pypi"):
    if not re.fullmatch(r"(@[\w.-]+/)?[\w.-]+", name) or ".." in name:
        raise ValueError("Invalid package name")
    if registry == "npm":
        d = get(f"https://registry.npmjs.org/{name}/latest").json()
        needs = d.get("dependencies", {})
    else:
        d = get(f"https://pypi.org/pypi/{name}/json").json()["info"]
        needs = d.get("requires_dist") or []
    return json.dumps({"name": d["name"], "latest": d["version"],
                       "summary": d.get("summary") or d.get("description"),
                       "python": d.get("requires_python"), "license": d.get("license"),
                       "needs": list(needs)[:30]}, indent=1)


def reddit(to_text, query="", subreddit="", url=""):
    """Public RSS feeds: no login, but no scores or vote counts."""
    if subreddit and not re.fullmatch(r"\w{2,21}", subreddit):
        raise ValueError("subreddit is a name such as python, without r/")
    base, params = "https://www.reddit.com", {}
    if url:  # one thread with its comments
        parts = urlsplit(url)
        if parts.hostname not in ("reddit.com", "www.reddit.com", "old.reddit.com") \
                or "/comments/" not in parts.path:
            raise ValueError("url must be a Reddit thread link")
        target = f"{base}{parts.path.rstrip('/')}/.rss"
    elif query:
        target = base + (f"/r/{subreddit}" if subreddit else "") + "/search.rss"
        params = {"q": query, "restrict_sr": "on" if subreddit else "off", "sort": "relevance"}
    elif subreddit:
        target = f"{base}/r/{subreddit}/.rss"
    else:
        raise ValueError("Give a query, a subreddit or a thread url")
    atom = "{http://www.w3.org/2005/Atom}"
    out = []
    for e in ElementTree.fromstring(get(target, **params).content).findall(f"{atom}entry")[:10]:
        link = e.find(f"{atom}link")
        out.append(f"{e.findtext(f'{atom}title', '')}\n{link.get('href') if link is not None else ''}\n"
                   f"{e.findtext(f'{atom}updated', '')[:10]}  {e.findtext(f'{atom}author/{atom}name', '')}\n"
                   f"{to_text(e.findtext(f'{atom}content', ''))[:1200 if url else 300]}")
    return "\n\n".join(out) or "No results."


# name: (function, description, required, optional)
ALL = {
    "ref_wikipedia": (wikipedia, "Search Wikipedia; give 'title' to read an article",
                      [], ["query", "title", "lang"]),
    "ref_devdocs": (devdocs, "Official programming docs from DevDocs. 'doc' is e.g. python, "
                             "javascript, react, java. Search with 'query', then read with 'path'",
                    ["doc"], ["query", "path"]),
    "ref_mdn": (mdn, "Search MDN for HTML, CSS, JavaScript and web APIs", ["query"], []),
    "ref_stackoverflow": (stackoverflow, "Search Stack Overflow; give a question 'id' to read "
                                         "its top answers", [], ["query", "id"]),
    "ref_package": (package, "Latest version and requirements of a package; registry is pypi "
                             "or npm", ["name"], ["registry"]),
    "ref_reddit": (reddit, "Search Reddit posts, list a subreddit, or read a thread and its "
                           "comments by 'url'. Opinions, not verified facts",
                   [], ["query", "subreddit", "url"]),
}


def definitions():
    return [{"name": n, "description": d,
             "inputSchema": {"type": "object", "required": req,
                             "properties": {k: {"type": "string"} for k in req + opt}}}
            for n, (_, d, req, opt) in ALL.items()]


def call(name, arguments, to_text):
    """Return (text, is_error)."""
    try:
        args = {k: str(v) for k, v in arguments.items() if v is not None}
        return ALL[name][0](to_text, **args)[:LIMIT + 500], False
    except (requests.RequestException, ElementTree.ParseError, ValueError, KeyError, TypeError) as e:
        return f"{name} failed: {e}", True