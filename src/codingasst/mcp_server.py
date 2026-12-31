#!/usr/bin/env python3
"""MCP server (stdio): run_command and curl, sandboxed in Docker, plus ssh.

ssh is NOT sandboxed: it reaches only the hosts listed in AGENT_SSH_HOSTS.

Usage: python mcp_server.py /path/to/project
Only the project folder is visible to commands. Without Docker, nothing runs.
curl has network access but cannot see the project folder.
AGENT_IMAGE picks the image; AGENT_NETWORK=1 allows network access.
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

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
    # Hide secrets
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP and d != ".git"]
        for f in files:
            path = Path(folder, f)
            if f.startswith(".env") and not path.is_symlink():
                args += ["-v", f"{os.devnull}:/workspace/{path.relative_to(ROOT).as_posix()}:ro"]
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
        return {"tools": [TOOL, CURL_TOOL] + ([SSH_TOOL] if SSH_HOSTS else [])}
    if method == "tools/call":
        arguments = params.get("arguments") or {}
        if params.get("name") == "curl":
            text, failed = curl(arguments)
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