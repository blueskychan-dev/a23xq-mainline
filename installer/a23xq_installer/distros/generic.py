"""Generic rootfs tarball: any aarch64 root filesystem the user provides.

The installer unpacks it, adds our kernel modules, firmware and the rootfs/ +
UCM overlay, and boots it. It does not know the distro's package manager, init
system or users, so there is no stage B: services, users and passwords are up
to the user, and the systemd units in rootfs/ do nothing on non-systemd distros.
"""

from __future__ import annotations

from .base import Distro, RootfsSource


class GenericTarball(Distro):
    id = "generic"
    name = "Generic rootfs tarball"
    status = "generic"
    shells = ()
    root_dir = "generic"
    firmware_in_stage_a = True
    summary = "your own .tar.* rootfs; modules, firmware and overlay added, no setup"

    def check(self, cfg):
        if not cfg.rootfs_file:
            return ["the generic flow needs a rootfs tarball (--rootfs-file PATH.tar.*)"]
        return []

    def rootfs_source(self, cfg):
        return RootfsSource(kind="file", path=cfg.rootfs_file, sha256=cfg.rootfs_sha256)

    def warnings(self, cfg):
        w = ["Generic tarball: the installer adds kernel modules, firmware and this repo's rootfs/ and UCM "
             "files, but services may differ: the a23xq-* units are systemd units, and nothing sets up "
             "users, passwords, SSH, networking, rmtfs/tqftpserv or the phone shell."]
        if not cfg.rootfs_sha256:
            w.append("No --rootfs-sha256 given: the tarball is not verified against a known checksum.")
        return w

    def next_steps(self, cfg):
        return [
            "The phone boots your rootfs from userdata/generic. If it does not come up, hold a "
            "volume button during the 3-second window and use `telnet 172.16.42.1`.",
            "Set up users, networking and services for your distro. See scripts/arch-setup.sh for "
            "what the phone needs (usb0, rmtfs without -P, ModemManager drop-ins, factory MACs).",
            "Getting Android back: flash backup/a23-backup/boot.img in TWRP, then factory reset.",
        ]
