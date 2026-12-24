"""Messages, questions and the one exception every other file here uses."""

import getpass
import os
import sys


class Stop(Exception):
    """Something the person has to put right. Shown as a message, not a traceback."""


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
