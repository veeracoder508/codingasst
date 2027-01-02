"""Command line: options, slash commands and the chat loop."""
import argparse
import json
import os
import re
import sys
import time
import io

import requests

from . import chats
from .app.agent import (ALIASES, NVIDIA_EXTRA, PROVIDERS, ROOT, SESSION, Agent, attach, shell)
from .ui import (DIM, OFF, HELP, Console, Terminal, banner, make_prompt, preview, show, formatted)


def main():
    for stream in (sys.stdout, sys.stderr):  # symbols must not crash a Windows pipe
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Terminal coding assistant")
    ap.add_argument("-p", "--prompt", help="answer one prompt and exit (no changes unless --auto)")
    ap.add_argument("-c", "--continue", dest="resume", action="store_true", help="resume last chat")
    ap.add_argument("--auto", action="store_true", help="auto-approve file edits")
    ap.add_argument("--ssh", action="append", default=[], metavar="HOST",
                    help="allow SSH to this host (repeatable)")
    ap.add_argument("--model", default=os.environ.get("AGENT_MODEL"))
    ap.add_argument("--provider", choices=PROVIDERS, default=os.environ.get("AGENT_PROVIDER"))
    opts = ap.parse_args()

    opts.model = ALIASES.get(opts.model, opts.model)
    if opts.model in NVIDIA_EXTRA:
        opts.provider = "nvidia"
    provider = opts.provider or next(
        (n for n, p in PROVIDERS.items() if os.environ.get(p["key"])), "openrouter")
    if provider not in PROVIDERS:
        sys.exit("AGENT_PROVIDER must be openrouter or nvidia.")
    key = os.environ.get(PROVIDERS[provider]["key"])
    if not key:
        sys.exit(f"Set the {PROVIDERS[provider]['key']} environment variable first.")
    if os.name == "nt":
        os.system("")  # enables colors in the Windows terminal
    ui = Terminal()
    agent = Agent(
        key,
        opts.model or PROVIDERS[provider]["model"],
        provider=provider,
        ui=ui,
    )
    agent.mode = "auto" if opts.auto else "ask"

    def set_hosts(hosts):
        valid = [h for h in dict.fromkeys(hosts)
                 if re.fullmatch(r"(?:[\w.-]+@)?\w[\w.:-]*", h)]
        for h in set(hosts) - set(valid):
            ui.error(f"Invalid SSH host: {h}")
        agent.ssh_hosts = valid
        os.environ["AGENT_SSH_HOSTS"] = ",".join(valid)
        agent.mcp.stop()  # restarts with the new list on next use

    set_hosts(opts.ssh + [h for h in os.environ.get("AGENT_SSH_HOSTS", "").split(",") if h])
    owner, chat_id = f"terminal:{ROOT}", None  # chats are listed per project folder
    if opts.resume:
        last = chats.recent(owner, 1)
        if last:
            chat_id = last[0]["id"]
            agent.history = chats.load(owner, chat_id)
            ui.note(f"Continuing chat {chat_id}: {last[0]['title']}")
        elif SESSION.is_file():  # a session saved before chats moved to the database
            agent.history = json.loads(SESSION.read_text(encoding="utf-8"))

    def store():
        nonlocal chat_id
        if agent.history:
            chat_id = chat_id or chats.create(owner)
            chats.save(owner, chat_id, agent.history)

    if not Console:
        ui.note("For highlighted code: pip install rich")

    def send(text):
        started, before = time.monotonic(), agent.used_in + agent.used_out
        try:
            agent.ask(attach(text, ui.error))
        except KeyboardInterrupt:
            print(OFF + "\nStopped.")
        except (requests.RequestException, RuntimeError, ValueError) as e:
            ui.error(e)
        used = agent.used_in + agent.used_out - before
        if agent.interactive:
            print(f"{DIM}  {time.monotonic() - started:.1f}s" + (f" · {used} tokens" if used else "") + OFF)
        store()

    if opts.prompt:
        agent.interactive = False
        return send(opts.prompt)

    banner(agent)
    read_line = make_prompt(agent)
    while True:
        try:
            line = read_line().strip()
        except (EOFError, KeyboardInterrupt):
            break
        cmd, _, arg = line.partition(" ")
        try:
            if not line:
                continue
            elif cmd in ("/exit", "/quit"):
                break
            elif cmd == "/help":
                print(HELP)
            elif cmd == "/mode" and arg in ("ask", "auto", "plan"):
                agent.mode = arg
            elif cmd == "/provider":
                if arg in PROVIDERS and os.environ.get(PROVIDERS[arg]["key"]):
                    agent.provider, agent.key = arg, os.environ[PROVIDERS[arg]["key"]]
                    agent.model = PROVIDERS[arg]["model"]
                elif arg:
                    print("Use openrouter or nvidia, with its API key set.")
                print(f"{agent.provider}: {agent.model}")
            elif cmd == "/model":
                name = ALIASES.get(arg, arg)
                if arg in ALIASES or name in NVIDIA_EXTRA:
                    if not os.environ.get("NVIDIA_API_KEY"):
                        print("Set NVIDIA_API_KEY first.")
                        continue
                    agent.provider, agent.key = "nvidia", os.environ["NVIDIA_API_KEY"]
                agent.model = name or agent.model
                print(agent.model)
                if not arg:
                    for short, model in ALIASES.items():
                        print(f"  {short:10} {model}")
            elif cmd == "/effort":
                if arg in ("low", "medium", "high", "max"):
                    agent.effort = arg
                print("Kimi reasoning effort:", agent.effort)
            elif cmd == "/ssh":
                action, _, host = arg.partition(" ")
                if action == "add" and host:
                    set_hosts(agent.ssh_hosts + [host.strip()])
                elif action == "remove":
                    set_hosts([h for h in agent.ssh_hosts if h != host.strip()])
                print("Allowed SSH hosts:", ", ".join(agent.ssh_hosts) or "none")
            elif cmd == "/ask" and arg:
                preview(agent.mcp.call("ask_ai", {"question": arg}), 200)
            elif cmd == "/think":
                ui.think = not ui.think
                print("Reasoning", "shown" if ui.think else "hidden")
            elif cmd == "/init":
                send("Explore this project and write AGENT.md: purpose, layout, how to run "
                     "and test it, and code conventions. If RULE.md is missing, also write it: "
                     "one '## Program: <name>' section per program, with Purpose, Run, Test, "
                     "Needs and Where (sandbox or user) lines.")
            elif cmd == "/compact":
                agent.compact()
                store()
            elif cmd == "/undo":
                print(agent.undo())
            elif cmd == "/tokens":
                print(f"In: {agent.used_in}  Out: {agent.used_out}")
            elif cmd == "/show" and arg:
                show(arg)
            elif cmd == "/raw":
                ui.pretty = not ui.pretty and formatted()
                print("Formatted" if ui.pretty else "Plain", "replies")
            elif cmd == "/clear":
                agent.history, chat_id = [], None  # the old chat stays saved
            elif cmd == "/chats":
                for c in chats.recent(owner):
                    mark = "*" if c["id"] == chat_id else " "
                    print(f"{mark}{c['id']:>4}  {c['updated'][:16].replace('T', ' ')}  {c['title']}")
            elif cmd == "/resume" and arg.isdigit():
                found = chats.load(owner, int(arg))
                if found is None:
                    print("No such chat. Try /chats")
                else:
                    agent.history, chat_id = found, int(arg)
                    print(f"Continuing chat {arg} ({len(found)} messages)")
            elif cmd == "/delete" and arg.isdigit():
                if chats.delete(owner, int(arg)):
                    if int(arg) == chat_id:
                        agent.history, chat_id = [], None
                    SESSION.unlink(missing_ok=True)
                    print("Deleted")
                else:
                    print("No such chat. Try /chats")
            elif line.startswith("/"):
                print("Unknown command. Try /help")
            elif line.startswith("!"):
                preview(shell(line[1:]), 20)
            else:
                send(line)
        except KeyboardInterrupt:
            print(OFF + "\nStopped.")
        except Exception as e:
            ui.error(e)