"""Terminal front end: prompt_toolkit input (history, slash-command and path completion,
status toolbar) around a Session."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from rich.logging import RichHandler

from ..config import Settings
from .session import COMMANDS, Session


class ShellCompleter(Completer):
    def __init__(self, session: Session):
        self.session = session
        self.paths = PathCompleter(expanduser=True)

    def get_completions(self, document: Document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return
        if " " not in text:
            for name, desc in COMMANDS.items():
                if name.startswith(text):
                    yield Completion(name, start_position=-len(text), display_meta=desc)
            return
        cmd, _, arg = text.partition(" ")
        if cmd == "/run":
            yield from self.paths.get_completions(Document(arg, len(arg)), complete_event)
        elif cmd == "/show" and self.session.current_run:
            from ..artifacts import ArtifactStore

            for a in ArtifactStore(self.session.settings.runs_dir / self.session.current_run).list():
                if a.name.startswith(arg):
                    yield Completion(a.name, start_position=-len(arg), display_meta=a.category)
        elif cmd in ("/provider",):
            from ..llm import PROVIDERS

            for p in PROVIDERS:
                if p.startswith(arg):
                    yield Completion(p, start_position=-len(arg))


def run_shell(settings: Settings, provider: str | None = None, model: str | None = None) -> None:
    session = Session(settings, provider=provider, model=model)
    # Log through the session console so messages appear above the live view instead of tearing it.
    root = logging.getLogger()
    level = root.level
    root.handlers[:] = [RichHandler(console=session.console, show_time=False, show_path=False, markup=False)]
    root.setLevel(level)
    session.banner()
    if not sys.stdin.isatty():  # piped input: plain line loop (scripts, CI)
        for line in sys.stdin:
            if not session.handle(line):
                break
        return
    history_file = Path.home() / ".forgemcu_history"
    prompt = PromptSession(
        history=FileHistory(str(history_file)),
        completer=ShellCompleter(session),
        complete_while_typing=True,
        bottom_toolbar=lambda: HTML(f" <b>forgemcu</b> · {session.status_line()} "),
    )
    while True:
        try:
            line = prompt.prompt(HTML("<ansicyan><b>›</b></ansicyan> "))
        except KeyboardInterrupt:
            continue  # Ctrl-C clears the line, like a shell
        except EOFError:
            break
        if not session.handle(line):
            break
    session.console.print("[dim]bye[/]")
