"""Front ends: dialog or whiptail when available, plain prompts otherwise.

Both dialog and whiptail are small C programs packaged everywhere (nixpkgs:
`dialog`, `newt`), so the installer has no Python dependencies.
"""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys


class Cancelled(Exception):
    pass


class PlainUI:
    name = "plain"

    def msg(self, title, text):
        print(f"\n== {title} ==\n{text}\n")
        input("[Enter] to continue ")

    def yesno(self, title, text, default=True) -> bool:
        print(f"\n== {title} ==\n{text}")
        a = input(f"[{'Y/n' if default else 'y/N'}] ").strip().lower()
        return default if not a else a.startswith("y")

    def menu(self, title, text, items, default=None) -> str:
        print(f"\n== {title} ==\n{text}")
        for i, (tag, label) in enumerate(items, 1):
            star = " (default)" if tag == default else ""
            print(f"  {i}) {label}{star}")
        while True:
            a = input("choice: ").strip()
            if not a and default:
                return default
            if a.isdigit() and 1 <= int(a) <= len(items):
                return items[int(a) - 1][0]
            if a in [t for t, _ in items]:
                return a

    def input(self, title, text, default="") -> str:
        a = input(f"\n== {title} ==\n{text}\n[{default}] ").strip()
        return a or default

    def password(self, title, text) -> str:
        print(f"\n== {title} ==\n{text}")
        return getpass.getpass("> ")

    def checklist(self, title, text, items) -> set[str]:
        """items: (tag, label, on)"""
        chosen = {t for t, _, on in items if on}
        print(f"\n== {title} ==\n{text}")
        for tag, label, on in items:
            if self.yesno(tag, label, default=on):
                chosen.add(tag)
            else:
                chosen.discard(tag)
        return chosen


def reflow(text: str) -> str:
    """Join hard-wrapped lines so dialog/whiptail can wrap them to the box.
    Blank lines and lines starting a list item ("- ") start a new line."""
    out: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("- ") or not out or not out[-1]:
            out.append(s)
        elif out[-1].endswith("-") and not out[-1].endswith(" -"):
            out[-1] += s            # a word split across lines ("msm-firmware-\nloader")
        else:
            out[-1] += " " + s
    return "\n".join(out)


class DialogUI(PlainUI):
    def __init__(self, prog):
        self.prog = prog
        self.name = os.path.basename(prog)

    def _run(self, args) -> tuple[int, str]:
        # dialog/whiptail draw on the terminal and print the answer on stderr.
        p = subprocess.run([self.prog, "--title", args[0], *args[1:]], stderr=subprocess.PIPE, text=True)
        return p.returncode, p.stderr.strip()

    def _size(self):
        cols, rows = shutil.get_terminal_size((80, 24))
        return str(max(rows - 4, 10)), str(max(cols - 6, 50))

    def msg(self, title, text):
        h, w = self._size()
        self._run([title, "--msgbox", reflow(text), h, w])

    def yesno(self, title, text, default=True) -> bool:
        h, w = self._size()
        extra = [] if default else ["--defaultno"]
        rc, _ = self._run([title, *extra, "--yesno", text, h, w])
        return rc == 0

    def menu(self, title, text, items, default=None) -> str:
        h, w = self._size()
        extra = ["--default-item", default] if default else []
        flat = [x for tag, label in items for x in (tag, label)]
        rc, out = self._run([title, *extra, "--menu", text, h, w, str(len(items)), *flat])
        if rc != 0:
            raise Cancelled()
        return out

    def input(self, title, text, default="") -> str:
        h, w = self._size()
        rc, out = self._run([title, "--inputbox", text, h, w, default])
        if rc != 0:
            raise Cancelled()
        return out

    def password(self, title, text) -> str:
        h, w = self._size()
        rc, out = self._run([title, "--passwordbox", text, h, w])
        if rc != 0:
            raise Cancelled()
        return out

    def checklist(self, title, text, items) -> set[str]:
        h, w = self._size()
        flat = [x for tag, label, on in items for x in (tag, label, "on" if on else "off")]
        args = [title, "--separate-output"] if self.name == "dialog" else [title, "--separate-output"]
        rc, out = self._run([*args, "--checklist", text, h, w, str(len(items)), *flat])
        if rc != 0:
            raise Cancelled()
        return {l.strip().strip('"') for l in out.splitlines() if l.strip()}


def pick(force_plain=False):
    if not force_plain and sys.stdin.isatty() and sys.stdout.isatty():
        for prog in ("dialog", "whiptail"):
            path = shutil.which(prog)
            if path:
                return DialogUI(path)
    return PlainUI()
