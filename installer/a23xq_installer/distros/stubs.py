"""Distros that are planned but not implemented. Each has a design note."""

from .base import StubDistro


class PostmarketOS(StubDistro):
    id = "postmarketos"
    name = "postmarketOS"
    root_dir = "pmos"
    shells = ("phosh", "plasma")
    summary = "stub: needs device packages in pmaports"
    design_note = """\
TODO(postmarketOS): the right way is a device port in pmaports, not a tarball
plus overlay. What it would look like:

- device-samsung-a23xq (device/testing/device-samsung-a23xq/):
  deviceinfo with deviceinfo_arch=aarch64, deviceinfo_flash_method=none (we
  write boot ourselves; ABL needs the dtb-swap shim image from mkboot.sh),
  deviceinfo_dtb=qcom/sm6375-samsung-a23xq. Depends on linux-samsung-a23xq,
  firmware-samsung-a23xq, soc-qcom-sm6375 bits, the UCM files (or upstream
  them to alsa-ucm-conf) and the a23xq-* helpers as a subpackage with OpenRC
  and systemd services.
- linux-samsung-a23xq: kernel from blueskychan-dev/linux-a23xq a23xq-next with
  kernel/a23xq.config; a post-install hook (or a pmbootstrap "boot" deployment
  hook) that builds the shim payload + header-v2 image the way mkboot.sh does,
  with the stock dtb read from the phone, because it is per-unit firmware data.
- firmware-samsung-a23xq: cannot ship Samsung blobs. It would contain a script
  like scripts/pull-firmware.sh that copies them from the phone's own read-only
  modem/apnhlos/dsp/persist/vendor partitions on first boot (the msm-firmware-
  loader approach postmarketOS already uses for other Qualcomm phones).
- pmbootstrap install --no-image style flow: then this installer would just
  unpack the pmbootstrap rootfs tarball (like the generic flow) and set
  /part/.a23root, or better, pmOS would own userdata with its own initramfs.
"""


class NixOS(StubDistro):
    id = "nixos"
    name = "NixOS"
    root_dir = "nixos"
    shells = ("phosh", "plasma")
    summary = "stub: needs a device module"
    design_note = """\
TODO(NixOS): a mobile-nixos style device module, e.g. devices/samsung-a23xq/:

- boot.kernelPackages from a linux-a23xq derivation (kernel/a23xq.config as
  structuredExtraConfig or a defconfig), hardware.deviceTree with the board dtb.
- A system.build.bootImage that reproduces scripts/mkboot.sh (shim payload,
  stock dtb appended, mkbootimg header v2). The stock dtb is per unit, so it is
  an input path, not a store path checked into git.
- hardware.firmware with a derivation that wraps the user's own pulled firmware
  (out/firmware, never fetched from the network), and the hexagonfs tree.
- Services: a23xq-audio, a23xq-voiced, a23xq-rtc-*, rmtfs/tqftpserv modules,
  ModemManager overrides from arch-setup.sh; UCM via environment.etc or an
  alsa-ucm-conf overlay; phosh (services.xserver.desktopManager.phosh) or
  plasma-mobile.
- The installer would then unpack a `nixos-generate`/`make-system-tarball`
  root into userdata/nixos and point /part/.a23root at it; the initramfs
  switch_root needs /sbin/init, which a NixOS system tarball provides via
  /nix/var/nix/profiles/system/init (add an /sbin/init symlink).
"""


class Void(StubDistro):
    id = "void"
    name = "Void Linux"
    root_dir = "void"
    shells = ("phosh",)
    systemd = False
    summary = "stub: needs runit services"
    design_note = """\
TODO(Void): the generic tarball flow already works for the rootfs itself
(void-aarch64-ROOTFS-*.tar.xz; check the sha256sum.sig with signify). Missing:

- runit services for everything that is a systemd unit in rootfs/ today:
  a23xq-audio, a23xq-voiced, a23xq-rtc-save/restore (as a runit service + a
  shutdown hook), hexagonrpcd, rmtfs, tqftpserv, and the usb0 setup that
  arch-setup.sh does with systemd-networkd (Void would use dhcpd/udhcpd).
- Package names for the stack (xbps): NetworkManager, ModemManager, pipewire,
  wireplumber, phosh; rmtfs/tqftpserv/qrtr need xbps-src templates.
- A void-setup.sh equivalent to arch-setup.sh (users, ssh, PAM for phosh).
"""


class Manjaro(StubDistro):
    id = "manjaro"
    name = "Manjaro ARM"
    root_dir = "manjaro"
    shells = ("plasma", "phosh")
    summary = "stub: close to Arch, needs its own rootfs source"
    design_note = """\
TODO(Manjaro ARM): pacman-based, so the Arch recipe (arch.py) mostly applies.
Missing:

- A rootfs source: Manjaro ARM publishes generic aarch64 rootfs tarballs
  (Manjaro-ARM-aarch64-latest.tar.gz on github.com/manjaro-arm/rootfs); pin a
  release and its sha256, or use their signature.
- Different defaults: no `alarm` user (the services in rootfs/ hard-code
  User=alarm for the shell), manjaro-arm-installer style first-boot setup to
  disable, and its own keyring (pacman-key --populate archlinuxarm manjaro
  manjaro-arm).
- Plasma Mobile / Phosh come as Manjaro meta-packages (plasma-mobile,
  phosh), which may pull a different kernel package to remove.
"""
