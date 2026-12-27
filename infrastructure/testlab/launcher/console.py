"""Messages, questions and the one exception every other file here uses."""

import getpass
import os
import sys


class Stop(Exception):
    """Something the person has to put right. Shown as a message, not a traceback."""


class Disconnected(Exception):
    """The connection went away while a run was being shown."""


def prepare() -> None:
    """Let old Windows consoles show colours and any character a server sends."""
    if os.name == "nt":
        os.system("")  # turns on ANSI colours in the classic console
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")


def step(text: str) -> None:
    print(f"\n\033[1;36m== {text}\033[0m", flush=True)


def ok(text: str) -> None:
    print(f"   \033[32mOK\033[0m {text}", flush=True)


def note(text: str) -> None:
    print(f"   {text}", flush=True)


def warn(text: str) -> None:
    print(f"   \033[33mNOTE\033[0m {text}", flush=True)


def stopped(text: str) -> None:
    print(f"\n\033[1;31mSTOPPED: {text}\033[0m", file=sys.stderr, flush=True)


def goes_on(what: str) -> None:
    """Only this computer stopped showing a run. The run itself is fine, so this must not look like a failure."""
    print(f"\n\033[1;33mSTILL RUNNING: {what} goes on by itself.\033[0m\n"
          "Only this window has stopped showing it. To see it again, run:\n\n"
          f"   {os.environ.get('TESTLAB_WATCH', 'testlab watch')}\n", file=sys.stderr, flush=True)


def ask(question: str) -> str:
    """One line from the person. Without a terminal there is nobody to ask."""
    if not sys.stdin.isatty():
        raise Stop(f"There is no terminal to ask on. Needed: {question}")
    return input(f"   {question}: ").strip()


def ask_secret(question: str) -> str:
    """Like ask(), but nothing typed or pasted is shown."""
    if not sys.stdin.isatty():
        raise Stop(f"There is no terminal to ask on. Needed: {question}")
    return getpass.getpass(f"   {question}: ").strip()


def choose(labels: list[str], default: int | None = None) -> int:
    """Which of a numbered list the person wants, counted from 0. Enter takes the default, if there is one."""
    for number, label in enumerate(labels, 1):
        note(f"{number:>4}. {label}")
    hint = "" if default is None else f" (Enter for {default + 1})"
    while True:
        answer = ask(f"Number{hint}")
        if not answer and default is not None:
            return default
        if answer.isdecimal() and 1 <= int(answer) <= len(labels):
            return int(answer) - 1
        note(f"Type a number from 1 to {len(labels)}.")
