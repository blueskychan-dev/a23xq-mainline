"""Command line and the interactive wizard."""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from . import distros, ui as uimod
from .distros import SHELL_NAMES
from .engine import Context, Executor, InstallError, State
from .flows import Config, boot_image_release, build_plan, detect_kernel_release, phone_mode, preflight
from .log import Log
from .safety import UnsafeWrite
from .transport import Adb, PhoneError, Ssh, Telnet

CONFIRM_WORD = "ERASE"
REPO = Path(__file__).resolve().parents[2]

SAFETY_TEXT = f"""\
This installs mainline Linux on a Samsung Galaxy A23 5G (SM-A236E/B, a23xq).

* userdata is ERASED and reformatted as the Linux root. Your Android apps,
  photos and files on the phone are gone for good.
* The boot partition is replaced by the mainline boot image. Your stock boot
  is backed up first (backup/a23-backup/boot.img) so Android can come back.
* The installer writes ONLY to boot and userdata. modem, efs, sec_efs,
  persist, modemst1/2, fsg and fsc are only read (backed up), never written.
* Needs: unlocked bootloader, TWRP in recovery, and the stock firmware
  (AP tar) for Odin in case anything goes wrong.

Type {CONFIRM_WORD} to continue."""


def parse_args(argv):
    p = argparse.ArgumentParser(prog="a23xq-install",
                                description="Install mainline Linux on the Galaxy A23 5G (a23xq).")
    p.add_argument("--dry-run", action="store_true", help="print every command, run nothing, touch nothing")
    p.add_argument("--non-interactive", action="store_true", help="no wizard; take everything from flags")
    p.add_argument("--plain", action="store_true", help="plain prompts instead of dialog/whiptail")
    p.add_argument("--distro", choices=list(distros.DISTROS), help="default: arch")
    p.add_argument("--shell", choices=list(SHELL_NAMES), help="phone shell (default: phosh)")
    p.add_argument("--rootfs-file", type=Path, help="local rootfs tarball (.tar, .tar.gz/xz/bz2/zst)")
    p.add_argument("--rootfs-url", help="override the Arch download URL (a .sig must exist next to it)")
    p.add_argument("--rootfs-sha256", help="expected sha256 of the rootfs tarball")
    p.add_argument("--boot-image", type=Path, help="prebuilt boot image (default: out/boot-mainline.img)")
    p.add_argument("--modules-dir", type=Path,
                   help="modules_install tree for the boot image (default: the out/modules* one that matches it)")
    p.add_argument("--build-boot", action="store_true", help="build the boot image with scripts/mkboot.sh")
    p.add_argument("--kernel-release", help="modules directory name in out/modules/lib/modules")
    p.add_argument("--ssh-key", type=Path, help="SSH public key for root and alarm (default: ~/.ssh/id_ed25519.pub)")
    p.add_argument("--password-file", type=Path, help="file with the password/PIN for user alarm")
    p.add_argument("--no-firmware", action="store_true", help="skip pulling and installing firmware")
    p.add_argument("--refresh-firmware", action="store_true", help="re-pull firmware even if out/firmware exists")
    p.add_argument("--no-macs", action="store_true", help="don't set the factory Wi-Fi/BT addresses")
    p.add_argument("--sensors", action="store_true", help="build and install the sensor packages (slow)")
    p.add_argument("--no-proxy", action="store_true", help="the phone has its own internet (no SOCKS over SSH)")
    p.add_argument("--skip-backups", action="store_true", help="don't back up partitions (NOT recommended)")
    p.add_argument("--confirm", help=f"non-interactive: must be {CONFIRM_WORD}")
    p.add_argument("--restart", action="store_true", help="forget the saved progress and start over")
    p.add_argument("--list-distros", action="store_true")
    p.add_argument("--repo", type=Path, default=REPO, help=argparse.SUPPRESS)
    return p.parse_args(argv)


def default_pubkey() -> Path | None:
    for n in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        p = Path.home() / ".ssh" / n
        if p.exists():
            return p
    return None


def make_config(a) -> Config:
    cfg = Config(repo=a.repo, distro=a.distro or "arch", shell=a.shell or "phosh",
                 rootfs_file=a.rootfs_file, rootfs_url=a.rootfs_url, rootfs_sha256=a.rootfs_sha256,
                 boot_image=a.boot_image, build_boot=a.build_boot, kernel_release=a.kernel_release,
                 modules_dir=a.modules_dir,
                 firmware=not a.no_firmware, refresh_firmware=a.refresh_firmware, macs=not a.no_macs,
                 sensors=a.sensors, proxy=not a.no_proxy, skip_backups=a.skip_backups)
    set_key(cfg, a.ssh_key or default_pubkey())
    return cfg


def set_key(cfg: Config, pub: Path | None):
    if pub and Path(pub).exists():
        cfg.ssh_pubkey = Path(pub).read_text().strip().splitlines()[0]
        priv = Path(str(pub)[:-4]) if str(pub).endswith(".pub") else None
        cfg.ssh_identity = priv if priv and priv.exists() else None


def preflight_text(cfg, distro, probe=True) -> tuple[str, bool]:
    lines, ok = [], True
    for c in preflight(cfg, distro):
        mark = "ok " if c.ok else ("MISSING" if c.required else "-- ")
        if c.required and not c.ok:
            ok = False
        lines.append(f"[{mark}] {c.name}" + (f"  ({c.note})" if c.note else ""))
    mode = phone_mode(cfg) if probe else "skipped"
    lines.append("")
    lines.append({"twrp": "Phone: found in TWRP (adb recovery).",
                  "initramfs": "Phone: found in the mainline initramfs (telnet 172.16.42.1).",
                  "ssh": "Phone: an installed system answers on ssh 172.16.42.1.",
                  "none": "Phone: not found. Boot it into TWRP and connect USB.",
                  "skipped": "Phone: not probed (dry run)."}[mode])
    return "\n".join(lines), ok


def wizard(ui, cfg: Config, a) -> None:
    while True:
        items = [(d.id, f"{d.name}  [{d.status}] {d.summary}") for d in distros.DISTROS.values()]
        cfg.distro = ui.menu("Distribution", "What to install on userdata:", items, default=cfg.distro)
        d = distros.get(cfg.distro)
        if d.status == "stub":
            ui.msg(d.name, d.design_note)
            continue
        break
    if d.id == "arch" and not a.rootfs_file:
        src = ui.menu("Root filesystem", "Arch Linux ARM rootfs:", [
            ("download", "Download ArchLinuxARM-aarch64-latest (GPG signature checked)"),
            ("file", "Use a tarball I already have")], default="download")
        if src == "file":
            cfg.rootfs_file = Path(ui.input("Rootfs", "Path to ArchLinuxARM-aarch64-*.tar.gz:")).expanduser()
    if d.id == "generic" and not cfg.rootfs_file:
        cfg.rootfs_file = Path(ui.input("Rootfs", "Path to your aarch64 rootfs tarball (.tar.*):")).expanduser()
        sha = ui.input("Rootfs", "Expected sha256 (empty to skip the check):")
        cfg.rootfs_sha256 = sha or None
    if d.shells:
        cfg.shell = ui.menu("Phone shell", "Phosh is the default (reported more stable).\n"
                            "Switch later with `a23xq-shell phosh|plasma`.",
                            [(s, SHELL_NAMES[s]) for s in d.shells],
                            default=cfg.shell if cfg.shell in d.shells else d.shells[0])
    boot = ui.menu("Boot image", "Mainline boot image for the boot partition:", [
        ("prebuilt", f"Use {Path(cfg.boot_image).name} (kernel {boot_image_release(cfg.boot_image) or '?'})"),
        ("build", "Build it now with scripts/mkboot.sh (needs the kernel tree)")],
        default="build" if cfg.build_boot else "prebuilt")
    cfg.build_boot = boot == "build"
    if d.id == "arch":
        key = ui.input("SSH key", "SSH public key for root and alarm (the installer logs in with it):",
                       str(a.ssh_key or default_pubkey() or ""))
        set_key(cfg, Path(key).expanduser() if key else None)
    opts = ui.checklist("Options", "Extra steps:", [
        ("firmware", "Pull firmware from the phone and install it", cfg.firmware),
        ("macs", "Set factory Wi-Fi/Bluetooth addresses (from the efs backup)", cfg.macs),
        ("proxy", "Give the phone internet through the PC (SOCKS over SSH)", cfg.proxy),
        ("sensors", "Build the sensor packages on the phone (slow)", cfg.sensors)])
    cfg.firmware, cfg.macs = "firmware" in opts, "macs" in opts
    cfg.proxy, cfg.sensors = "proxy" in opts, "sensors" in opts


def ask_password(ui, cfg, a, log) -> str | None:
    if distros.get(cfg.distro).id != "arch":
        return None
    if a.password_file:
        pw = a.password_file.read_text().strip()
    elif a.non_interactive:
        raise SystemExit("--password-file is required with --non-interactive")
    else:
        while True:
            pw = ui.password("Password", "Password for user 'alarm'" +
                             (" (digits only: the Phosh lock screen is a PIN pad)" if cfg.shell == "phosh" else ""))
            if ui.password("Password", "Again:") != pw:
                ui.msg("Password", "They don't match.")
                continue
            if len(pw) < 4 or (cfg.shell == "phosh" and not pw.isdigit()):
                ui.msg("Password", "Use at least 4 characters" + (", digits only." if cfg.shell == "phosh" else "."))
                continue
            break
    if ":" in pw or "\n" in pw:
        raise SystemExit("the password may not contain ':' or newlines")
    log.secret(pw, "password")
    return pw


def main(argv=None) -> int:
    a = parse_args(sys.argv[1:] if argv is None else argv)
    if a.list_distros:
        for d in distros.DISTROS.values():
            print(f"{d.id:14} {d.status:10} {d.name}: {d.summary}")
        return 0
    cfg = make_config(a)
    interactive = not a.non_interactive and not a.dry_run   # --dry-run takes everything from flags
    ui = uimod.pick(force_plain=a.plain or not interactive)
    try:
        if interactive:
            text, ok = preflight_text(cfg, distros.get(cfg.distro))
            ui.msg("Preflight", text)
            wizard(ui, cfg, a)
        distro = distros.get(cfg.distro)
        if distro.status == "stub":
            print(distro.design_note)
            return 2
        text, ok = preflight_text(cfg, distro, probe=not a.dry_run)
        steps = build_plan(cfg, distro)
    except (InstallError, UnsafeWrite) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except uimod.Cancelled:
        print("cancelled")
        return 1

    if a.dry_run:
        log = Log(None)
        log.info("DRY RUN: nothing is executed, nothing on the phone or the PC is changed.\n")
        log.info("Preflight:\n" + text + "\n")
        log.info(SAFETY_TEXT.rsplit("\n\n", 1)[0])
        ctx = Context(cfg=cfg, log=log, dry_run=True, state=State(None),
                      adb=Adb(log), telnet=Telnet(log, cfg.phone_ip),
                      ssh=Ssh(log, cfg.phone_ip, cfg.known_hosts, cfg.ssh_identity))
        ctx.vars["install_id"] = "<install-id>"
        src = distro.rootfs_source(cfg)
        ctx.vars["rootfs_path"] = str(src.path or cfg.cache_dir / src.filename)
        rel = detect_kernel_release(cfg)
        if rel:
            ctx.vars["kernel_release"] = rel
        Executor(ctx).run(steps)
        return 0

    if not ok:
        print(text)
        print("\nerror: required tools are missing (see above)", file=sys.stderr)
        return 2
    log = Log(cfg.state_dir / "install.log")
    try:
        if a.non_interactive:
            if a.confirm != CONFIRM_WORD:
                print(f"error: pass --confirm {CONFIRM_WORD} to erase userdata", file=sys.stderr)
                return 2
        else:
            ui.msg("Plan", "\n".join(f"{i}. {s.title}" for i, s in enumerate(steps, 1)))
            if ui.input("This erases userdata", SAFETY_TEXT).strip() != CONFIRM_WORD:
                print("not confirmed, nothing done")
                return 1
        pw = ask_password(ui, cfg, a, log)
    except uimod.Cancelled:
        print("cancelled")
        return 1

    state = State(cfg.state_dir / "state.json")
    if a.restart or state.data.get("fingerprint") != cfg.fingerprint() or not state.data.get("install_id"):
        if state.data.get("done") and not a.restart:
            log.warn("choices differ from the saved progress: starting over")
        state.reset(uuid.uuid4().hex[:16], cfg.fingerprint())
    elif state.data["done"]:
        log.info(f"Resuming: {len(state.data['done'])} steps already done (--restart to start over)")
    ctx = Context(cfg=cfg, log=log, dry_run=False, state=state, adb=Adb(log),
                  telnet=Telnet(log, cfg.phone_ip),
                  ssh=Ssh(log, cfg.phone_ip, cfg.known_hosts, cfg.ssh_identity))
    ctx.vars["install_id"] = state.data["install_id"]
    if state.data["values"].get("rootfs_path"):
        ctx.vars["rootfs_path"] = state.data["values"]["rootfs_path"]
    if pw:
        ctx.secrets["password"] = f"alarm:{pw}\n"
    try:
        Executor(ctx).run(steps)
    except (InstallError, PhoneError, UnsafeWrite, OSError) as e:
        log.error(str(e))
        log.info(f"\nStopped. The log is {log.path}. Fix the problem and run the installer again: "
                 "finished steps are skipped.")
        return 1
    except KeyboardInterrupt:
        log.error("interrupted")
        return 130
    finally:
        log.close()
    print(f"\nDone. Log: {log.path}")
    return 0
