"""The partition guard must refuse every write except boot and userdata."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from a23xq_installer import safety  # noqa: E402
from a23xq_installer.safety import UnsafeWrite, check_write_target, lint_phone_command  # noqa: E402

NEVER = ["modem", "efs", "sec_efs", "persist", "modemst1", "modemst2", "fsg", "fsc"]


class CheckWriteTarget(unittest.TestCase):
    def test_allows_only_boot_and_userdata(self):
        self.assertEqual(check_write_target("boot"), "boot")
        self.assertEqual(check_write_target("userdata"), "userdata")
        self.assertEqual(safety.ALLOWED_WRITE, frozenset({"boot", "userdata"}))

    def test_refuses_the_install_md_never_list(self):
        for p in NEVER:
            with self.subTest(p=p), self.assertRaises(UnsafeWrite):
                check_write_target(p)
            self.assertIn(p, safety.DENYLIST)

    def test_refuses_everything_else(self):
        for p in ["recovery", "vbmeta", "dtbo", "vendor_boot", "super", "abl", "xbl", "param",
                  "BOOT", "Boot", "boot ", " boot", "boot_a", "userdata2", "/dev/block/by-name/boot",
                  "sda25", "sda35", "sda", "", "*", "boot;modem", "../boot", "persistent", "cache"]:
            with self.subTest(p=p), self.assertRaises(UnsafeWrite):
                check_write_target(p)

    def test_refuses_non_strings(self):
        for p in [None, 1, b"boot", ["boot"]]:
            with self.subTest(p=p), self.assertRaises(UnsafeWrite):
                check_write_target(p)

    def test_denylist_wins_over_allowlist(self):
        # Even if someone adds a denied name to ALLOWED_WRITE, it stays refused.
        orig = safety.ALLOWED_WRITE
        try:
            safety.ALLOWED_WRITE = frozenset(orig | {"efs"})
            with self.assertRaises(UnsafeWrite):
                check_write_target("efs")
        finally:
            safety.ALLOWED_WRITE = orig

    def test_guard_var(self):
        self.assertEqual(safety.guard_var("boot"), "A23_DEV_BOOT")
        with self.assertRaises(UnsafeWrite):
            safety.guard_var("modem")


class Lint(unittest.TestCase):
    ok = [
        'a23_guard boot && dd if=/tmp/a23xq-boot.img of="$A23_DEV_BOOT" bs=4096 conv=fsync',
        'a23_guard userdata && mkfs.ext4 -F -L a23root "$A23_DEV_USERDATA"',
        'a23_guard userdata && mount -t ext4 "$A23_DEV_USERDATA" /part',
        'dd if=/dev/block/by-name/efs bs=1048576 2>/dev/null',     # read
        'sha256sum /dev/block/by-name/modem',                      # read
        'mount -t ext4 -o ro,noload /dev/sda5 /mnt',               # read-only mount
        'dd if=/dev/zero of=/tmp/x bs=1 count=1',                  # file
        'echo hi > /dev/kmsg; cat /proc/mounts >/dev/null',
        'tar -xpf /part/.a23xq-rx/rootfs.tar -C /part/arch',
        'getprop ro.product.device',
    ]
    bad = [
        'dd if=/tmp/x of=/dev/block/by-name/modem',
        'dd if=/tmp/x of=/dev/block/by-name/boot',                 # literal path: must use the guard
        'dd if=/tmp/x of=/dev/sda25',
        'dd if=/tmp/x of=$DEV',
        'mkfs.ext4 /dev/sda5',
        'mke2fs -F /dev/block/by-name/persist',
        'mkfs.ext4 -F "$A23_DEV_USERDATA"',                        # guard var without a23_guard
        'a23_guard efs && dd if=/x of="$A23_DEV_BOOT"',
        'a23_guard modem',
        'A23_DEV_BOOT=/dev/sda24; a23_guard boot && dd if=/x of="$A23_DEV_BOOT"',
        'a23_guard boot && dd if=/x of="$A23_DEV_MODEM"',
        'cat /tmp/x > /dev/block/sda6',
        'cat /tmp/x >/dev/sda1',
        'tee /dev/block/by-name/efs < /tmp/x',
        'mount -t ext4 /dev/sda5 /mnt',                            # rw mount of persist
        'mount -o rw /dev/block/by-name/efs /mnt',
        'blockdev --setrw /dev/sda24',
        'fastboot flash modem x.img',
        'heimdall flash --EFS efs.img',
        'sgdisk -Z /dev/sda',
        'wipefs -a /dev/sda35',
        'blkdiscard /dev/sda35',
        'tune2fs -L x /dev/sda5',
        'echo x; ( dd if=/x of=/dev/block/by-name/fsg )',
        'chroot /part/arch dd if=/x of=/dev/sda1',
    ]

    def test_ok(self):
        for c in self.ok:
            with self.subTest(c=c):
                lint_phone_command(c)

    def test_bad(self):
        for c in self.bad:
            with self.subTest(c=c), self.assertRaises(UnsafeWrite):
                lint_phone_command(c)


@unittest.skipUnless(shutil.which("sh"), "needs /bin/sh")
class GuardShell(unittest.TestCase):
    """Run the real a23_guard shell function against a fake sysfs."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        sysfs = Path(self.tmp, "sys")
        dev = Path(self.tmp, "dev")
        parts = {"sda25": "boot", "sda35": "userdata", "sda24": "modem", "sda6": "efs", "sda5": "persist"}
        for kname, label in parts.items():
            (sysfs / kname).mkdir(parents=True)
            (sysfs / kname / "uevent").write_text(f"MAJOR=8\nDEVNAME={kname}\nDEVTYPE=partition\nPARTNAME={label}\n")
        self.sysfs, self.dev = sysfs, dev

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def guard(self, name):
        script = safety.GUARD_SH + f'\na23_guard {name} && echo "BOOT=$A23_DEV_BOOT USERDATA=$A23_DEV_USERDATA"'
        env = dict(os.environ, A23_SYSFS=str(self.sysfs), A23_GUARD_TEST="1")
        # The guard looks for device nodes in /dev/block and /dev: point it at a fake /dev.
        script = script.replace('/dev/block/$_n', f'{self.dev}/block/$_n').replace(' "/dev/$_n"', f' "{self.dev}/$_n"')
        (self.dev / "block").mkdir(parents=True, exist_ok=True)
        for n in ("sda25", "sda35", "sda24", "sda6", "sda5"):
            (self.dev / "block" / n).touch()
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env)

    def test_boot(self):
        p = self.guard("boot")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"BOOT={self.dev}/block/sda25", p.stdout)

    def test_userdata(self):
        p = self.guard("userdata")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"USERDATA={self.dev}/block/sda35", p.stdout)

    def test_refuses_others(self):
        for name in NEVER + ["recovery", "sda25", "Boot", "'boot modem'"]:
            with self.subTest(name=name):
                p = self.guard(name)
                self.assertNotEqual(p.returncode, 0)
                self.assertNotIn("BOOT=/", p.stdout)

    def test_userdata_must_be_sda35(self):
        (self.sysfs / "sda35" / "uevent").write_text("PARTNAME=other\n")
        (self.sysfs / "sda40").mkdir()
        (self.sysfs / "sda40" / "uevent").write_text("PARTNAME=userdata\n")
        p = self.guard("userdata")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("sda35", p.stderr)

    def test_duplicate_label_refused(self):
        (self.sysfs / "sdb9").mkdir()
        (self.sysfs / "sdb9" / "uevent").write_text("PARTNAME=boot\n")
        p = self.guard("boot")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("found 2", p.stderr)


if __name__ == "__main__":
    unittest.main()
