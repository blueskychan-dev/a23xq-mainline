"""Dry-run plans for the Arch and generic flows.

The dry run must print every command, run nothing (no subprocess, no socket),
write nothing, and only ever write boot/userdata through the guard.
"""

import io
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from a23xq_installer import cli, distros  # noqa: E402
from a23xq_installer.engine import Context, Executor, InstallError, State  # noqa: E402
from a23xq_installer.flows import Config, build_plan  # noqa: E402
from a23xq_installer.log import Log  # noqa: E402
from a23xq_installer.safety import DENYLIST  # noqa: E402
from a23xq_installer.transport import Adb, Ssh, Telnet  # noqa: E402

REAL_REPO = Path(__file__).resolve().parents[2]
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITESTKEYONLY test@example"
REL = "7.4.0-test"


def fake_repo(tmp: Path) -> Path:
    """A minimal copy of the repo layout (rootfs/, ucm/, scripts/, out/)."""
    repo = tmp / "repo"
    for d in ("rootfs", "ucm", "scripts", "packages"):
        shutil.copytree(REAL_REPO / d, repo / d)
    (repo / "out/modules/lib/modules" / REL).mkdir(parents=True)
    (repo / "out/modules/lib/modules" / REL / "modules.order").write_text("")
    fw = repo / "out/firmware/lib/firmware/qcom/sm6375/samsung/a23xq"
    fw.mkdir(parents=True)
    (fw / "modem.mbn").write_bytes(b"x")
    (repo / "out/boot-mainline.img").write_bytes(b"ANDROID!" + bytes(4088))
    (tmp / "rootfs.tar.gz").write_bytes(b"")
    return repo


def snapshot(root: Path):
    return sorted((str(p.relative_to(root)), p.stat().st_size) for p in root.rglob("*"))


def no_side_effects():
    boom = mock.Mock(side_effect=AssertionError("dry run must not run anything"))
    return [mock.patch.object(subprocess, "run", boom), mock.patch.object(subprocess, "Popen", boom),
            mock.patch.object(socket, "create_connection", boom)]


def dry_run(cfg: Config) -> tuple[list, str]:
    distro = distros.get(cfg.distro)
    steps = build_plan(cfg, distro)
    out = io.StringIO()
    log = Log(None, stream=out)
    ctx = Context(cfg=cfg, log=log, dry_run=True, state=State(None), adb=Adb(log),
                  telnet=Telnet(log), ssh=Ssh(log, known_hosts=cfg.known_hosts))
    ctx.vars.update(install_id="<install-id>", kernel_release=REL, rootfs_path=str(cfg.rootfs_file or "x.tar.gz"))
    ctx.secrets["password"] = "alarm:924617\n"
    ctx.secrets["macs"] = "BT=00:11:22:33:44:55\nWIFI=00:11:22:33:44:66\n"
    patches = no_side_effects()
    for p in patches:
        p.start()
    try:
        Executor(ctx).run(steps)
    finally:
        for p in patches:
            p.stop()
    return steps, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = fake_repo(self.tmp)
        self.before = snapshot(self.tmp)

    def tearDown(self):
        self.assertEqual(snapshot(self.tmp), self.before, "the dry run changed files")
        shutil.rmtree(self.tmp)

    def assert_writes_only_boot_userdata(self, text):
        for m in re.finditer(r"\bof=(\S+)", text):
            t = m.group(1).strip('"')
            self.assertTrue(t in ('$A23_DEV_BOOT', '$A23_DEV_USERDATA') or not t.startswith("/dev/"),
                            f"unexpected dd target {t}")
        for m in re.finditer(r"a23_guard (\S+)", text):
            self.assertIn(m.group(1), ("boot", "userdata"))
        for m in re.finditer(r"mkfs\S*[^\n]*", text):
            self.assertIn('"$A23_DEV_USERDATA"', m.group(0))
        for part in DENYLIST:
            self.assertNotRegex(text, rf"of=\S*by-name/{part}\b")
            self.assertNotRegex(text, rf"a23_guard {part}\b")

    def assert_no_secrets(self, text):
        self.assertNotIn("924617", text)
        self.assertNotIn("00:11:22:33:44:55", text)
        self.assertNotIn("AAAAITESTKEYONLY", text)


class ArchPlan(Base):
    def cfg(self, **kw):
        return Config(repo=self.repo, distro="arch", ssh_pubkey=KEY, **kw)

    def test_phosh_default(self):
        steps, text = dry_run(self.cfg(refresh_firmware=True))
        ids = [s.id for s in steps]
        expected_order = ["rootfs-fetch", "boot-check", "twrp-connect", "backups", "firmware-pull",
                          "firmware-build", "macs-read", "flash-boot", "reboot-mainline", "wait-initramfs",
                          "userdata-format", "userdata-mount", "rootfs-unpack", "modules-install",
                          "overlay-install", "depmod-chroot", "activate", "wait-ssh", "clock", "proxy",
                          "arch-keyring", "arch-packages", "arch-qcom-services", "arch-firmware",
                          "arch-macs", "arch-setup", "arch-password", "arch-services", "arch-depmod",
                          "reboot-final", "finish"]
        self.assertEqual(ids, expected_order)
        self.assertNotIn("arch-sensors", ids)
        # INSTALL.md section 1 backups, read with dd if= only
        for p in ["boot", "vendor_boot", "dtbo", "vbmeta", "efs", "sec_efs", "persist",
                  "modemst1", "modemst2", "fsg", "fsc"]:
            self.assertIn(f"dd if=/dev/block/by-name/{p} ", text)
            self.assertIn(f"sha256sum /dev/block/by-name/{p}", text)
        self.assertIn('dd if=/tmp/a23xq-boot.img of="$A23_DEV_BOOT"', text)
        self.assertIn('mkfs.ext4 -F -L a23root "$A23_DEV_USERDATA"', text)
        self.assertIn("echo arch > /part/.a23root", text)
        self.assertIn("nc -l -p 1234 > /part/.a23xq-rx/rootfs.tar", text)
        self.assertIn("tar -xpf /part/.a23xq-rx/rootfs.tar -C /part/arch", text)
        self.assertIn("-C /part/arch/lib/modules", text)
        self.assertIn(f"depmod -a {REL}", text)
        self.assertIn("pacman-key --populate archlinuxarm", text)
        self.assertRegex(text, r"pacman -Syu --noconfirm --needed .*\bphosh phoc squeekboard\b")
        self.assertNotIn("plasma-mobile plasma-nm", text)
        self.assertIn("systemctl enable phosh", text)
        self.assertIn("systemctl enable a23xq-audio a23xq-voiced a23xq-rtc-restore a23xq-rtc-save.timer", text)
        self.assertIn('arch-setup.sh "$(head -n1 /root/.ssh/authorized_keys)"', text)
        self.assertIn("chpasswd  < <password, not shown>", text)
        self.assertIn("-R 127.0.0.1:8888", text)
        self.assertIn("FW_IMAGES=", text)
        self.assert_writes_only_boot_userdata(text)
        self.assert_no_secrets(text)
        # firmware goes in after pacman for Arch, not from the initramfs
        self.assertLess(ids.index("arch-packages"), ids.index("arch-firmware"))
        self.assertNotIn("firmware-install", ids)

    def test_plasma_and_options(self):
        steps, text = dry_run(self.cfg(shell="plasma", sensors=True, proxy=False, macs=False))
        ids = [s.id for s in steps]
        self.assertRegex(text, r"pacman -Syu .*plasma-mobile plasma-nm plasma-pa plasma-settings powerdevil")
        self.assertIn("systemctl disable phosh 2>/dev/null; systemctl enable plasma-mobile", text)
        self.assertIn("arch-sensors", ids)
        self.assertIn("hexagonrpcd-adsp-sensorspd iio-sensor-proxy", text)
        self.assertNotIn("proxy", ids)
        self.assertNotIn("socks5h", text)
        self.assertNotIn("arch-macs", ids)
        self.assert_writes_only_boot_userdata(text)

    def test_build_boot(self):
        steps, text = dry_run(self.cfg(build_boot=True))
        ids = [s.id for s in steps]
        self.assertLess(ids.index("backups"), ids.index("stock-dtb"))
        self.assertLess(ids.index("boot-build"), ids.index("flash-boot"))
        self.assertIn("bash scripts/mkboot.sh", text)

    def test_needs_ssh_key(self):
        with self.assertRaises(InstallError):
            build_plan(Config(repo=self.repo, distro="arch"), distros.get("arch"))

    def test_url_source_is_signature_checked(self):
        src = distros.get("arch").rootfs_source(self.cfg())
        self.assertEqual(src.kind, "url")
        self.assertTrue(src.sig_url.endswith(".sig"))
        self.assertEqual(src.gpg_fingerprint, "68B3537F39A313B3E574D06777193F152BDBE6A6")


class GenericPlan(Base):
    def test_generic(self):
        cfg = Config(repo=self.repo, distro="generic", rootfs_file=self.tmp / "rootfs.tar.gz")
        steps, text = dry_run(cfg)
        ids = [s.id for s in steps]
        self.assertFalse([s for s in steps if s.phase == "linux"], "generic has no SSH stage")
        self.assertIn("firmware-install", ids)
        self.assertIn("echo generic > /part/.a23root", text)
        self.assertIn("out/firmware/lib/firmware -> /lib/firmware", text)
        self.assertIn("tar -xpf /part/.a23xq-rx/firmware.tar -C /part/generic", text)
        self.assertIn("services may differ", text)
        self.assertIn("not verified against a known checksum", text)
        self.assertNotIn("pacman", text)
        self.assertNotIn("/root/a23xq/arch-setup.sh", text)
        self.assert_writes_only_boot_userdata(text)
        self.assert_no_secrets(text)

    def test_generic_needs_a_file(self):
        with self.assertRaises(InstallError):
            build_plan(Config(repo=self.repo, distro="generic"), distros.get("generic"))


class Stubs(unittest.TestCase):
    def test_stubs_refuse_with_design_note(self):
        for d in ("postmarketos", "nixos", "void", "manjaro"):
            with self.subTest(d=d):
                dist = distros.get(d)
                self.assertEqual(dist.status, "stub")
                self.assertIn("TODO", dist.design_note)
                with self.assertRaises(InstallError):
                    build_plan(Config(repo=REAL_REPO, distro=d, ssh_pubkey=KEY), dist)

    def test_pmos_note_names_the_packages(self):
        note = distros.get("postmarketos").design_note
        for pkg in ("device-samsung-a23xq", "linux-samsung-a23xq", "firmware-samsung-a23xq"):
            self.assertIn(pkg, note)

    def test_phosh_is_default_shell(self):
        self.assertEqual(distros.get("arch").shells[0], "phosh")
        self.assertEqual(Config(repo=REAL_REPO).shell, "phosh")


class CliDryRun(Base):
    def test_cli_dry_run(self):
        key = self.tmp / "k.pub"
        key.write_text(KEY + "\n")
        self.before = snapshot(self.tmp)
        out = io.StringIO()
        patches = no_side_effects() + [mock.patch("sys.stdout", out)]
        for p in patches:
            p.start()
        try:
            rc = cli.main(["--dry-run", "--repo", str(self.repo), "--ssh-key", str(key),
                           "--rootfs-file", str(self.tmp / "rootfs.tar.gz")])
        finally:
            for p in patches:
                p.stop()
        text = out.getvalue()
        self.assertEqual(rc, 0, text)
        self.assertIn("DRY RUN", text)
        self.assertIn("Phone: not probed", text)
        self.assertIn("(flash-boot)", text)
        self.assert_writes_only_boot_userdata(text)
        self.assertNotIn("AAAAITESTKEYONLY", text)


if __name__ == "__main__":
    unittest.main()
