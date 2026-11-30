"""Plan model: steps made of actions, a resumable state file and the executor.

Every action can ``describe()`` itself as the commands it would run; --dry-run
prints exactly those and runs nothing. Phone commands are linted by the
partition guard both when they are described and when they run, so a plan that
would write a forbidden partition fails even in a dry run.
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import io
import json
import lzma
import os
import shutil
import subprocess
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import safety
from .transport import PhoneError, q, send_stream

CHUNK = 1 << 20


class InstallError(Exception):
    pass


def render(text: str, ctx: "Context") -> str:
    """Replace @@name@@ placeholders from ctx.vars (``<name>`` in a dry run)."""
    out = text
    while "@@" in out:
        a = out.find("@@")
        b = out.find("@@", a + 2)
        if b < 0:
            break
        key = out[a + 2:b]
        if not key.replace("_", "").isalnum():
            break
        val = ctx.vars.get(key)
        if val is None:
            if not ctx.dry_run:
                raise InstallError(f"internal: no value for {key}")
            val = f"<{key}>"
        out = out[:a] + str(val) + out[b + 2:]
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


# --- state ---------------------------------------------------------------------

class State:
    """backup/installer/state.json: which steps are done, per install."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data = {"install_id": None, "fingerprint": None, "done": [], "values": {}}
        if path and path.exists():
            self.data.update(json.loads(path.read_text()))

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1))
            tmp.replace(self.path)

    def done(self, step_id: str) -> bool:
        return step_id in self.data["done"]

    def mark(self, step_id: str) -> None:
        if step_id not in self.data["done"]:
            self.data["done"].append(step_id)
            self.save()

    def reset(self, install_id: str, fingerprint: str) -> None:
        self.data = {"install_id": install_id, "fingerprint": fingerprint, "done": [], "values": {}}
        self.save()


# --- context -------------------------------------------------------------------

@dataclass
class Context:
    cfg: object
    log: object
    dry_run: bool
    state: State
    adb: object = None
    telnet: object = None
    ssh: object = None
    vars: dict = field(default_factory=dict)
    secrets: dict = field(default_factory=dict)   # never logged or printed
    background: list = field(default_factory=list)

    def phone(self, via: str):
        return {"adb": self.adb, "telnet": self.telnet, "ssh": self.ssh}[via]


# --- tar sources -----------------------------------------------------------------

class TarSource:
    label = "tar"

    def describe(self) -> str:
        raise NotImplementedError

    def prepare(self, ctx: Context) -> None:
        pass

    def chunks(self, ctx: Context) -> Iterable[bytes]:
        raise NotImplementedError


def open_decompressed(path: Path):
    """File object with the plain tar stream of a .tar/.tar.gz/.tar.xz/.tar.bz2/.tar.zst."""
    name = path.name
    if name.endswith((".gz", ".tgz")):
        return gzip.open(path, "rb")
    if name.endswith((".xz", ".txz")):
        return lzma.open(path, "rb")
    if name.endswith((".bz2", ".tbz2")):
        return bz2.open(path, "rb")
    if name.endswith((".zst", ".tzst")):
        try:
            from compression import zstd  # Python 3.14+
            return zstd.open(path, "rb")
        except ImportError:
            if not shutil.which("zstd"):
                raise InstallError("a .zst tarball needs Python 3.14+ or the zstd tool")
            p = subprocess.Popen(["zstd", "-dc", str(path)], stdout=subprocess.PIPE)
            return p.stdout
    if name.endswith(".tar"):
        return open(path, "rb")
    raise InstallError(f"unknown tarball type: {name} (want .tar, .tar.gz, .tar.xz, .tar.bz2, .tar.zst)")


def decompress_cmd(path: Path) -> str:
    n = path.name
    for ext, tool in ((".gz", "gzip"), (".tgz", "gzip"), (".xz", "xz"), (".txz", "xz"),
                      (".bz2", "bzip2"), (".zst", "zstd"), (".tzst", "zstd")):
        if n.endswith(ext):
            return f"{tool} -dc {q(str(path))}"
    return f"cat {q(str(path))}"


class FileTar(TarSource):
    """A rootfs tarball, decompressed on the PC (busybox tar only needs plain tar)."""

    def __init__(self, path_fn: Callable[[Context], Path], label="rootfs"):
        self.path_fn = path_fn
        self.label = label

    def describe(self, ctx=None) -> str:
        p = self.path_fn(ctx) if ctx else "<rootfs tarball>"
        return decompress_cmd(Path(str(p)))

    def chunks(self, ctx):
        with open_decompressed(self.path_fn(ctx)) as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                yield chunk


@dataclass
class TarEntry:
    """One source in a generated tar: a file or a directory tree, or inline bytes."""
    arcname: str
    src: Path | None = None
    data: bytes | None = None          # inline content (not a secret)
    mode: int | None = None
    is_dir: bool = False
    optional: bool = False


class DirTar(TarSource):
    """A tar built on the PC from repo files; owned by root, no directory entries
    for existing system dirs (so /etc, /usr keep their modes)."""

    def __init__(self, label: str, entries_fn: Callable[[Context], list[TarEntry]]):
        self.label = label
        self.entries_fn = entries_fn
        self._file: Path | None = None

    def describe(self, ctx=None) -> str:
        parts = []
        for e in self.entries_fn(ctx):
            if e.data is not None:
                parts.append(f"{e.arcname} (generated)")
            elif e.is_dir and e.src is None:
                parts.append(f"{e.arcname}/ (mode {oct(e.mode or 0o755)})")
            else:
                parts.append(f"{e.src} -> /{e.arcname}")
        return f"tar of [{'; '.join(parts)}] (root:root)"

    @staticmethod
    def _root(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = "root"
        return ti

    def build(self, ctx: Context, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(out, "w", format=tarfile.GNU_FORMAT) as tf:
            for e in self.entries_fn(ctx):
                if e.data is not None:
                    ti = self._root(tarfile.TarInfo(e.arcname))
                    ti.size = len(e.data)
                    ti.mode = e.mode or 0o644
                    ti.mtime = int(time.time())
                    tf.addfile(ti, io.BytesIO(e.data))
                elif e.is_dir and e.src is None:
                    ti = self._root(tarfile.TarInfo(e.arcname))
                    ti.type = tarfile.DIRTYPE
                    ti.mode = e.mode or 0o755
                    ti.mtime = int(time.time())
                    tf.addfile(ti)
                else:
                    src = Path(e.src)
                    if not src.exists():
                        if e.optional:
                            continue
                        raise InstallError(f"missing {src}")
                    if src.is_file():
                        ti = self._root(tf.gettarinfo(str(src), e.arcname))
                        if e.mode is not None:
                            ti.mode = e.mode
                        with open(src, "rb") as fh:
                            tf.addfile(ti, fh)
                        continue
                    for root, dirs, files in os.walk(src):
                        dirs.sort()
                        rel = os.path.relpath(root, src)
                        for name in sorted(files) + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
                            p = os.path.join(root, name)
                            arc = os.path.normpath(os.path.join(e.arcname, rel, name))
                            ti = self._root(tf.gettarinfo(p, arc))
                            if ti.isreg():
                                with open(p, "rb") as fh:
                                    tf.addfile(ti, fh)
                            else:
                                tf.addfile(ti)
        return out

    def prepare(self, ctx):
        cache = Path(ctx.cfg.cache_dir)
        self._file = self.build(ctx, cache / f"{self.label}.tar")

    def chunks(self, ctx):
        with open(self._file, "rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                yield chunk


# --- actions -------------------------------------------------------------------

class Action:
    def describe(self, ctx: Context) -> list[str]:
        raise NotImplementedError

    def run(self, ctx: Context) -> None:
        raise NotImplementedError


class Note(Action):
    def __init__(self, text):
        self.text = text

    def describe(self, ctx):
        return [f"# {render(self.text, ctx)}"]

    def run(self, ctx):
        pass


class Py(Action):
    """A check or helper that runs in Python on the PC."""

    def __init__(self, desc: str, fn: Callable[[Context], None], dry_fn=None):
        self.desc, self.fn, self.dry_fn = desc, fn, dry_fn

    def describe(self, ctx):
        if ctx.dry_run and self.dry_fn:
            self.dry_fn(ctx)
        return [f"# {render(self.desc, ctx)}"]

    def run(self, ctx):
        self.fn(ctx)


class Local(Action):
    """A command on the PC."""

    def __init__(self, argv: list[str], cwd=None, env: dict | None = None, check=True):
        self.argv, self.cwd, self.env, self.check = argv, cwd, env or {}, check

    def describe(self, ctx):
        env = " ".join(f"{k}={q(render(v, ctx))}" for k, v in self.env.items())
        cmd = " ".join(q(render(a, ctx)) for a in self.argv)
        cwd = f"(cd {q(str(self.cwd))} && " if self.cwd else ""
        return [f"$ {cwd}{env + ' ' if env else ''}{cmd}{')' if cwd else ''}"]

    def run(self, ctx):
        argv = [render(a, ctx) for a in self.argv]
        env = dict(os.environ, **{k: render(v, ctx) for k, v in self.env.items()})
        ctx.log.debug(f"$ {' '.join(argv)}")
        p = subprocess.Popen(argv, cwd=self.cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace")
        for line in p.stdout:
            ctx.log.info("    " + line.rstrip())
        rc = p.wait()
        if self.check and rc != 0:
            raise InstallError(f"command failed (rc={rc}): {' '.join(argv)}")


class Phone(Action):
    """A shell command on the phone: via adb (TWRP), telnet (initramfs) or ssh (Linux)."""

    PREFIX = {"adb": "[twrp] adb shell", "telnet": "[initramfs 172.16.42.1]",
              "ssh": "[phone ssh root@172.16.42.1]"}

    def __init__(self, via: str, cmd: str, timeout=900, check=True, capture: str | None = None,
                 stdin_secret: str | None = None):
        self.via, self.cmd, self.timeout, self.check = via, cmd, timeout, check
        self.capture, self.stdin_secret = capture, stdin_secret

    def describe(self, ctx):
        cmd = render(self.cmd, ctx)
        safety.lint_phone_command(cmd)
        stdin = f"  < <{self.stdin_secret}, not shown>" if self.stdin_secret else ""
        return [f"{self.PREFIX[self.via]} $ {cmd}{stdin}"]

    def run(self, ctx):
        cmd = render(self.cmd, ctx)
        t = ctx.phone(self.via)
        if self.stdin_secret:
            if self.via != "ssh":
                raise InstallError("secrets can only be sent over ssh")
            rc, out = t.run(cmd, timeout=self.timeout, check=self.check,
                            stdin=ctx.secrets[self.stdin_secret].encode())
        elif self.via == "adb":
            rc, out = t.shell(cmd, check=self.check, timeout=self.timeout)
        else:
            rc, out = t.run(cmd, timeout=self.timeout, check=self.check)
        for line in out.rstrip().splitlines()[-40:]:
            ctx.log.info("    " + line)
        if self.capture:
            ctx.vars[self.capture] = out.strip()


class PushTar(Action):
    """Send a tar stream to the phone, check its sha256 there, then unpack it.

    initramfs: ``nc -l -p PORT > file`` on the phone, like ``nc -N`` in INSTALL.md.
    ssh:       ``ssh ... 'cat > file'``.
    ``marker`` (a phone path) makes it idempotent: present -> skipped.
    """

    def __init__(self, via: str, source: TarSource, dest: str, name: str,
                 tmp: str, marker: str | None = None, port=1234):
        self.via, self.source, self.dest, self.name = via, source, dest, name
        self.tmp, self.marker, self.port = tmp, marker, port

    def _cmds(self, ctx):
        f = f"{self.tmp}/{self.name}.tar"
        dest = render(self.dest, ctx)
        marker = render(self.marker, ctx) if self.marker else None
        if self.via == "telnet":
            recv = (f"mkdir -p {self.tmp} && rm -f {f} {f}.rc && "
                    f"( nc -l -p {self.port} > {f}; echo $? > {f}.rc ) </dev/null >/dev/null 2>&1 &")
        else:
            recv = f"mkdir -p {self.tmp} && cat > {f}"
        check = f"sha256sum {f}"
        unpack = f"mkdir -p {dest} && tar -xpf {f} -C {dest} && rm -f {f} {f}.rc"
        if marker:
            unpack += f" && mkdir -p $(dirname {marker}) && touch {marker}"
        return f, recv, check, unpack, marker

    def describe(self, ctx):
        f, recv, check, unpack, marker = self._cmds(ctx)
        p = Phone.PREFIX[self.via]
        lines = []
        if marker:
            lines.append(f"{p} $ test -e {marker}   # already done -> skip")
        if self.via == "telnet":
            lines += [f"{p} $ {recv}",
                      f"$ {self.source.describe(ctx)} | nc -N {ctx.cfg.phone_ip} {self.port}   # sent by the installer, sha256 computed while sending"]
        else:
            lines += [f"$ {self.source.describe(ctx)} | ssh root@{ctx.cfg.phone_ip} {q(recv)}"]
        lines += [f"{p} $ {check}   # must match the sha256 of the sent stream",
                  f"{p} $ {unpack}"]
        for c in (recv, check, unpack):
            safety.lint_phone_command(c)
        return lines

    def run(self, ctx):
        t = ctx.phone(self.via)
        f, recv, check, unpack, marker = self._cmds(ctx)
        if marker:
            rc, _ = t.run(f"test -e {marker}", check=False)
            if rc == 0:
                ctx.log.info(f"    {self.name}: already on the phone, skipping")
                return
        self.source.prepare(ctx)
        h = hashlib.sha256()
        sent = [0]

        def counted():
            last = time.time()
            for chunk in self.source.chunks(ctx):
                h.update(chunk)
                sent[0] += len(chunk)
                if time.time() - last > 5:
                    ctx.log.info(f"    {self.name}: {sent[0] >> 20} MiB sent")
                    last = time.time()
                yield chunk

        if self.via == "telnet":
            t.run(recv)
            send_stream(ctx.cfg.phone_ip, self.port, counted(), ctx.log)
            for _ in range(120):
                rc, out = t.run(f"cat {f}.rc 2>/dev/null", check=False)
                if out.strip():
                    break
                time.sleep(0.5)
            if out.strip() != "0":
                raise PhoneError(f"{self.name}: receiving on the phone failed (nc rc={out.strip() or '?'})")
        else:
            t.send_stream(recv, counted())
        _, out = t.run(check)
        phone_sha = out.split()[0] if out.split() else ""
        if phone_sha != h.hexdigest():
            raise PhoneError(f"{self.name}: sha256 mismatch after transfer (sent {h.hexdigest()}, phone has {phone_sha})")
        ctx.log.info(f"    {self.name}: {sent[0] >> 20} MiB, sha256 ok")
        t.run(unpack, timeout=3600)


# --- steps and executor --------------------------------------------------------------

PHASES = {"pc": "PC", "twrp": "Phone in TWRP", "initramfs": "Phone in the mainline initramfs",
          "linux": "Phone in the installed system", "done": "Finish"}


@dataclass
class Step:
    id: str
    title: str
    phase: str
    actions: list
    always: bool = False          # run even if the state file says done (checks, waits)
    local: bool = False           # PC-only: safe to re-run even after its phase is finished
    skip: Callable[[Context], str | None] | None = None   # returns a reason to skip


class Executor:
    def __init__(self, ctx: Context):
        self.ctx = ctx

    def run(self, steps: list[Step], on_step=None) -> None:
        ctx = self.ctx
        phase = None
        # A finished phase's always-steps (connect/wait) need the phone in that
        # mode; skip them when resuming later. PC-only steps still run.
        finished = {}
        for s in steps:
            if not s.always:
                finished[s.phase] = finished.get(s.phase, True) and ctx.state.done(s.id)
        try:
            for n, step in enumerate(steps, 1):
                if step.phase != phase:
                    phase = step.phase
                    ctx.log.info(f"\n######## {PHASES.get(phase, phase)} ########")
                head = f"[{n}/{len(steps)}] {step.title}  ({step.id})"
                if not ctx.dry_run and ((not step.always and ctx.state.done(step.id)) or
                                        (step.always and not step.local and finished.get(step.phase))):
                    ctx.log.info(f"{head}: done earlier, skipping")
                    continue
                if step.skip and ctx.dry_run:
                    why = step.skip(ctx)
                    if why:
                        ctx.log.info(f"{head}\n  # (a real run would skip this now: {why})")
                        continue
                if step.skip and not ctx.dry_run:
                    why = step.skip(ctx)
                    if why:
                        ctx.log.info(f"{head}: skipped ({why})")
                        ctx.state.mark(step.id)
                        continue
                ctx.log.info(f"\n{head}")
                if on_step:
                    on_step(n, len(steps), step)
                for a in step.actions:
                    for line in a.describe(ctx):
                        ctx.log.info("  " + line)
                    if not ctx.dry_run:
                        a.run(ctx)
                if not ctx.dry_run and not step.always:
                    ctx.state.mark(step.id)
        finally:
            for p in ctx.background:
                try:
                    p.terminate()
                except Exception:
                    pass
