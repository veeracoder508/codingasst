""" How the terminal assistant looks: colors, Markdown, math, prompt and messages."""
import os
import re
import shutil
import sys
from typing import cast

try:
    import readline  # arrow keys for the plain prompt (not on Windows)
except ImportError:
    pass
try:
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.syntax import Syntax
except ImportError:
    Console = Markdown = Syntax = None

from .app.agent import ROOT, SESSION, safe_path, walk

THEME = os.environ.get("AGENT_THEME", "monokai")  # any Pygments style name


DIM, BOLD, RED, GREEN, CYAN, OFF = ("\033[2m", "\033[1m", "\033[31m",
                                    "\033[32m", "\033[36m", "\033[0m")

# Gemini CLI Palette (Blue -> Purple -> Pink gradient accents)
BLUE = "\033[38;2;71;150;227m"       # #4796e3
PURPLE = "\033[38;2;132;122;206m"    # #847ace
PINK = "\033[38;2;195;103;127m"      # #c3677f
GRAY = "\033[38;2;138;145;158m"      # #8a919e
ACCENT = BLUE


HELP = """/help               show this
/mode ask|auto|plan  ask before changes | auto-approve file edits | read only
/provider [name]    switch between openrouter and nvidia
/model [name]       NVIDIA: kimi, glm, step, minimax, ultra, laguna, lightning,
                    nemotron, or a full ID (no name: list them)
/effort LEVEL       Kimi reasoning: low, medium, high or max
/ssh [add|remove H] list or change the hosts the assistant may SSH into
/ask QUESTION       quick answer straight from Gemini
/think              show or hide reasoning
/init               have the assistant write AGENT.md and RULE.md
/compact            summarize the chat to free up context
/undo               revert the last file change made by the assistant
/tokens             token usage
/show file          view a file: Markdown rendered, code highlighted
/raw                switch between formatted and plain replies
/clear              start a new chat (the old one stays saved)
/chats              list saved chats for this folder
/resume N           continue chat N
/delete N           delete chat N for good
/exit               quit
!command            run a command yourself (on your computer, not sandboxed)
@path               attach a file or image (image URLs work too)
Ctrl+C              stop the current reply"""


def clean(text):
    """Strip terminal control codes so output can't disguise what you approve."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "?", str(text))


def formatted():
    return Console is not None and sys.stdout.isatty()


# ----- LaTeX to Unicode (terminals can't typeset math) -----
def _table(commands, symbols):
    return dict(zip(commands.split(), symbols.split()))


SYMBOLS = _table(
    "alpha beta gamma delta epsilon varepsilon zeta eta theta iota kappa lambda mu nu xi pi "
    "rho sigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega",
    "α β γ δ ε ε ζ η θ ι κ λ μ ν ξ π ρ σ τ υ φ φ χ ψ ω Γ Δ Θ Λ Ξ Π Σ Φ Ψ Ω")


SYMBOLS.update(_table(
    "times cdot div pm mp le leq ge geq ne neq approx equiv sim propto infty partial nabla sum "
    "prod int oint to rightarrow leftarrow Rightarrow Leftarrow Leftrightarrow iff implies mapsto "
    "in notin subset subseteq supset cup cap emptyset forall exists neg land lor cdots ldots dots "
    "circ degree angle perp parallel langle rangle lfloor rfloor lceil rceil",
    "× · ÷ ± ∓ ≤ ≤ ≥ ≥ ≠ ≠ ≈ ≡ ∼ ∝ ∞ ∂ ∇ ∑ ∏ ∫ ∮ → → ← ⇒ ⇐ ⇔ ⇔ ⇒ ↦ "
    "∈ ∉ ⊂ ⊆ ⊃ ∪ ∩ ∅ ∀ ∃ ¬ ∧ ∨ ⋯ … … ∘ ° ∠ ⊥ ∥ ⟨ ⟩ ⌊ ⌋ ⌈ ⌉"))


SUP = str.maketrans("0123456789+-=()niT", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱᵀ")


SUB = str.maketrans("0123456789+-=()aeijnx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑᵢⱼₙₓ")


ACCENTS = {"vec": "\u20d7", "hat": "\u0302", "bar": "\u0304", "dot": "\u0307", "tilde": "\u0303"}


GROUP = r"\{([^{}]*)\}"


def _script(mark, table, body):
    body = body.strip()
    if body and all(ord(c) in table for c in body):
        return body.translate(table)
    return mark + (body if len(body) == 1 else f"({body})")


def _wrap(part):
    part = part.strip()
    return part if re.fullmatch(r"[\w.]+", part) else f"({part})"


from typing import cast

def latex_to_text(tex: str) -> str:
    symbols = cast(dict[str, str], SYMBOLS)
    accents = cast(dict[str, str], ACCENTS)
    sup = cast(dict[str, str], SUP)
    sub = cast(dict[str, str], SUB)

    tex = tex.replace("\\{", "\x01").replace("\\}", "\x02")
    tex = re.sub(r"\\(begin|end)\{[^{}]*\}(\{[c|lr]*\})?", "", tex)
    tex = re.sub(r"\\(left|right|big|Big|bigg|Bigg|displaystyle|limits)(?![A-Za-z])\.?", "", tex)
    tex = tex.replace("\\\\", "\n").replace("&", " ")
    tex = re.sub(r"\\mathbb\{([NZQRC])\}", lambda m: dict(zip("NZQRC", "ℕℤℚℝℂ"))[m[1]], tex)
    tex = re.sub(r"\^\s*\\circ(?![A-Za-z])", "°", tex)
    tex = re.sub(r"\\([A-Za-z]+)", lambda m: symbols.get(m[1], m[0]), tex)
    previous = None
    while tex != previous:  # innermost braces first, so nesting works
        previous = tex
        tex = re.sub(r"\\(?:text\w*|math\w+|operatorname|boxed)\s*" + GROUP, r"\1", tex)
        tex = re.sub(r"\\(vec|hat|bar|dot|tilde)\s*" + GROUP, lambda m: m[2] + accents[m[1]], tex)
        tex = re.sub(r"\^\s*" + GROUP, lambda m: _script("^", sup, m[1]), tex)
        tex = re.sub(r"_\s*" + GROUP, lambda m: _script("_", sub, m[1]), tex)
        tex = re.sub(r"\\[dt]?frac\s*" + GROUP + r"\s*" + GROUP,
                     lambda m: f"{_wrap(m[1])}/{_wrap(m[2])}", tex)
        tex = re.sub(r"\\sqrt\s*" + GROUP, lambda m: "√" + _wrap(m[1]), tex)
    tex = re.sub(r"\^(\w)", lambda m: _script("^", sup, m[1]), tex)
    tex = re.sub(r"_(\w)", lambda m: _script("_", sub, m[1]), tex)
    tex = re.sub(r"\\[,;:! ]|\\q?quad", " ", tex)
    tex = re.sub(r"\\([A-Za-z]+|[%$#&_])", r"\1", tex)  # \sin -> sin, \% -> %
    tex = tex.replace("{", "").replace("}", "").replace("\x01", "{").replace("\x02", "}")
    return "\n".join(" ".join(l.split()) for l in tex.split("\n") if l.strip())


CODE = re.compile(r"(^[ \t]*(?P<f>```|~~~)[\s\S]*?(?:^[ \t]*(?P=f)[^\n]*|\Z)|`[^`\n]+`)", re.M)


DISPLAY = re.compile(r"^([ \t]*)(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])", re.M)


INLINE = re.compile(r"\\\((.+?)\\\)|\$\$(.+?)\$\$|(?<![\\$\w])\$(?![\s$])([^$\n]+?)(?<![\s\\])\$(?![\w$])")


def _display(m):
    pad = m[1]
    body = latex_to_text(m[2] or m[3]).replace("\n", "\n" + pad)
    return f"{pad}```text\n{pad}{body}\n{pad}```"


def _inline(m):
    dollar = m[3]
    if dollar and not (re.search(r"[\\^_=<>{}+]", dollar) or re.fullmatch(r"[A-Za-z]", dollar)):
        return m[0]  # probably money or a shell variable
    text = latex_to_text(m[1] or m[2] or dollar)
    return re.sub(r"([\\`*_\[\]<>#|~])", r"\\\1", text)  # keep Markdown from eating it


def render_math(markdown):
    parts = re.split(CODE, markdown)
    out = []
    i = 0
    while i < len(parts):
        out.append(INLINE.sub(_inline, DISPLAY.sub(_display, parts[i])))
        if i + 1 < len(parts):
            out.append(parts[i + 1])  # code is left untouched
        i += 3  # text, code, fence marker
    return "".join(out)


def render(text):
    if formatted():
        if Console != None and Markdown != None:
            Console().print(Markdown(render_math(clean(text)), code_theme=THEME, hyperlinks=False))
    else:
        print(clean(text))


class MarkdownStream:
    """Prints a streamed reply one finished block (paragraph or code fence) at a time."""

    def __init__(self):
        self.block, self.line, self.fence = "", "", ""

    def feed(self, text):
        *done, self.line = (self.line + text).split("\n")
        for line in done:
            self.block += line + "\n"
            mark = re.match(r"\s*(`{3,}|~{3,})(.*)", line)
            if self.fence:
                if mark and mark[1].startswith(self.fence) and not mark[2].strip():
                    self.fence = ""
                    self.flush()
            elif mark:
                self.fence = mark[1]
            elif not line.strip():
                self.flush()

    def flush(self):
        if self.block.strip():
            render(self.block)
            print()
        self.block = ""

    def close(self):
        self.block += self.line
        self.line = self.fence = ""
        self.flush()


def show(name):
    path = safe_path(name)
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() in (".md", ".markdown"):
        render(text)
    elif formatted():
        if Console != None and Syntax != None:
            Console().print(Syntax(clean(text), Syntax.guess_lexer(str(path), text),
                                theme=THEME, line_numbers=True))
    else:
        print(clean(text))


# ----- interface -----
COMMANDS = {
    "/help": "show all commands", "/mode": "ask, auto or plan", "/model": "change model",
    "/provider": "openrouter or nvidia", "/effort": "Kimi reasoning effort", "/ask": "quick Gemini answer",
    "/ssh": "manage SSH hosts", "/think": "show or hide reasoning", "/init": "write project notes",
    "/compact": "summarize the chat", "/undo": "revert last file change", "/tokens": "token usage",
    "/show": "view a file", "/raw": "plain or formatted replies", "/clear": "new chat", "/chats": "saved chats", "/resume": "continue a chat", "/delete": "delete a chat", "/exit": "quit",
}


MODES = ("ask", "auto", "plan")


def preview(text, lines=5):
    """Show the first few lines of a tool result."""
    rows = clean(text).strip().splitlines() or ["(no output)"]
    for row in rows[:lines]:
        print(f"{DIM}  │ {row[:160]}{OFF}")
    if len(rows) > lines:
        print(f"{DIM}  │ … {len(rows) - lines} more lines{OFF}")


def banner(agent):
    """Display the Gemini Code CLI inspired ASCII banner and tips."""
    try:
        from rich.console import Console
        from rich.text import Text
    except ImportError:
        return print(f"✦ CODINASST | {agent.model} | {ROOT} | /help")

    console = Console()
    logo_lines = [
        (" ▝▜▄   ", "#4796e3", "▗█▀▀▜▙ ▗█▀▀█▙ █▀▀█▖ ▝█▛ █▖ █▛  ▗█▀▀▜▙ ▗█▀▀▜▙ ▗█▀▀▜▙ ▀▀█▀▀"),
        ("   ▝▜▄ ", "#847ace", "█▌     █▌  █▌ █  █▌  █▌ █▜▖█▌  █▌  █▌ ▝▀█▄   ▝▀█▄    █▌ "),
        ("  ▗▟▀  ", "#a96db0", "▜▙ ▝█▛ █▌  █▌ █  █▌  █▌ █▌▝██  █▀▀▀█▌ ▗▄▄█▌  ▗▄▄█▌   █▌ "),
        (" ▝▀    ", "#c3677f", " ▀▀▀▀▘  ▀▀▀▀▘ ▀▀▀▀▘ ▝▀▀ ▀▀  ▀  ▀▀  ▀▀ ▀▀▀▀▘  ▀▀▀▀▘   ▀▀ "),
    ]
    console.print()
    for chevron, color, word in logo_lines:
        row = Text()
        row.append(chevron, style=f"bold {color}")
        row.append(word, style="bold white")
        console.print(row)
    console.print("\n CODINASST CLI v0.74.1", style="dim")

    meta = Text()
    meta.append("\nTips for getting started:\n", style="bold white")
    meta.append("1. Create AGENT.md / RULE.md files to customize your interactions\n", style="dim")
    meta.append("2. /help for more information\n", style="dim")
    meta.append("3. Ask coding questions, edit code or run commands\n", style="dim")
    meta.append("4. Be specific for the best results\n", style="dim")
    meta.append(f"\n{agent.provider} · {agent.model} · {ROOT}\n", style="dim")
    console.print(meta)


def make_prompt(agent):
    """Gemini-style full-width dark gray input bar with command menu, history, and status footer."""
    plain = lambda: input(f"\n{ACCENT}✦ {agent.mode} >{OFF} ")
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.formatted_text import HTML
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.styles import Style
    except ImportError:
        print(f"{DIM}For the full interface: pip install prompt_toolkit rich{OFF}")
        return plain
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return plain

    class Menu(Completer):
        def get_completions(self, document, complete_event):
            before = document.text_before_cursor
            if before.startswith("/") and " " not in before:
                for name, info in COMMANDS.items():
                    if name.startswith(before):
                        yield Completion(name, -len(before), display_meta=info)
            word = before.split(" ")[-1]
            if word.startswith("@"):
                for count, (_, rel) in enumerate(c for c in walk() if word[1:].lower() in c[1].lower()):
                    if count == 20:
                        break
                    yield Completion("@" + rel, -len(word))

    keys = KeyBindings()

    @keys.add("s-tab")
    def next_mode(event):
        agent.mode = MODES[(MODES.index(agent.mode) + 1) % len(MODES)]
        event.app.invalidate()

    def status():
        mode_colors = {"ask": "#4796e3", "auto": "#c3677f", "plan": "#847ace"}
        color = mode_colors.get(agent.mode, "#4796e3")
        short_model = agent.model.split("/")[-1]
        short_root = os.path.basename(str(ROOT)) or str(ROOT)
        tokens = agent.used_in + agent.used_out
        return HTML(
            f" <style fg='#8a919e'>{short_root}</style>"
            f"  <style fg='#555555'>|</style>  "
            f"<style fg='{color}'><b>{agent.mode}</b></style>"
            f"  <style fg='#555555'>|</style>  "
            f"<style fg='#8a919e'>{short_model}</style>"
            f"  <style fg='#555555'>|</style>  "
            f"<style fg='#8a919e'>{tokens:,} tokens</style> "
        )

    SESSION.parent.mkdir(parents=True, exist_ok=True)
    session = PromptSession(
        history=FileHistory(str(SESSION.with_name("input_history"))),
        completer=Menu(),
        complete_while_typing=True,
        reserve_space_for_menu=8,
        key_bindings=keys,
        bottom_toolbar=status,
        style=Style.from_dict({
            "prompt": "bg:#5a5a5a #c9a0dc bold",
            "input-bar": "bg:#5a5a5a #c9a0dc",
            "": "#c9a0dc",
            "bottom-toolbar": "noreverse #8a919e",
            "completion-menu.completion": "bg:#1e1f22 #e6edf3",
            "completion-menu.completion.current": "bg:#4796e3 #ffffff bold",
            "completion-menu.meta.completion": "bg:#1e1f22 #8a919e",
            "completion-menu.meta.completion.current": "bg:#4796e3 #e6edf3",
        })
    )
    # Apply the background style to only the single prompt row
    for container in session.layout.find_all_windows():
        if container.content and getattr(container.content, "buffer", None) is session.default_buffer:
            container.style = "class:input-bar"

    def fancy():
        return session.prompt([("class:prompt", " > ")])

    return fancy


class Spinner:
    def __init__(self):
        self.status = None
        try:
            from rich.console import Console
            console = Console()
            if console.is_terminal:
                self.status = console.status(
                    "[#4796e3]✦[/] [#847ace]Thinking…[/] [dim](Ctrl+C to cancel)[/]",
                    spinner="dots"
                )
                self.status.start()
        except ImportError:
            pass

    def stop(self):
        if self.status:
            self.status.stop()
            self.status = None


class Reply:
    """Draws one streamed reply: spinner, reasoning, then formatted text."""

    def __init__(self, ui):
        self.ui, self.thinking = ui, False
        self.markdown = MarkdownStream() if ui.pretty else None
        self.spinner = Spinner()

    def reasoning(self, text):
        if self.ui.think:
            self.spinner.stop()
            self.thinking = True
            print(DIM + clean(text), end="", flush=True)

    def text(self, text):
        self.spinner.stop()
        if self.thinking:
            print(OFF + "\n")
            self.thinking = False
        if self.markdown:
            self.markdown.feed(text)
        else:
            print(clean(text), end="", flush=True)

    def close(self):
        self.spinner.stop()
        print(OFF, end="")
        if self.markdown:
            self.markdown.close()
        else:
            print()

    def stop(self):
        self.spinner.stop()


class Terminal:
    """Everything the agent shows or asks. Replace this class to make another interface."""

    def __init__(self):
        self.think, self.pretty = False, formatted()

    def reply(self):
        return Reply(self)

    def request(self, what):
        """Show what needs approval: a list is a diff, a string is an action."""
        width = min(shutil.get_terminal_size().columns, 88)
        bar = "─" * max(width - 4, 20)
        print(f"\n{GRAY}╭─ {BLUE}Action Approval{GRAY} {bar[17:]}╮{OFF}")
        if isinstance(what, list):
            for line in what:
                color = GREEN if line[:1] == "+" else RED if line[:1] == "-" else DIM
                print(f"{GRAY}│{OFF} {color}{clean(line)}{OFF}")
        else:
            color = RED if what.startswith("REMOTE ") else PURPLE
            print(f"{GRAY}│{OFF} {color}{clean(what)}{OFF}")
        print(f"{GRAY}╰{bar}╯{OFF}")

    def ask(self):
        print(f"{BLUE}  ? Apply this change?{OFF}")
        print(f"    {BOLD}1{OFF}  Yes, allow once")
        print(f"    {BOLD}2{OFF}  Yes, allow always for this session")
        print(f"    {BOLD}3{OFF}  No, cancel (Esc)")
        answer = input(f"{BLUE}  > {OFF}").strip().lower()
        return {"1": "y", "2": "a", "3": "n"}.get(answer, answer)

    def tool(self, name, label):
        print(f"{PURPLE}✦{OFF} {BOLD}{clean(name)}{OFF} {DIM}({clean(label)}){OFF}")

    def result(self, name, content):
        if name in ("read_file", "list_files", "search"):
            print(f"{DIM}  ╰─ {len(content.splitlines())} lines{OFF}")
        else:
            preview(content)

    def error(self, message):
        print(f"{OFF}{RED}✕ {clean(message)}{OFF}")

    def note(self, message):
        print(f"{GRAY}ℹ {clean(message)}{OFF}")