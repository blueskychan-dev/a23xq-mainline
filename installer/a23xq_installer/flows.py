"""The install plan: docs/INSTALL.md turned into steps.

Phases:
  pc         check tools, fetch + verify the rootfs, check the boot image
  twrp       backups (section 1), stock dtb, firmware images, flash boot (section 3)
  initramfs  format userdata, unpack rootfs, modules, overlay (section 4)
  linux      distro stage B over SSH (section 5), e.g. Arch packages and setup
  done       next steps
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import socket
import subprocess
import tarfile
import time
import urllib.request
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from . import safety
from .engine import (Action, DirTar, FileTar, InstallError, Local, Note, Phone, PushTar, Py,
                     Step, TarEntry, open_decompressed, render, sha256_file)
from .transport import q

# docs/INSTALL.md section 1. Read-only: these are backed up, never written.
BACKUP_PARTITIONS = ["boot", "vendor_boot", "dtbo", "vbmeta", "efs", "sec_efs", "persist",
                     "modemst1", "modemst2", "fsg", "fsc"]
# Firmware sources for scripts/pull-firmware.sh (FW_IMAGES mode). persist comes from the backups.
FIRMWARE_PARTITIONS = ["modem", "apnhlos", "dsp", "super"]
BOOT_MAX = 96 * 1024 * 1024      # boot partition size on a23xq (mkboot.sh)
DEVICE_NAMES = ("a23xq",)        # ro.product.device in TWRP


@dataclass
class Config:
    repo: Path
    distro: str = "arch"
    shell: str = "phosh"
    rootfs_file: Path | None = None
    rootfs_url: str | None = None
    rootfs_sha256: str | None = None
    boot_image: Path | None = None
    build_boot: bool = False
    kernel_release: str | None = None
    modules_dir: Path | None = None     # tree made by modules_install (has lib/modules/<release>)
    ssh_pubkey: str | None = None
    ssh_identity: Path | None = None
    firmware: bool = True
    refresh_firmware: bool = False
    macs: bool = True
    sensors: bool = False
    proxy: bool = True
    skip_backups: bool = False
    phone_ip: str = "172.16.42.1"
    nc_port: int = 1234
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.repo = Path(self.repo).resolve()
        if self.boot_image is None:
            self.boot_image = self.repo / "out/boot-mainline.img"

    @property
    def state_dir(self) -> Path:
        return self.repo / "backup/installer"

    @property
    def cache_dir(self) -> Path:
        return self.state_dir / "cache"

    @property
    def backup_dir(self) -> Path:
        return self.repo / "backup/a23-backup"

    @property
    def raw_fw_dir(self) -> Path:
        return self.repo / "backup/stock-fw/raw"

    def modules_root(self, rel: str | None = None) -> Path:
        """lib/modules directory to install from. mkboot.sh writes out/modules by
        default, but MODOUT= can put a build elsewhere (out/modules-*), so pick
        the tree that holds the requested release."""
        if self.modules_dir:
            return Path(self.modules_dir) / "lib/modules"
        default = self.repo / "out/modules/lib/modules"
        if rel and not (default / rel).is_dir():
            for d in sorted((self.repo / "out").glob("modules*/lib/modules")):
                if (d / rel).is_dir():
                    return d
        return default

    @property
    def firmware_tree(self) -> Path:
        return self.repo / "out/firmware/lib/firmware"

    @property
    def known_hosts(self) -> Path:
        return self.state_dir / "known_hosts"

    def fingerprint(self) -> str:
        src = str(self.rootfs_file or self.rootfs_url or "default")
        return hashlib.sha256(f"{self.distro}|{self.shell}|{src}".encode()).hexdigest()[:16]


def boot_image_release(path: Path) -> str | None:
    """Kernel release ("Linux version X") of the kernel inside a boot image."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if data[:8] != b"ANDROID!" or len(data) < 4096:
        return None
    ksize = int.from_bytes(data[8:12], "little")
    kernel = data[4096:4096 + ksize]
    if kernel[:2] == b"\x1f\x8b":
        try:
            kernel = zlib.decompressobj(31).decompress(kernel)
        except zlib.error:
            return None
    m = re.search(rb"Linux version (\S+)", kernel)
    return m.group(1).decode(errors="replace") if m else None


def detect_kernel_release(cfg: Config) -> str | None:
    """Release of the kernel that will boot: from the boot image if there is
    one (--build-boot rebuilds it, so then the newest modules tree)."""
    if cfg.kernel_release:
        return cfg.kernel_release
    if not cfg.build_boot and cfg.boot_image:
        rel = boot_image_release(cfg.boot_image)
        if rel:
            return rel
    root = cfg.modules_root()
    if not root.is_dir():
        return None
    rels = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    return rels[-1].name if rels else None


def modules_for(cfg: Config, rel: str | None) -> Path | None:
    """The modules directory for release rel, or None if there is none."""
    if not rel:
        return None
    d = cfg.modules_root(rel) / rel
    return d if d.is_dir() else None


def firmware_ready(cfg: Config) -> bool:
    return (cfg.firmware_tree / "qcom/sm6375/samsung/a23xq/modem.mbn").exists()


# --- preflight -----------------------------------------------------------------

@dataclass
class Check:
    name: str
    ok: bool
    required: bool
    note: str = ""


def preflight(cfg: Config, distro) -> list[Check]:
    w = shutil.which
    c = [
        Check("python3 >= 3.10", True, True),
        Check("adb", bool(w("adb")), True, "android-tools"),
        Check("ssh", bool(w("ssh")), distro.stage_b(cfg) != [], "openssh"),
        Check("nc (OpenBSD style)", bool(w("nc")), False,
              "optional: the installer streams data itself; handy for manual recovery"),
        Check("nix", bool(w("nix")), cfg.build_boot or (cfg.firmware and not firmware_ready(cfg)),
              "used by mkboot.sh and pull-firmware.sh"),
        Check("mkbootimg", bool(w("mkbootimg")), cfg.build_boot, "needed with --build-boot"),
        Check("unpack_bootimg", bool(w("unpack_bootimg")), cfg.build_boot and
              not (cfg.repo / "backup/a23xq-stock.dtb").exists(), "extracts the stock dtb"),
        Check("gpg", bool(w("gpg")), not cfg.rootfs_file and not cfg.rootfs_sha256,
              "verifies the downloaded rootfs signature"),
        Check("debugfs (e2fsprogs) or nix", bool(w("debugfs") or w("nix")), cfg.macs,
              "reads the factory MACs from the efs backup"),
        Check("tools/pil-squasher", os.access(cfg.repo / "tools/pil-squasher", os.X_OK), False,
              "built automatically from github.com/linux-msm/pil-squasher if missing"),
    ]
    rel = detect_kernel_release(cfg)
    mods = modules_for(cfg, rel)
    c.append(Check("kernel modules matching the boot image", mods is not None, not cfg.build_boot,
                   f"{rel}: {mods.relative_to(cfg.repo) if mods.is_relative_to(cfg.repo) else mods}" if mods else
                   f"none for {rel} in out/modules*/lib/modules (use --modules-dir)" if rel else
                   "run scripts/mkboot.sh or use --build-boot"))
    if not cfg.build_boot:
        c.append(Check("boot image", Path(cfg.boot_image).exists(), True, str(cfg.boot_image)))
    return c


def phone_mode(cfg: Config) -> str:
    """'twrp', 'initramfs', 'ssh' or 'none' (read-only probes)."""
    try:
        out = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10).stdout
        if re.search(r"\trecovery$", out, re.M):
            return "twrp"
    except (OSError, subprocess.TimeoutExpired):
        pass
    for port, mode in ((23, "initramfs"), (22, "ssh")):
        try:
            socket.create_connection((cfg.phone_ip, port), timeout=1).close()
            return mode
        except OSError:
            pass
    return "none"


# --- PC steps -------------------------------------------------------------------

def _download(url: str, dest: Path, log) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "a23xq-installer"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, time.time()
        for chunk in iter(lambda: r.read(1 << 20), b""):
            fh.write(chunk)
            done += len(chunk)
            if time.time() - last > 5:
                log.info(f"    {done >> 20}/{total >> 20} MiB")
                last = time.time()
    tmp.replace(dest)


def _gpg_verify(cfg, src, tarball: Path, sig: Path, log) -> None:
    home = cfg.state_dir / "gnupg"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    g = ["gpg", "--homedir", str(home), "--batch"]
    have = subprocess.run(g + ["--list-keys", src.gpg_fingerprint], capture_output=True)
    if have.returncode != 0:
        subprocess.run(g + ["--keyserver", "hkps://keyserver.ubuntu.com", "--recv-keys",
                            src.gpg_fingerprint], check=True)
    p = subprocess.run(g + ["--status-fd", "1", "--verify", str(sig), str(tarball)],
                       capture_output=True, text=True)
    if not re.search(rf"^\[GNUPG:\] VALIDSIG {src.gpg_fingerprint}\b", p.stdout, re.M) and \
            not re.search(rf"^\[GNUPG:\] VALIDSIG \S+ .* {src.gpg_fingerprint}$", p.stdout, re.M):
        raise InstallError(f"signature check failed for {tarball.name}:\n{p.stdout}{p.stderr}")
    log.info(f"    signature ok (key {src.gpg_fingerprint})")


def check_rootfs_init(path: Path) -> str | None:
    """The initramfs needs an executable /sbin/init reachable without leaving the rootfs."""
    links = {}
    with open_decompressed(path) as fh, tarfile.open(fileobj=fh, mode="r|") as tf:
        for ti in tf:
            name = ti.name.lstrip("./")
            if name in ("sbin/init", "sbin", "usr/sbin/init", "usr/bin/init", "bin", "usr/sbin"):
                links[name] = ti.linkname if ti.issym() else ("<file>" if ti.isfile() else "<dir>")
    if "sbin/init" not in links and not ("sbin" in links and links["sbin"].startswith(("usr/", "./usr"))):
        return "the tarball has no /sbin/init (the initramfs switch_root needs it)"
    target = links.get("sbin/init", "")
    if target.startswith("/"):
        return (f"/sbin/init is an absolute symlink ({target}); the initramfs checks it from outside "
                "the rootfs and will not find it")
    return None


def pc_steps(cfg: Config, distro) -> list[Step]:
    src = distro.rootfs_source(cfg)

    def fetch(ctx):
        if src.kind == "file":
            path = Path(src.path)
            if not path.exists():
                raise InstallError(f"rootfs tarball not found: {path}")
        else:
            cfg.cache_dir.mkdir(parents=True, exist_ok=True)
            path = cfg.cache_dir / src.filename
            sig = path.with_name(path.name + ".sig")
            if not path.exists():
                ctx.log.info(f"    downloading {src.url}")
                _download(src.url, path, ctx.log)
            if src.sig_url:
                if not sig.exists():
                    _download(src.sig_url, sig, ctx.log)
                if shutil.which("gpg"):
                    _gpg_verify(cfg, src, path, sig, ctx.log)
                elif not src.sha256:
                    raise InstallError("gpg is missing and no --rootfs-sha256 was given: cannot verify the rootfs")
        digest = sha256_file(path)
        if src.sha256 and digest.lower() != src.sha256.lower():
            raise InstallError(f"rootfs sha256 mismatch: expected {src.sha256}, got {digest}")
        ctx.log.info(f"    rootfs {path.name} sha256 {digest}")
        if distro.id == "generic":
            problem = check_rootfs_init(path)
            if problem:
                raise InstallError(problem)
        ctx.vars["rootfs_path"] = str(path)
        ctx.state.data["values"]["rootfs_path"] = str(path)
        ctx.state.save()

    if src.kind == "file":
        fetch_desc = f"use local rootfs {src.path}; sha256 " + (
            f"must equal {src.sha256}" if src.sha256 else "is printed (no pin given)")
    else:
        fetch_desc = (f"download {src.url} and {src.sig_url} to {cfg.cache_dir}; "
                      f"gpg --verify with key {src.gpg_fingerprint}")
    steps = [Step("rootfs-fetch", "Get and verify the root filesystem", "pc", [Py(fetch_desc, fetch)],
                  always=True, local=True)]
    if not cfg.build_boot:
        steps.append(Step("boot-check", "Check the boot image", "pc", [boot_check_action(cfg)],
                          always=True, local=True))
    if cfg.firmware and not firmware_ready(cfg) and not os.access(cfg.repo / "tools/pil-squasher", os.X_OK):
        s = cfg.state_dir / "src/pil-squasher"
        steps.append(Step("pil-squasher", "Build tools/pil-squasher (needed by pull-firmware.sh)", "pc", [
            Local(["git", "clone", "--depth", "1", "https://github.com/linux-msm/pil-squasher", str(s)],
                  check=False),
            Local(["nix", "shell", "nixpkgs#gcc", "nixpkgs#gnumake", "-c", "make", "-C", str(s)]),
            Local(["install", "-D", "-m", "755", str(s / "pil-squasher"), str(cfg.repo / "tools/pil-squasher")]),
        ]))
    return steps


def boot_check_action(cfg: Config) -> Action:
    def check(ctx):
        p = Path(cfg.boot_image)
        if not p.exists():
            raise InstallError(f"boot image not found: {p} (build it with scripts/mkboot.sh or --build-boot)")
        size = p.stat().st_size
        with open(p, "rb") as fh:
            head = fh.read(48)
        if head[:8] != b"ANDROID!":
            raise InstallError(f"{p} is not an Android boot image")
        if int.from_bytes(head[40:44], "little") != 2:
            raise InstallError(f"{p}: expected boot header v2 (mkboot.sh output)")
        if size > BOOT_MAX:
            raise InstallError(f"{p} is {size} bytes, larger than the 96 MiB boot partition")
        rel = detect_kernel_release(cfg)
        if not rel:
            raise InstallError("no kernel modules in out/modules/lib/modules (mkboot.sh makes them)")
        if not modules_for(cfg, rel):
            raise InstallError(f"the boot image runs {rel} but there are no modules for it in "
                               "out/modules*/lib/modules (pass --modules-dir)")
        ctx.vars["kernel_release"] = rel
        ctx.vars["boot_sha"] = sha256_file(p)
        ctx.vars["boot_size"] = str(size)
        ctx.log.info(f"    {p.name}: {size} bytes, sha256 {ctx.vars['boot_sha']}, modules {rel}")
    return Py(f"check {cfg.boot_image}: 'ANDROID!' magic, header v2, <= 96 MiB; record its sha256; "
              "kernel release from the image; matching modules must exist", check)


# --- TWRP steps ------------------------------------------------------------------

class AdbBackup(Action):
    """dd a partition to the PC over adb exec-out (read-only) and check its sha256."""

    def __init__(self, part: str, dest_dir: Path):
        self.part, self.dest_dir = part, Path(dest_dir)

    def _dev(self):
        return f"/dev/block/by-name/{self.part}"

    def describe(self, ctx):
        dd = f"dd if={self._dev()} bs=1048576 2>/dev/null"
        safety.lint_phone_command(dd)
        return [f"$ adb exec-out {q(dd)} > {self.dest_dir}/{self.part}.img",
                f"[twrp] adb shell $ sha256sum {self._dev()}   # must match; appended to SHA256SUMS"]

    def run(self, ctx):
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        img = self.dest_dir / f"{self.part}.img"
        sums = self.dest_dir / "SHA256SUMS"
        known = {}
        if sums.exists():
            for line in sums.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2:
                    known[parts[1]] = parts[0]
        if img.exists() and img.name in known:
            if sha256_file(img) == known[img.name]:
                ctx.log.info(f"    {img.name}: already backed up (sha256 ok), keeping it")
                return
            raise InstallError(f"{img} does not match its SHA256SUMS entry; move it away and re-run")
        _, out = ctx.adb.shell(f"sha256sum {self._dev()}")
        phone_sha = out.split()[0]
        tmp = img.with_suffix(".img.part")
        ctx.adb.exec_out_to_file(f"dd if={self._dev()} bs=1048576 2>/dev/null", tmp)
        local = sha256_file(tmp)
        if local != phone_sha:
            raise InstallError(f"{self.part}: sha256 mismatch (phone {phone_sha}, PC {local})")
        tmp.replace(img)
        with open(sums, "a") as fh:
            fh.write(f"{local}  {img.name}\n")
        ctx.log.info(f"    {img.name}: {img.stat().st_size >> 20} MiB, sha256 ok")


class FlashBoot(Action):
    """Write the boot image to the boot partition only, verifying before and after."""

    TMP = "/tmp/a23xq-boot.img"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        safety.check_write_target("boot")

    def _cmds(self):
        size = "@@boot_size@@"
        return {
            "current": f'a23_guard boot && head -c {size} "$A23_DEV_BOOT" | sha256sum',
            "pushed": f"sha256sum {self.TMP}",
            "write": (f'a23_guard boot && [ {size} -le "$(blockdev --getsize64 "$A23_DEV_BOOT")" ] && '
                      f'dd if={self.TMP} of="$A23_DEV_BOOT" bs=4096 conv=fsync && sync'),
            "verify": f'a23_guard boot && head -c {size} "$A23_DEV_BOOT" | sha256sum',
        }

    def describe(self, ctx):
        c = {k: render(v, ctx) for k, v in self._cmds().items()}
        for v in c.values():
            safety.lint_phone_command(v)
        return [f"# local sha256 of {self.cfg.boot_image} must still be @@boot_sha@@".replace("@@boot_sha@@", ctx.vars.get("boot_sha", "<boot_sha>")),
                f"[twrp] adb shell $ {c['current']}   # equal -> already flashed, skip",
                f"$ adb push {self.cfg.boot_image} {self.TMP}",
                f"[twrp] adb shell $ {c['pushed']}   # must equal the local sha256",
                f"[twrp] adb shell $ {c['write']}",
                f"[twrp] adb shell $ {c['verify']}   # must equal the local sha256"]

    def run(self, ctx):
        if not self.cfg.skip_backups and not (self.cfg.backup_dir / "boot.img").exists():
            raise InstallError("no stock boot backup in backup/a23-backup; refusing to flash")
        want = ctx.vars["boot_sha"]
        if sha256_file(Path(self.cfg.boot_image)) != want:
            raise InstallError("the boot image changed since it was checked; re-run the installer")
        c = {k: render(v, ctx) for k, v in self._cmds().items()}
        _, out = ctx.adb.shell(c["current"])
        if out.split() and out.split()[0] == want:
            ctx.log.info("    boot already holds this image, not writing it again")
            return
        ctx.adb.push(self.cfg.boot_image, self.TMP)
        _, out = ctx.adb.shell(c["pushed"])
        if out.split()[0] != want:
            raise InstallError("boot image corrupted on the way to the phone (sha256 mismatch); nothing written")
        ctx.adb.shell(c["write"])
        _, out = ctx.adb.shell(c["verify"])
        if out.split()[0] != want:
            raise InstallError("boot partition does not match the image after writing! Do not reboot: "
                               "re-run the installer, or restore backup/a23-backup/boot.img with TWRP")
        ctx.log.info("    boot written and verified")


def twrp_steps(cfg: Config, distro) -> list[Step]:
    def connect(ctx):
        out = subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout
        rec = [l.split("\t")[0] for l in out.splitlines() if l.endswith("\trecovery")]
        if len(rec) != 1:
            raise InstallError(f"expected exactly one phone in TWRP (adb 'recovery' state), found {len(rec)}")
        ctx.adb.serial = rec[0]
        ctx.log.secret(rec[0], "serial")
        _, dev = ctx.adb.shell("getprop ro.product.device")
        if not dev.strip().startswith(DEVICE_NAMES):
            raise InstallError(f"this is not an a23xq (ro.product.device={dev.strip()!r}); stopping")
        ctx.log.info(f"    TWRP on {dev.strip()}")

    steps = [Step("twrp-connect", "Find the phone in TWRP", "twrp",
                  [Py("adb devices -> exactly one device in 'recovery'; adb shell getprop ro.product.device "
                      "must be a23xq", connect)], always=True)]
    if not cfg.skip_backups:
        steps.append(Step("backups", "Back up the partitions from INSTALL.md section 1 (read-only)", "twrp",
                          [Note(f"to {cfg.backup_dir} (gitignored); existing verified backups are kept")] +
                          [AdbBackup(p, cfg.backup_dir) for p in BACKUP_PARTITIONS]))
    stock_dtb = cfg.repo / "backup/a23xq-stock.dtb"
    if cfg.build_boot:
        unpack = cfg.state_dir / "stock-boot"
        steps.append(Step("stock-dtb", "Extract the stock device tree from the boot backup", "twrp", [
            Local(["unpack_bootimg", "--boot_img", str(cfg.backup_dir / "boot.img"), "--out", str(unpack)]),
            Py(f"copy {unpack}/dtb to {stock_dtb} unless it already exists",
               lambda ctx: _install_stock_dtb(unpack / "dtb", stock_dtb, ctx.log))],
            skip=lambda ctx: "backup/a23xq-stock.dtb already exists" if stock_dtb.exists() else None))
        steps.append(Step("boot-build", "Build the kernel and boot image (scripts/mkboot.sh)", "twrp", [
            Local(["bash", "scripts/mkboot.sh"], cwd=cfg.repo)]))
        steps.append(Step("boot-check", "Check the boot image", "twrp", [boot_check_action(cfg)],
                          always=True, local=True))
    if cfg.firmware:
        raw = cfg.raw_fw_dir
        fw_skip = (lambda ctx: "out/firmware already built (use --refresh-firmware to redo)"
                   if firmware_ready(cfg) and not cfg.refresh_firmware else None)
        steps.append(Step("firmware-pull", "Copy the firmware partitions to the PC (read-only, ~9 GB)", "twrp",
                          [AdbBackup(p, raw) for p in FIRMWARE_PARTITIONS] +
                          [Py(f"link {cfg.backup_dir}/persist.img into {raw}",
                              lambda ctx: _link(cfg.backup_dir / "persist.img", raw / "persist.img"))],
                          skip=fw_skip))
        steps.append(Step("firmware-build", "Build the firmware tree (scripts/pull-firmware.sh)", "twrp", [
            Local(["bash", "scripts/pull-firmware.sh"], cwd=cfg.repo, env={"FW_IMAGES": str(raw)})],
            skip=fw_skip))
    if cfg.macs:
        steps.append(Step("macs-read", "Read the factory MAC addresses from the efs backup", "twrp", [
            Py(f"debugfs -R 'cat /bluetooth/bt_addr' and '/wifi/.mac.info' on {cfg.backup_dir}/efs.img "
               "(values are never logged)", lambda ctx: _read_macs(cfg, ctx))], always=True, local=True))
    steps += [
        Step("flash-boot", "Flash the mainline boot image to boot", "twrp", [FlashBoot(cfg)]),
        Step("reboot-mainline", "Reboot into mainline Linux", "twrp", [
            Note("the phone boots the mainline initramfs; the PC gets 172.16.42.2 over USB"),
            Local(["adb", "reboot"])]),
    ]
    return steps


def _link(src: Path, dst: Path):
    if not src.exists():
        raise InstallError(f"{src} is missing (the backups step makes it)")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)


def _install_stock_dtb(src: Path, dst: Path, log):
    if dst.exists():
        if dst.read_bytes() != src.read_bytes():
            log.warn(f"{dst} differs from the dtb in the boot backup; keeping the existing file")
        return
    shutil.copy2(src, dst)


def _parse_mac(raw: str) -> str | None:
    hexes = re.sub(r"[^0-9A-Fa-f]", "", raw.strip().splitlines()[0] if raw.strip() else "")
    if len(hexes) < 12:
        return None
    h = hexes[:12].upper()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def _read_macs(cfg: Config, ctx):
    efs = cfg.backup_dir / "efs.img"
    if not efs.exists():
        ctx.log.warn("no efs backup; skipping factory MAC addresses")
        return
    base = ["debugfs"] if shutil.which("debugfs") else ["nix", "shell", "nixpkgs#e2fsprogs", "-c", "debugfs"]
    vals = {}
    for key, path in (("BT", "/bluetooth/bt_addr"), ("WIFI", "/wifi/.mac.info")):
        p = subprocess.run(base + ["-R", f"cat {path}", str(efs)], capture_output=True, text=True)
        mac = _parse_mac(p.stdout)
        if mac:
            vals[key] = mac
            ctx.log.secret(mac, "mac")
    if len(vals) == 2:
        ctx.secrets["macs"] = f"BT={vals['BT']}\nWIFI={vals['WIFI']}\n"
        ctx.log.info("    found the Bluetooth and Wi-Fi addresses (not shown)")
    else:
        ctx.log.warn("could not read both factory addresses from efs; set /etc/a23xq/macs by hand later")


# --- initramfs (stage A) -----------------------------------------------------------

def common_overlay(cfg: Config, distro) -> list[TarEntry]:
    e = [TarEntry(".", src=cfg.repo / "rootfs"),
         TarEntry("usr/share/alsa/ucm2", src=cfg.repo / "ucm/ucm2")]
    if cfg.ssh_pubkey:
        e += [TarEntry("root/.ssh", is_dir=True, mode=0o700),
              TarEntry("root/.ssh/authorized_keys", data=(cfg.ssh_pubkey.strip() + "\n").encode(), mode=0o600)]
    return e


def firmware_push_actions(cfg: Config, via: str, root: str) -> list[Action]:
    """Firmware from the user's own phone (out/firmware, out/hexagonfs), never from git."""
    def entries(ctx):
        return [TarEntry("lib/firmware", src=cfg.firmware_tree),
                TarEntry(".", src=cfg.repo / "out/hexagonfs", optional=True),
                TarEntry("usr/share/a23xq/bdwlan", src=cfg.repo / "out/firmware/bdwlan", optional=True)]
    tmp = "/part/.a23xq-rx" if via == "telnet" else "/var/tmp/a23xq"

    def need(ctx):
        if not firmware_ready(cfg):
            raise InstallError("out/firmware is missing: the firmware steps did not run "
                               "(scripts/pull-firmware.sh)")
    return [Py("out/firmware/lib/firmware must exist (built by scripts/pull-firmware.sh)", need),
            PushTar(via, DirTar("firmware", entries), root or "/", "firmware", tmp)]


class WaitTelnet(Action):
    def __init__(self, cfg, minutes=5):
        self.cfg, self.minutes = cfg, minutes

    def describe(self, ctx):
        return [f"# wait up to {self.minutes} min for telnet {self.cfg.phone_ip}:23, then check "
                "that /init is the a23xq initramfs"]

    def run(self, ctx):
        deadline = time.time() + self.minutes * 60
        while True:
            try:
                ctx.telnet.connect()
                break
            except OSError:
                if time.time() > deadline:
                    raise InstallError(
                        f"no telnet on {self.cfg.phone_ip}. Is the USB network up on the PC "
                        "(172.16.42.2)? If an older install exists, the phone may have switched to it: "
                        "reboot it and hold a volume button during the 3-second window.")
                time.sleep(3)
        ctx.telnet.run("grep -q 'a23xq phase 1 initramfs' /init")
        ctx.log.info("    connected to the a23xq initramfs")


def initramfs_steps(cfg: Config, distro) -> list[Step]:
    D = f"/part/{distro.root_dir}"
    rx = "/part/.a23xq-rx"
    mark = f"{D}/.a23xq"
    rel = "@@kernel_release@@"
    fmt = ("grep -q ' /part ' /proc/mounts && umount /part; "
           "a23_guard userdata && mkdir -p /mnt/a23chk && "
           "if mount -t ext4 -o ro \"$A23_DEV_USERDATA\" /mnt/a23chk 2>/dev/null && "
           "grep -qx @@install_id@@ /mnt/a23chk/.a23xq-install-id 2>/dev/null; then "
           "umount /mnt/a23chk; echo 'userdata: already formatted by this install'; else "
           "umount /mnt/a23chk 2>/dev/null; mkfs.ext4 -F -L a23root \"$A23_DEV_USERDATA\" && "
           "mount -t ext4 \"$A23_DEV_USERDATA\" /mnt/a23chk && "
           "echo @@install_id@@ > /mnt/a23chk/.a23xq-install-id && umount /mnt/a23chk; fi")
    mount = ("a23_guard userdata && mkdir -p /part && "
             "{ grep -q ' /part ' /proc/mounts || mount -t ext4 \"$A23_DEV_USERDATA\" /part; } && "
             "grep -qx @@install_id@@ /part/.a23xq-install-id && rm -f /part/.a23root && "
             f"mkdir -p {D} {rx}")
    def module_entries(ctx):
        r = ctx.vars.get("kernel_release") or "<kernel_release>"
        return [TarEntry(r, src=cfg.modules_root(r) / r)]
    modules = DirTar("modules", module_entries)
    overlay = DirTar("overlay", lambda ctx: distro.overlay(cfg))
    steps = [
        Step("wait-initramfs", "Connect to the initramfs (telnet 172.16.42.1)", "initramfs",
             [WaitTelnet(cfg)], always=True),
        Step("userdata-format", "Format userdata as ext4 'a23root' (ERASES userdata)", "initramfs",
             [Phone("telnet", fmt, timeout=1800)]),
        Step("userdata-mount", "Mount userdata", "initramfs", [Phone("telnet", mount)], always=True),
        Step("rootfs-unpack", f"Unpack the root filesystem to userdata/{distro.root_dir}", "initramfs", [
            PushTar("telnet", FileTar(lambda ctx: Path(ctx.vars.get("rootfs_path", "<rootfs tarball>"))),
                    D, "rootfs", rx, marker=f"{mark}/rootfs-done", port=cfg.nc_port)]),
        Step("modules-install", "Install the kernel modules", "initramfs", [
            PushTar("telnet", modules, f"{D}/lib/modules", "modules", rx,
                    marker=f"{mark}/modules-{rel}", port=cfg.nc_port)]),
        Step("overlay-install", "Install rootfs/, UCM and setup files", "initramfs", [
            PushTar("telnet", overlay, D, "overlay", rx, port=cfg.nc_port)]),
    ]
    if cfg.firmware and distro.firmware_in_stage_a:
        acts = firmware_push_actions(cfg, "telnet", D)
        acts[1].port = cfg.nc_port
        steps.append(Step("firmware-install", "Install the firmware from your phone", "initramfs", acts))
    steps += distro.stage_a(cfg)
    steps += [
        Step("depmod-chroot", "Index the kernel modules (depmod in a chroot)", "initramfs", [
            Phone("telnet", f"chroot {D} /bin/sh -c 'depmod -a {rel}'", check=False)]),
        Step("activate", "Make the initramfs boot the new root, and reboot", "initramfs", [
            Phone("telnet", f"[ -x {D}/sbin/init ] || {{ echo 'no /sbin/init in {D}'; exit 1; }}; "
                            f"echo {distro.root_dir} > /part/.a23root && sync && umount /part && sync"),
            Note("do not press any button during the 3-second window: the phone switches to the new root"),
            Phone("telnet", "( sleep 1; reboot -f ) </dev/null >/dev/null 2>&1 &", check=False),
            Py("close the telnet session", lambda ctx: ctx.telnet.close())]),
    ]
    return steps


# --- linux (stage B) head ------------------------------------------------------------

class WaitSsh(Action):
    def __init__(self, cfg, minutes=6):
        self.cfg, self.minutes = cfg, minutes

    def describe(self, ctx):
        return [f"# new host keys after a fresh install: reset {self.cfg.known_hosts} once",
                f"$ ssh {' '.join(ctx.ssh.opts())} root@{self.cfg.phone_ip} true   # retried for up to {self.minutes} min"]

    def run(self, ctx):
        vals = ctx.state.data["values"]
        if vals.get("known_hosts_reset") != ctx.state.data.get("install_id"):
            self.cfg.known_hosts.unlink(missing_ok=True)
            vals["known_hosts_reset"] = ctx.state.data.get("install_id")
            ctx.state.save()
        deadline = time.time() + self.minutes * 60
        while True:
            rc, out = ctx.ssh.run("true", check=False, timeout=30)
            if rc == 0:
                break
            if time.time() > deadline:
                raise InstallError(f"no SSH on {self.cfg.phone_ip}: {out.strip()[-300:]}")
            time.sleep(5)
        ctx.log.info("    SSH to the new system works")


class SocksProxy(Action):
    """``ssh -N -R 8888``: a SOCKS proxy on the phone's 127.0.0.1:8888 that exits through the PC."""

    def __init__(self, cfg, port=8888):
        self.cfg, self.port = cfg, port

    def describe(self, ctx):
        return [f"$ {' '.join(ctx.ssh.argv(None, ['-N', '-R', f'127.0.0.1:{self.port}']))} &   "
                "# phone internet through the PC, for pacman/git; stopped at the end"]

    def run(self, ctx):
        p = subprocess.Popen(ctx.ssh.argv(None, ["-N", "-o", "ExitOnForwardFailure=yes",
                                                 "-R", f"127.0.0.1:{self.port}"]),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        time.sleep(3)
        if p.poll() is not None:
            raise InstallError(f"could not start the SOCKS proxy over SSH: {p.stderr.read().decode()[-500:]}")
        ctx.background.append(p)


def ssh_steps_head(cfg: Config) -> list[Step]:
    def set_epoch(ctx):
        ctx.vars["epoch"] = str(int(time.time()))
    steps = [Step("wait-ssh", "Connect to the new system over SSH", "linux", [WaitSsh(cfg)], always=True),
             Step("clock", "Set the phone's clock from the PC (TLS and signatures need it)", "linux", [
                 Py("epoch = the PC's current time", set_epoch),
                 Phone("ssh", 'date -u -s "@"@@epoch@@')], always=True)]
    if cfg.proxy:
        steps.append(Step("proxy", "Share the PC's internet over SSH", "linux", [SocksProxy(cfg)], always=True))
    return steps


# --- whole plan --------------------------------------------------------------------

def build_plan(cfg: Config, distro) -> list[Step]:
    problems = distro.check(cfg)
    if problems:
        raise InstallError("\n".join(problems))
    steps = pc_steps(cfg, distro) + twrp_steps(cfg, distro) + initramfs_steps(cfg, distro)
    b = distro.stage_b(cfg)
    if b:
        steps += b
        steps.append(Step("reboot-final", "Reboot into the finished system", "linux", [
            Phone("ssh", "sync; ( sleep 1; systemctl reboot ) >/dev/null 2>&1 &", check=False)]))
    steps.append(Step("finish", "Next steps", "done",
                      [Note(s) for s in distro.warnings(cfg) + distro.next_steps(cfg)], always=True, local=True))
    _assert_writes_safe(steps)
    return steps


def _assert_writes_safe(steps: list[Step]) -> None:
    """Belt and braces: every guard call in the plan names an allowed partition."""
    for s in steps:
        for a in s.actions:
            cmds = []
            if isinstance(a, Phone):
                cmds.append(a.cmd)
            elif isinstance(a, FlashBoot):
                cmds += list(a._cmds().values())
            for c in cmds:
                for m in re.finditer(r"a23_guard\s+([^\s;&|)]+)", c):
                    safety.check_write_target(m.group(1))
