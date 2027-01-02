"""Read-only lookups for the web chat. No files, commands, SSH or private plugins."""
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "tools"))
import mcp_server  # noqa: E402  (web search with LangSearch backup and database)

sources = mcp_server.sources  # Wikipedia, DevDocs, MDN, Stack Overflow, packages, Reddit

TOOLS = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                           "parameters": t["inputSchema"]}}
         for t in (mcp_server.SEARCH_TOOL, mcp_server.TIME_TOOL, *sources.definitions())]


def run(name, arguments):
    """Run one tool call. Errors are returned as text so the model can react."""
    try:
        args = json.loads(arguments or "{}")
        if name == "web_search":
            return mcp_server.web_search(args)[0][:20000]
        if name == "current_time":
            return mcp_server.current_time()[0]
        if name in sources.ALL:
            return sources.call(name, args, mcp_server.html_to_text)[0]
        return f"Unknown tool {name}"
    except Exception as e:  # a failed lookup must not end the reply
        return f"{name} failed: {e}"