"""How the installer talks to the phone.

- TWRP: ``adb`` (shell, exec-out for raw reads, push).
- Our initramfs: busybox telnetd on 172.16.42.1:23 (root shell, no login) for
  commands, plus ``nc -l`` on the phone for bulk data, as in docs/INSTALL.md.
  Python's telnetlib is gone since 3.13, so this is a tiny client of our own.
- The installed Arch system: ``ssh root@172.16.42.1`` with the user's key.

Every command goes through ``safety.lint_phone_command`` first, and commands
that use ``a23_guard`` get the guard function prepended.
"""

from __future__ import annotations

import re
import secrets
import shlex
import socket
import subprocess
import time

from . import safety


class PhoneError(Exception):
    pass


def with_guard(cmd: str) -> str:
    safety.lint_phone_command(cmd)
    if "a23_guard" in cmd:
        return safety.GUARD_SH + "\n" + cmd
    return cmd


# --- adb ---------------------------------------------------------------------

class Adb:
    def __init__(self, log, serial: str | None = None):
        self.log = log
        self.serial = serial

    def argv(self, *args: str) -> list[str]:
        base = ["adb"]
        if self.serial:
            base += ["-s", self.serial]
        return base + list(args)

    def shell(self, cmd: str, check=True, timeout=600) -> tuple[int, str]:
        full = with_guard(cmd) + '\necho "@@RC=$?"'
        p = subprocess.run(self.argv("shell", full), capture_output=True, text=True,
                           timeout=timeout)
        out = p.stdout
        m = re.search(r"@@RC=(\d+)\s*$", out)
        rc = int(m.group(1)) if m else (p.returncode or 255)
        out = out[:m.start()] if m else out
        self.log.debug(f"adb shell rc={rc}\n{out}{p.stderr}")
        if check and rc != 0:
            raise PhoneError(f"adb shell failed (rc={rc}): {cmd.splitlines()[-1][:200]}\n{out[-2000:]}{p.stderr[-1000:]}")
        return rc, out

    def exec_out_to_file(self, cmd: str, path, timeout=7200) -> None:
        safety.lint_phone_command(cmd)
        with open(path, "wb") as fh:
            p = subprocess.run(self.argv("exec-out", cmd), stdout=fh, stderr=subprocess.PIPE,
                               timeout=timeout)
        if p.returncode != 0:
            raise PhoneError(f"adb exec-out failed: {cmd}\n{p.stderr.decode(errors='replace')}")

    def push(self, local, remote, timeout=1800) -> None:
        p = subprocess.run(self.argv("push", str(local), remote), capture_output=True, text=True,
                           timeout=timeout)
        self.log.debug(p.stdout + p.stderr)
        if p.returncode != 0:
            raise PhoneError(f"adb push failed: {p.stderr.strip()}")


# --- telnet (initramfs) --------------------------------------------------------

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240


class Telnet:
    """Minimal telnet client for busybox telnetd running /bin/sh."""

    def __init__(self, log, host="172.16.42.1", port=23):
        self.log = log
        self.host, self.port = host, port
        self.sock: socket.socket | None = None
        self._buf = b""

    def connect(self, timeout=5.0) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.sock.settimeout(0.5)
        time.sleep(0.5)
        self._drain()
        # Make the shell quiet and predictable.
        self._send("stty -echo 2>/dev/null; PS1=''; PS2=''; export PS1 PS2\n")
        time.sleep(0.3)
        self._drain()

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def _send(self, text: str) -> None:
        assert self.sock is not None
        self.sock.sendall(text.encode().replace(b"\xff", b"\xff\xff"))

    def _filter(self, data: bytes) -> bytes:
        """Strip telnet negotiation; refuse every option the server offers."""
        out = bytearray()
        i = 0
        while i < len(data):
            b = data[i]
            if b != IAC:
                out.append(b)
                i += 1
                continue
            if i + 1 >= len(data):
                break
            cmd = data[i + 1]
            if cmd == IAC:
                out.append(IAC)
                i += 2
            elif cmd in (DO, DONT, WILL, WONT) and i + 2 < len(data):
                opt = data[i + 2]
                if cmd == DO:
                    self.sock.sendall(bytes([IAC, WONT, opt]))
                elif cmd == WILL:
                    self.sock.sendall(bytes([IAC, DONT, opt]))
                i += 3
            elif cmd == SB:
                j = data.find(bytes([IAC, SE]), i)
                i = len(data) if j < 0 else j + 2
            else:
                i += 2
        return bytes(out)

    def _read(self) -> bytes:
        try:
            data = self.sock.recv(65536)
        except socket.timeout:
            return b""
        if data == b"":
            raise PhoneError("telnet connection closed by the phone")
        return self._filter(data)

    def _drain(self) -> None:
        while self._read():
            pass

    def run(self, cmd: str, timeout=600, check=True) -> tuple[int, str]:
        full = with_guard(cmd)
        if len(full) > 3500:
            raise PhoneError("command too long for the telnet tty line buffer")
        if self.sock is None:
            self.connect()
        tok = secrets.token_hex(6)
        # The markers are built by printf so the echoed command line never matches.
        line = (f"printf '\\n@@B%s\\n' {tok}; ( {full}\n) 2>&1; _r=$?; "
                f"printf '\\n@@E%s %d\\n' {tok} $_r\n")
        self._send(line)
        deadline = time.time() + timeout
        acc = b""
        end = re.compile(rb"\n@@E" + tok.encode() + rb" (\d+)\r?\n")
        while True:
            acc += self._read()
            m = end.search(acc)
            if m:
                break
            if time.time() > deadline:
                raise PhoneError(f"timeout after {timeout}s: {cmd[:200]}")
        text = acc.decode(errors="replace").replace("\r", "")
        b = text.find(f"@@B{tok}\n")
        body = text[b + len(tok) + 4:] if b >= 0 else text
        body = body[:body.rfind(f"\n@@E{tok}")]
        rc = int(m.group(1))
        self.log.debug(f"telnet rc={rc}\n{body}")
        if check and rc != 0:
            raise PhoneError(f"phone command failed (rc={rc}): {cmd[:300]}\n{body[-2000:]}")
        return rc, body


def send_stream(host: str, port: int, chunks, log, connect_timeout=30.0) -> None:
    """Like ``nc -N host port < data``: send, half-close, wait for the phone to close."""
    deadline = time.time() + connect_timeout
    while True:
        try:
            s = socket.create_connection((host, port), timeout=5)
            break
        except OSError:
            if time.time() > deadline:
                raise PhoneError(f"could not connect to {host}:{port} (is nc listening?)")
            time.sleep(0.5)
    with s:
        s.settimeout(120)
        for chunk in chunks:
            s.sendall(chunk)
        s.shutdown(socket.SHUT_WR)
        s.settimeout(300)
        while s.recv(4096):
            pass


# --- ssh (installed system) ---------------------------------------------------

class Ssh:
    def __init__(self, log, host="172.16.42.1", known_hosts=None, identity=None, user="root"):
        self.log = log
        self.host, self.user = host, user
        self.known_hosts = known_hosts
        self.identity = identity

    def opts(self) -> list[str]:
        o = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
             "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=15"]
        if self.known_hosts:
            o += ["-o", f"UserKnownHostsFile={self.known_hosts}"]
        if self.identity:
            o += ["-i", str(self.identity), "-o", "IdentitiesOnly=yes"]
        return o

    def argv(self, cmd: str | None = None, extra: list[str] | None = None) -> list[str]:
        a = ["ssh", *self.opts(), *(extra or []), f"{self.user}@{self.host}"]
        if cmd is not None:
            a.append(cmd)
        return a

    def run(self, cmd: str, timeout=3600, check=True, stdin: bytes | None = None) -> tuple[int, str]:
        full = with_guard(cmd)
        p = subprocess.run(self.argv(full), input=stdin, capture_output=True, timeout=timeout)
        out = (p.stdout + p.stderr).decode(errors="replace")
        self.log.debug(f"ssh rc={p.returncode}\n{out}")
        if check and p.returncode != 0:
            raise PhoneError(f"ssh command failed (rc={p.returncode}): {cmd[:300]}\n{out[-3000:]}")
        return p.returncode, out

    def send_stream(self, remote_cmd: str, chunks, timeout=7200) -> None:
        safety.lint_phone_command(remote_cmd)
        p = subprocess.Popen(self.argv(remote_cmd), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for chunk in chunks:
                p.stdin.write(chunk)
            p.stdin.close()
            out = p.stdout.read().decode(errors="replace")
            rc = p.wait(timeout=timeout)
        except BaseException:
            p.kill()
            raise
        if rc != 0:
            raise PhoneError(f"ssh upload failed (rc={rc}): {out[-2000:]}")


def q(s: str) -> str:
    return shlex.quote(s)
