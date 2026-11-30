"""The modules installed must match the kernel in the boot image."""

import gzip
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from a23xq_installer.flows import Config, boot_image_release, detect_kernel_release, modules_for  # noqa: E402
from a23xq_installer.ui import reflow  # noqa: E402


def boot_image(path: Path, release: str):
    kernel = gzip.compress(b"\0" * 100 + f"Linux version {release} (builder) #1 SMP".encode())
    hdr = bytearray(4096)
    hdr[:8] = b"ANDROID!"
    hdr[8:12] = len(kernel).to_bytes(4, "little")
    hdr[40:44] = (2).to_bytes(4, "little")
    path.write_bytes(bytes(hdr) + kernel)


class ModulesMatchBootImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / "out/modules/lib/modules/7.4.0-old+").mkdir(parents=True)
        (self.repo / "out/modules-dbg/lib/modules/7.4.0-dbg+").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_release_read_from_image(self):
        img = self.repo / "out/boot-mainline.img"
        boot_image(img, "7.4.0-dbg+")
        self.assertEqual(boot_image_release(img), "7.4.0-dbg+")

    def test_picks_the_matching_modules_tree(self):
        boot_image(self.repo / "out/boot-mainline.img", "7.4.0-dbg+")
        cfg = Config(repo=self.repo)
        rel = detect_kernel_release(cfg)
        self.assertEqual(rel, "7.4.0-dbg+")
        self.assertEqual(modules_for(cfg, rel), self.repo / "out/modules-dbg/lib/modules/7.4.0-dbg+")

    def test_no_match_is_reported(self):
        boot_image(self.repo / "out/boot-mainline.img", "7.4.0-other+")
        cfg = Config(repo=self.repo)
        self.assertIsNone(modules_for(cfg, detect_kernel_release(cfg)))


class Reflow(unittest.TestCase):
    def test_joins_paragraphs_and_keeps_items(self):
        text = "one two\nthree\n\n- item a\n  continued\n- item b msm-\nloader\n"
        self.assertEqual(reflow(text), "one two three\n\n- item a continued\n- item b msm-loader")


if __name__ == "__main__":
    unittest.main()
