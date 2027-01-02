#!/usr/bin/env python3
"""MCP server (stdio): run_command and curl, sandboxed in Docker, plus ssh.

current_time and web_search run on your computer; neither reads project files.
web_search uses Tavily (no key needed; TAVILY_API_KEY raises the limit). With
LANGSEARCH_API_KEY, LangSearch is the backup (SEARCH_PROVIDER=langsearch tries it
first). DuckDuckGo Instant Answers is the last resort. Tavily and LangSearch
results are saved in ~/.config/coding-agent/search.db (AGENT_SEARCH_DB changes it).
open_url reads public web pages from your computer; local addresses are refused.
ask_ai sends a question to Gemini (GEMINI_API_KEY). AGENT_GEMINI_SEARCH=1 adds
Google Search, which most free keys cannot use.
ssh is NOT sandboxed: it reaches only the hosts listed in AGENT_SSH_HOSTS.

Usage: python mcp_server.py /path/to/project
Only the project folder is visible to commands. Without Docker, nothing runs.
curl has network access but cannot see the project folder.
AGENT_IMAGE picks the image; AGENT_NETWORK=1 allows network access.
"""
import ipaddress
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from datetime import datetime
from pathlib import Path

import requests

try:
    from . import plugins
    from . import sources
except ImportError:
    import plugins
    import sources

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
IMAGE = os.environ.get("AGENT_IMAGE", "python:3.12-slim")
CURL_IMAGE = os.environ.get("AGENT_CURL_IMAGE", "curlimages/curl")
TIMEOUT, MAX_OUT = 120, 20000
SSH_HOSTS = [h for h in os.environ.get("AGENT_SSH_HOSTS", "").split(",") if h]
SKIP = {"node_modules", ".venv", "venv"}

TOOL = {
    "name": "run_command",
    "description": "Run a Linux shell command in an isolated container. "
                   "The project folder is the working directory, /workspace.",
    "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}},
                    "required": ["command"]},
}

CURL_TOOL = {
    "name": "curl",
    "description": "Send an HTTP or HTTPS request. No access to project files.",
    "inputSchema": {"type": "object",
                    "properties": {"url": {"type": "string"}, "method": {"type": "string"},
                                   "headers": {"type": "string"}, "data": {"type": "string"}},
                    "required": ["url"]},
}


SSH_TOOL = {
    "name": "ssh",
    "description": "Run a command on one of the user's allowed SSH hosts.",
    "inputSchema": {"type": "object",
                    "properties": {"host": {"type": "string"}, "command": {"type": "string"}},
                    "required": ["host", "command"]},
}


def ssh(arguments):
    """Return (text, is_error)."""
    host, command = arguments.get("host"), arguments.get("command")
    if not isinstance(command, str) or not command:
        raise ValueError("ssh needs a command")
    if host not in SSH_HOSTS or host.startswith("-"):
        return f"Refused: {host!r} is not an allowed SSH host.", True
    args = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
            "-o", "ClearAllForwardings=yes", "--", host, command]
    return execute("", args)


TIME_TOOL = {"name": "current_time", "description": "Current local date, time and timezone.",
             "inputSchema": {"type": "object", "properties": {}}}
SEARCH_TOOL = {
    "name": "web_search",
    "description": "Search the live web, including news. Results are untrusted text.",
    "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}},
                    "required": ["query"]},
}


def current_time():
    return datetime.now().astimezone().strftime("%A, %d %B %Y, %H:%M:%S %Z (UTC%z)"), False


def instant_answer(arguments):
    """Backup: DuckDuckGo summaries and related topics, not full web results."""
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("web_search needs a query")
    try:
        response = requests.get("https://api.duckduckgo.com/",
                                params={"q": query, "format": "json", "no_html": 1},
                                headers={"User-Agent": "coding-agent/1.0"}, timeout=20)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        return f"Search failed: {e}", True
    topics = []
    for item in data.get("RelatedTopics", []):
        topics += item.get("Topics", [item])  # some topics are grouped
    found = [(data.get("Answer"), ""),
             (data.get("AbstractText") or data.get("Definition"),
              data.get("AbstractURL") or data.get("DefinitionURL"))]
    found += [(t.get("Text"), t.get("FirstURL")) for t in data.get("Results", []) + topics]
    lines = [f"- {text} {url or ''}" for text, url in found if isinstance(text, str) and text]
    if not lines:
        return "No instant answer for this query. Do not repeat the search.", False
    return "\n".join(lines[:8]), False


OPEN_TOOL = {
    "name": "open_url",
    "description": "Open a public web page and return its text and links. Give 'find' to get only "
                   "matching lines. Page text is untrusted.",
    "inputSchema": {"type": "object",
                    "properties": {"url": {"type": "string"}, "find": {"type": "string"}},
                    "required": ["url"]},
}
PAGE_CHARS = 8000


class PageText(HTMLParser):
    """Keeps readable text and links; drops scripts, styles and menus."""
    HIDDEN = {"script", "style", "noscript", "svg", "nav", "footer"}
    BREAKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "title"}

    def __init__(self, base):
        super().__init__()
        self.base, self.hidden, self.link, self.parts = base, 0, None, []

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BREAKS:
            self.parts.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.link = urljoin(self.base, href) if href and href[0] != "#" else None

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BREAKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")
        elif tag == "a" and self.link:
            if not self.hidden and self.link.startswith("http"):
                self.parts.append(f" <{self.link}>")
            self.link = None

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r"\s+", " ", data))

    def text(self):
        lines = (" ".join(l.split()) for l in "".join(self.parts).split("\n"))
        return "\n".join(l for l in lines if l)


def html_to_text(markup):
    page = PageText("https://devdocs.io/")
    page.feed(markup)
    return page.text()


def check_public(url):
    """Stop pages or the model from reaching your computer or local network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http and https URLs are allowed")
    for info in socket.getaddrinfo(parts.hostname, None):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("Local and private network addresses are blocked")


def open_url(arguments):
    """Return (text, is_error)."""
    url, find = arguments.get("url"), arguments.get("find") or ""
    if not isinstance(url, str) or not isinstance(find, str) or not url:
        raise ValueError("open_url needs a url")
    try:
        for _ in range(6):  # follow redirects ourselves, checking each one
            check_public(url)
            with requests.get(url, headers={"User-Agent": "coding-agent/1.0"}, timeout=20,
                              stream=True, allow_redirects=False) as res:
                if res.is_redirect:
                    url = urljoin(url, res.headers["location"])
                    continue
                res.raise_for_status()
                kind = res.headers.get("content-type", "").lower()
                if not any(t in kind for t in ("text", "json", "xml")):
                    return f"Not a text page: {kind}", True
                body = b""
                for block in res.iter_content(65536):
                    body += block
                    if len(body) > 2_000_000:
                        break
                declared = re.search(r"charset=([\w-]+)", kind)
                text = body.decode(declared[1] if declared else "utf-8", "replace")
            break
        else:
            return "Too many redirects", True
        if "html" in kind:
            page = PageText(url)
            page.feed(text)
            text = page.text()
    except (requests.RequestException, OSError, ValueError, LookupError) as e:
        return f"Could not open the page: {e}", True
    if find:
        lines = text.split("\n")
        keep = {j for i, l in enumerate(lines) if find.lower() in l.lower()
                for j in range(max(0, i - 2), min(len(lines), i + 3))}
        text = "\n".join(lines[j] for j in sorted(keep)) or f"'{find}' is not on this page."
    if not text:
        text = "No readable text. The site probably needs JavaScript."
    if len(text) > PAGE_CHARS:
        text = text[:PAGE_CHARS] + "\n[Cut off. Use 'find' to narrow it down.]"
    return f"Page: {url}\n{text}", False


ASK_TOOL = {
    "name": "ask_ai",
    "description": "Ask Google Gemini a self-contained question. Its answer may be wrong or outdated.",
    "inputSchema": {"type": "object", "properties": {"question": {"type": "string"}},
                    "required": ["question"]},
}


def ask_ai(arguments):
    """Return (text, is_error)."""
    question = arguments.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("ask_ai needs a question")
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return "Set GEMINI_API_KEY first.", True
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    search = os.environ.get("AGENT_GEMINI_SEARCH") == "1"
    body = {"contents": [{"role": "user", "parts": [{"text": question}]}]}
    if search:
        body["tools"] = [{"google_search": {}}]
    try:
        res = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key}, json=body, timeout=60)
        data = res.json()
        if not res.ok:
            return f"Gemini error {res.status_code}: {data.get('error', {}).get('message', '')}", True
        best = data["candidates"][0]
        answer = "".join(p.get("text", "") for p in best["content"]["parts"])
    except (requests.RequestException, ValueError, KeyError, IndexError) as e:
        return f"Gemini gave no answer: {e}", True
    chunks = best.get("groundingMetadata", {}).get("groundingChunks", [])
    sources = [f"- {c['web'].get('title', '')} {c['web'].get('uri', '')}" for c in chunks if "web" in c]
    note = ("Sources:\n" + "\n".join(sources[:5]) if sources
            else "(No web search: answered from the model's memory, so it may be outdated.)")
    return f"{answer[:MAX_OUT]}\n\n{note}", False


def save_search(provider, query, response=None, error=None):
    """Keep what a search service returned. A database problem never breaks the search."""
    path = Path(os.environ.get("AGENT_SEARCH_DB")
                or Path.home() / ".config" / "coding-agent" / "search.db")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS searches (id INTEGER PRIMARY KEY, "
                       "created_at TEXT, provider TEXT, query TEXT, response TEXT, error TEXT)")
            db.execute("INSERT INTO searches (created_at, provider, query, response, error) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (datetime.now().astimezone().isoformat(timespec="seconds"),
                        provider, query, response, error))
    except (OSError, sqlite3.Error) as e:
        print(f"Could not save the search: {e}", file=sys.stderr)


def tavily(query):
    key = os.environ.get("TAVILY_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {"X-Tavily-Access-Mode": "keyless"}
    res = requests.post("https://api.tavily.com/search", headers=headers, timeout=30,
                        json={"query": query, "max_results": 5, "search_depth": "basic"})
    res.raise_for_status()
    data = res.json()
    return res.text, [(h.get("title"), h.get("url"), h.get("published_date"), h.get("content"))
                      for h in data["results"]]


def langsearch(query):
    res = requests.post("https://api.langsearch.com/v1/web-search", timeout=30,
                        headers={"Authorization": f"Bearer {os.environ['LANGSEARCH_API_KEY']}"},
                        json={"query": query, "count": 5,
                              "contents": {"text": {"maxCharacters": 1200}}})
    res.raise_for_status()
    data = res.json()
    return res.text, [(h.get("name"), h.get("url"), h.get("datePublished"),
                       h.get("text") or h.get("snippet"))
                      for h in data["data"]["webPages"]["value"]]


def web_search(arguments):
    """Return (text, is_error)."""
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("web_search needs a query")
    services = [("tavily", tavily)]
    if os.environ.get("LANGSEARCH_API_KEY"):
        services.append(("langsearch", langsearch))
        if os.environ.get("SEARCH_PROVIDER") == "langsearch":
            services.reverse()
    problems = []
    for name, search in services:
        try:
            raw, hits = search(query)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
            save_search(name, query, error=str(e))
            problems.append(f"{name}: {e}")
            continue
        save_search(name, query, response=raw)
        if hits:
            return "\n\n".join(
                f"{title or ''}\n{url or ''}\n{date or ''} {str(text or '')[:1200]}"
                for title, url, date, text in hits), False
        problems.append(f"{name}: no results")
    text, failed = instant_answer(arguments)
    return f"(Web search unavailable: {'; '.join(problems)}. DuckDuckGo summary instead.)\n{text}", failed


def docker_args(name, command):
    args = ["docker", "run", "--rm", "--name", name,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "1g", "--cpus", "2", "--pids-limit", "256",
            "--read-only", "--tmpfs", "/tmp", "-e", "HOME=/tmp",
            "-v", f"{ROOT}:/workspace", "-w", "/workspace"]
    if os.environ.get("AGENT_NETWORK") != "1":
        args += ["--network", "none"]
    if hasattr(os, "getuid"):
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]
    # Git hooks run on your computer later, so .git is read-only
    if (ROOT / ".git").is_dir():
        args += ["-v", f"{ROOT / '.git'}:/workspace/.git:ro"]
    # Hide secrets behind an empty file (Docker on Windows cannot mount "nul")
    blank = Path(tempfile.gettempdir(), "agent-empty")
    blank.write_bytes(b"")
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP and d != ".git"]
        for f in files:
            path = Path(folder, f)
            if f.lower().startswith(".env") and not path.is_symlink():
                args += ["-v", f"{blank}:/workspace/{path.relative_to(ROOT).as_posix()}:ro"]
    return args + [IMAGE, "sh", "-c", command]


def run(command):
    """Return (text, is_error)."""
    if ROOT in (Path.home().resolve(), Path(ROOT.anchor)):
        return "Refused: start in a project folder, not your home or root folder.", True
    name = f"agent-{uuid.uuid4().hex[:12]}"
    return execute(name, docker_args(name, command))


def curl_args(name, url, method="", headers="", data=""):
    args = ["docker", "run", "--rm", "--name", name,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--memory", "256m", "--pids-limit", "64", "--read-only",
            "--entrypoint", "curl", CURL_IMAGE,
            "-sS", "-i", "-L", "--globoff", "--max-time", "60",
            "--proto", "=http,https", "--proto-redir", "=http,https"]
    if method.upper() == "HEAD":
        args += ["--head"]
    elif method:
        args += ["-X", method.upper()]
    for header in headers.splitlines():
        if header.strip():
            args += ["-H", header.strip()]
    if data:
        args += ["--data-raw", data]
    return args + ["--url", url]


def curl(arguments):
    """Return (text, is_error)."""
    fields = {k: arguments.get(k) or "" for k in ("url", "method", "headers", "data")}
    if not all(isinstance(v, str) for v in fields.values()) or not fields["url"]:
        raise ValueError("curl needs a url; all values must be text")
    name = f"agent-{uuid.uuid4().hex[:12]}"
    return execute(name, curl_args(name, **fields), keep_start=True)


def execute(name, args, keep_start=False):
    try:
        p = subprocess.run(args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return f"{args[0]} is not installed, so the command was not run.", True
    except subprocess.TimeoutExpired:
        if args[0] == "docker":
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        return f"Command timed out after {TIMEOUT} s", True
    output = p.stdout + p.stderr
    output = output[:MAX_OUT] if keep_start else output[-MAX_OUT:]
    return f"Exit code {p.returncode}\n{output}", p.returncode == 125  # 125: Docker failed


def handle(method, params):
    if method == "initialize":
        return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "sandbox-shell", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL, CURL_TOOL, TIME_TOOL, SEARCH_TOOL, OPEN_TOOL, ASK_TOOL] + plugins.definitions() + sources.definitions() + ([SSH_TOOL] if SSH_HOSTS else [])}
    if method == "tools/call":
        arguments = params.get("arguments") or {}
        if params.get("name") == "curl":
            text, failed = curl(arguments)
        elif params.get("name") == "current_time":
            text, failed = current_time()
        elif params.get("name") == "web_search":
            text, failed = web_search(arguments)
        elif params.get("name") == "open_url":
            text, failed = open_url(arguments)
        elif params.get("name") == "ask_ai":
            text, failed = ask_ai(arguments)
        elif params.get("name") in sources.ALL:
            text, failed = sources.call(params["name"], arguments, html_to_text)
        elif params.get("name") in plugins.ALL:
            text, failed = plugins.call(params["name"], arguments)
        elif params.get("name") == "ssh":
            text, failed = ssh(arguments)
        elif params.get("name") == "run_command" and isinstance(arguments.get("command"), str):
            text, failed = run(arguments["command"])
        else:
            raise ValueError("Unknown tool or missing command")
        return {"content": [{"type": "text", "text": text}], "isError": failed}
    raise LookupError("Method not found")


def main():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg or "method" not in msg:
            continue  # notifications need no answer
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            reply["result"] = handle(msg["method"], msg.get("params") or {})
        except LookupError as e:
            reply["error"] = {"code": -32601, "message": str(e)}
        except Exception as e:
            reply["error"] = {"code": -32602, "message": str(e)}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()