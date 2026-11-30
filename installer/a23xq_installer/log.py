"""Log file with redaction of device identifiers and secrets.

The log lives in backup/installer/ (gitignored). Even so, it never contains the
adb serial, MAC addresses, IMEI-like numbers or the user's password: they are
replaced before anything is written or printed.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

_PATTERNS = [
    (re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"), "<mac>"),
    (re.compile(r"\bR5C[A-Z0-9]{8}\b"), "<serial>"),            # Samsung serials
    (re.compile(r"(?<!\d)\d{15}(?!\d)"), "<imei?>"),            # IMEI-shaped numbers
    (re.compile(r"(androidboot\.serialno=)\S+"), r"\1<serial>"),
    (re.compile(r"(ro\.(?:boot\.)?serialno[=\]: \[]+)[A-Za-z0-9]+"), r"\1<serial>"),
]


class Log:
    def __init__(self, path: Path | None, echo=True, stream=None):
        self.path = path
        self.echo = echo
        self.stream = stream or sys.stdout
        self._secrets: dict[str, str] = {}
        self._fh = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(path, "a", encoding="utf-8")
            self._fh.write(f"\n==== a23xq-install {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n")

    def secret(self, value: str | None, label: str = "redacted") -> None:
        """Never print or log ``value``."""
        if value and len(value) >= 3:
            self._secrets[value] = f"<{label}>"

    def redact(self, text: str) -> str:
        for value, label in sorted(self._secrets.items(), key=lambda kv: -len(kv[0])):
            text = text.replace(value, label)
        for pat, rep in _PATTERNS:
            text = pat.sub(rep, text)
        return text

    def _write(self, text: str, to_screen: bool) -> None:
        text = self.redact(text)
        if self._fh:
            self._fh.write(text + "\n")
            self._fh.flush()
        if to_screen and self.echo:
            print(text, file=self.stream, flush=True)

    def info(self, msg: str) -> None:
        self._write(msg, True)

    def debug(self, msg: str) -> None:
        self._write(msg, False)

    def warn(self, msg: str) -> None:
        self._write(f"WARNING: {msg}", True)

    def error(self, msg: str) -> None:
        self._write(f"ERROR: {msg}", True)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
