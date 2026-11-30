"""The distro abstraction.

A distro is a small recipe:

- ``rootfs_source(cfg)``: where the root filesystem comes from: a URL with a
  signature/sha256 check, or a local tarball.
- ``root_dir``: the directory on userdata it is unpacked into. The initramfs
  boots ``/part/<root_dir>`` when ``/part/.a23root`` names it.
- ``overlay(cfg)``: device files added on top: this repo's ``rootfs/``, the UCM
  config, plus anything the distro generates. Kernel modules and firmware are
  added by the common code for every distro.
- ``stage_a(cfg)``: extra steps in the initramfs, after the common ones
  (format, unpack, modules, overlay), before the first boot.
- ``stage_b(cfg)``: steps that run over SSH in the booted system (packages,
  services, users, passwords). Empty when the distro has no automated setup.
- ``shells``: phone shells the user can pick (first one is the default).
- ``next_steps(cfg)``: what to tell the user at the end.

A stub distro sets ``status = "stub"`` and explains in ``design_note`` what is
missing; the installer shows the note and does not let it be installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SHELL_NAMES = {"phosh": "Phosh (GNOME Mobile)", "plasma": "Plasma Mobile"}


@dataclass
class RootfsSource:
    kind: str                      # "url" or "file"
    url: str | None = None
    sig_url: str | None = None     # detached GPG signature
    gpg_fingerprint: str | None = None
    filename: str | None = None
    path: Path | None = None
    sha256: str | None = None      # optional pin (required if no signature)


class Distro:
    id = "base"
    name = "base"
    status = "stub"                # "supported", "generic" or "stub"
    shells: tuple[str, ...] = ()
    root_dir = "rootfs"
    systemd = True
    firmware_in_stage_a = True     # push firmware from the initramfs (else stage B)
    summary = ""
    design_note = ""

    def check(self, cfg) -> list[str]:
        """Problems with the configuration (empty list = fine)."""
        return []

    def rootfs_source(self, cfg) -> RootfsSource:
        raise NotImplementedError(self.design_note or f"{self.name} is not implemented")

    def overlay(self, cfg) -> list:
        from ..flows import common_overlay
        return common_overlay(cfg, self)

    def stage_a(self, cfg) -> list:
        return []

    def stage_b(self, cfg) -> list:
        return []

    def warnings(self, cfg) -> list[str]:
        return []

    def next_steps(self, cfg) -> list[str]:
        return []


class StubDistro(Distro):
    status = "stub"

    def check(self, cfg):
        return [f"{self.name} is not implemented yet.\n\n{self.design_note}"]
