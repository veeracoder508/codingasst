#!/usr/bin/env python3
"""Read-only Gmail, Calendar, Drive and GitHub tools for mcp_server.py.

Google login (once): python plugins.py login
GitHub: set GITHUB_TOKEN to a fine-grained, read-only token.
"""
import base64
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from typing import Any, Literal, overload

import requests

CONFIG = Path.home() / ".config" / "coding-agent"
CLIENT, TOKEN = CONFIG / "google_client.json", CONFIG / "google_token.json"
SCOPES = [f"https://www.googleapis.com/auth/{s}.readonly" for s in ("gmail", "calendar", "drive")]
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
DRIVE = "https://www.googleapis.com/drive/v3/files"
LIMIT = 15000


def login():
    from google_auth_oauthlib.flow import InstalledAppFlow
    creds = InstalledAppFlow.from_client_secrets_file(CLIENT, SCOPES).run_local_server(
        port=0, open_browser=False)
    CONFIG.mkdir(parents=True, exist_ok=True)
    TOKEN.touch(mode=0o600)
    TOKEN.write_text(creds.to_json())
    print("Saved", TOKEN)


def google(url, params=None):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials
    session = AuthorizedSession(Credentials.from_authorized_user_file(TOKEN, SCOPES))
    res = session.get(url, params=params, timeout=30)
    res.raise_for_status()
    return res


def check(value, pattern=r"[\w-]+"):
    if not re.fullmatch(pattern, value) or ".." in value:
        raise ValueError(f"Invalid value: {value}")
    return value


def headers_of(message):
    h = {x["name"].lower(): x["value"] for x in message["payload"].get("headers", [])}
    return f"From: {h.get('from')}\nDate: {h.get('date')}\nSubject: {h.get('subject')}"


def gmail_search(query=""):
    found = google(GMAIL, {"q": query or "in:inbox", "maxResults": 10}).json().get("messages", [])
    out = []
    for item in found:
        m = google(f"{GMAIL}/{item['id']}", {"format": "metadata"}).json()
        out.append(f"id: {item['id']}\n{headers_of(m)}\n{html.unescape(m.get('snippet', ''))}")
    return "\n\n".join(out) or "No emails found."


def body_of(part, wanted):
    if part.get("mimeType") == wanted and part.get("body", {}).get("data"):
        data = part["body"]["data"]
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    return "".join(body_of(p, wanted) for p in part.get("parts", []))


def gmail_read(id):
    m = google(f"{GMAIL}/{check(id)}", {"format": "full"}).json()
    text = body_of(m["payload"], "text/plain")
    if not text:
        raw = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", body_of(m["payload"], "text/html"))
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())
    return f"{headers_of(m)}\n\n{text}"


def calendar_events(days="7", query=""):
    now = datetime.now(timezone.utc)
    params = {"timeMin": now.isoformat(), "maxResults": 25, "singleEvents": "true",
              "timeMax": (now + timedelta(days=min(int(days or 7), 90))).isoformat(),
              "orderBy": "startTime", "q": query or None}
    data = google("https://www.googleapis.com/calendar/v3/calendars/primary/events", params).json()
    return "\n".join(
        f"{e['start'].get('dateTime') or e['start'].get('date')}  {e.get('summary', '(no title)')}"
        f"  {e.get('location', '')}" for e in data.get("items", [])) or "No upcoming events."


def drive_search(query=""):
    text = query.replace("\\", "\\\\").replace("'", "\\'")
    params = {"pageSize": 15, "fields": "files(id,name,mimeType,modifiedTime)",
              "q": f"fullText contains '{text}' and trashed = false" if text else "trashed = false"}
    files = google(DRIVE, params).json().get("files", [])
    return "\n".join(f"{f['id']}  {f['name']}  ({f['mimeType']}, {f['modifiedTime']})"
                     for f in files) or "No files found."


def drive_read(id):
    info = google(f"{DRIVE}/{check(id)}", {"fields": "name,mimeType,size"}).json()
    kind = info["mimeType"]
    if kind.startswith("application/vnd.google-apps."):
        target = "text/csv" if kind.endswith("spreadsheet") else "text/plain"
        data = google(f"{DRIVE}/{id}/export", {"mimeType": target}).content
    elif (kind.startswith("text/") or kind == "application/json") and int(info.get("size", 0)) < 1_000_000:
        data = google(f"{DRIVE}/{id}", {"alt": "media"}).content
    else:
        return f"Cannot read {info['name']}: only Google Docs, Sheets, Slides and small text files."
    return f"{info['name']}\n\n{data.decode('utf-8', 'replace')}"


@overload
def github(path: str, params: dict[str, Any] | None = None, raw: Literal[False] = False) -> Any: ...
@overload
def github(path: str, params: dict[str, Any] | None = None, raw: Literal[True] = True) -> str: ...

def github(path: str, params: dict[str, Any] | None = None, raw: bool = False) -> Any:
    res = requests.get(f"https://api.github.com{path}", params=params, timeout=30, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    res.raise_for_status()
    return res.text if raw else res.json()


def github_repos():
    repos = github("/user/repos", {"sort": "updated", "per_page": 30})
    return "\n".join(f"{r['full_name']}  {r.get('description') or ''}" for r in repos) or "None"


def github_issues(repo):
    repo = check(repo, r"[\w.-]+/[\w.-]+")
    items = github(f"/repos/{repo}/issues", {"state": "open", "per_page": 30})
    return "\n".join(f"#{i['number']} [{'PR' if 'pull_request' in i else 'issue'}] {i['title']}\n"
                     f"{(i.get('body') or '')[:300]}" for i in items) or "Nothing open."


def github_file(repo, path=""):
    repo = check(repo, r"[\w.-]+/[\w.-]+")
    if ".." in path:
        raise ValueError("Invalid path")
    url = f"/repos/{repo}/contents/{quote(path)}"
    text = github(url, raw=True)
    if text.startswith("["):  # a folder comes back as a JSON list
        try:
            return "\n".join(f"{i['type']}  {i['path']}" for i in json.loads(text))
        except (ValueError, KeyError, TypeError):
            pass
    return text


# name: (function, description, required, optional)
ALL = {
    "gmail_search": (gmail_search, "Search the user's Gmail (Gmail search syntax)", [], ["query"]),
    "gmail_read": (gmail_read, "Read one email by id", ["id"], []),
    "calendar_events": (calendar_events, "Upcoming Google Calendar events", [], ["days", "query"]),
    "drive_search": (drive_search, "Search Google Drive by text", [], ["query"]),
    "drive_read": (drive_read, "Read a Drive file by id", ["id"], []),
    "github_repos": (github_repos, "List the user's GitHub repositories", [], []),
    "github_issues": (github_issues, "Open issues and PRs of owner/name", ["repo"], []),
    "github_file": (github_file, "Read a file or folder in a GitHub repo", ["repo"], ["path"]),
}


def available(name):
    return bool(os.environ.get("GITHUB_TOKEN")) if name.startswith("github") else TOKEN.is_file()


def definitions():
    return [{"name": n, "description": d,
             "inputSchema": {"type": "object", "required": req,
                             "properties": {k: {"type": "string"} for k in req + opt}}}
            for n, (_, d, req, opt) in ALL.items() if available(n)]


def call(name, arguments):
    """Return (text, is_error)."""
    try:
        return ALL[name][0](**{k: str(v) for k, v in arguments.items()})[:LIMIT], False
    except ImportError:
        return "Install first: pip install google-auth-oauthlib", True
    except Exception as e:  # expired login, missing permission, bad id
        return f"{name} failed: {e}", True


if __name__ == "__main__":
    login() if sys.argv[1:] == ["login"] else print(__doc__)