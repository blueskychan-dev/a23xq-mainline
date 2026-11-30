"""Arch Linux ARM: the supported, fully automated recipe.

Follows docs/INSTALL.md sections 4 and 5 and scripts/arch-setup.sh:

initramfs (stage A, common code): format userdata, unpack the ALARM tarball to
/part/arch, kernel modules, rootfs/ + UCM overlay, arch-setup.sh copied in,
root's authorized_keys and the usb0 network file (so SSH works on first boot).

booted Arch (stage B, here, over SSH): clock, pacman keyring, packages (through
a SOCKS proxy over the SSH connection, so the phone needs no Wi-Fi yet),
rmtfs/tqftpserv, firmware, factory MACs, arch-setup.sh, the alarm password,
optional sensor packages, services, shell choice, depmod, reboot.
"""

from __future__ import annotations

from ..engine import Note, Phone, PushTar, Step, TarEntry
from .base import Distro, RootfsSource

ALARM_URL = "http://os.archlinuxarm.org/os/ArchLinuxARM-aarch64-latest.tar.gz"
# "Arch Linux ARM Build System <builder@archlinuxarm.org>", from
# https://archlinuxarm.org/about/package-signing
ALARM_GPG_FPR = "68B3537F39A313B3E574D06777193F152BDBE6A6"

# docs/INSTALL.md section 5
BASE_PACKAGES = [
    "base-devel", "networkmanager", "modemmanager", "bluez", "bluez-utils", "openssh",
    "linux-firmware-qcom", "alsa-utils", "pipewire", "wireplumber", "qrtr", "libqmi",
    # cameras (INSTALL.md "Cameras"), git/meson to build rmtfs and tqftpserv
    "libcamera", "libcamera-ipa", "git", "meson",
]
SHELL_PACKAGES = {
    "plasma": ["plasma-mobile", "plasma-nm", "plasma-pa", "plasma-settings", "powerdevil",
               "plasma-camera"],
    "phosh": ["phosh", "phoc", "squeekboard"],
}
SHELL_UNITS = {"plasma": "plasma-mobile", "phosh": "phosh"}
# INSTALL.md "Services"
SERVICES = ["a23xq-audio", "a23xq-voiced", "a23xq-rtc-restore", "a23xq-rtc-save.timer"]
SENSOR_PACKAGES = ["hexagonrpcd", "libssc", "iio-sensor-proxy-ssc"]

PROXY_PORT = 8888
PROXY_ENV = (f"export all_proxy=socks5h://127.0.0.1:{PROXY_PORT} ALL_PROXY=socks5h://127.0.0.1:{PROXY_PORT} "
             f"http_proxy=socks5h://127.0.0.1:{PROXY_PORT} https_proxy=socks5h://127.0.0.1:{PROXY_PORT}; ")

# Same as arch-setup.sh writes; installed early so the first boot has USB networking.
USB0_NETWORK = """[Match]
Name=usb0

[Network]
Address=172.16.42.1/24
DHCPServer=yes
ConfigureWithoutCarrier=yes

[DHCPServer]
PoolOffset=2
PoolSize=20
EmitDNS=no
EmitRouter=no
"""


class ArchLinuxARM(Distro):
    id = "arch"
    name = "Arch Linux ARM"
    status = "supported"
    shells = ("phosh", "plasma")
    root_dir = "arch"
    firmware_in_stage_a = False   # after pacman, so linux-firmware can't collide with it
    summary = "the tested setup: Phosh or Plasma Mobile, calls, SMS, Wi-Fi, sensors"

    def check(self, cfg):
        problems = []
        if not cfg.ssh_pubkey:
            problems.append("Arch needs an SSH public key (--ssh-key): the installer finishes the setup over SSH.")
        if cfg.shell not in self.shells:
            problems.append(f"shell must be one of {self.shells}")
        return problems

    def rootfs_source(self, cfg):
        if cfg.rootfs_file:
            return RootfsSource(kind="file", path=cfg.rootfs_file, sha256=cfg.rootfs_sha256)
        return RootfsSource(kind="url", url=cfg.rootfs_url or ALARM_URL,
                            sig_url=(cfg.rootfs_url or ALARM_URL) + ".sig",
                            gpg_fingerprint=ALARM_GPG_FPR,
                            filename="ArchLinuxARM-aarch64-latest.tar.gz",
                            sha256=cfg.rootfs_sha256)

    def overlay(self, cfg):
        from ..flows import common_overlay
        entries = common_overlay(cfg, self)
        entries.append(TarEntry("root/a23xq/arch-setup.sh", src=cfg.repo / "scripts/arch-setup.sh", mode=0o755))
        entries.append(TarEntry("etc/systemd/network/20-usb0.network", data=USB0_NETWORK.encode()))
        return entries

    def packages(self, cfg) -> list[str]:
        return BASE_PACKAGES + SHELL_PACKAGES[cfg.shell]

    def stage_b(self, cfg):
        from ..flows import firmware_push_actions, ssh_steps_head
        px = PROXY_ENV if cfg.proxy else ""
        rel = "@@kernel_release@@"
        steps = ssh_steps_head(cfg)
        steps += [
            Step("arch-keyring", "Initialise the pacman keyring", "linux", [
                Phone("ssh", "pacman-key --init && pacman-key --populate archlinuxarm", timeout=1800)]),
            Step("arch-packages", f"Install packages ({cfg.shell})", "linux", [
                Note("pacman downloads go through the PC (SOCKS proxy over SSH)" if cfg.proxy
                     else "the phone needs its own internet connection here"),
                Phone("ssh", "grep -q '^DisableSandbox' /etc/pacman.conf || "
                             "sed -i '/^\\[options\\]/a DisableSandbox' /etc/pacman.conf"),
                Phone("ssh", px + "pacman -Syu --noconfirm --needed " + " ".join(self.packages(cfg)),
                      timeout=4 * 3600)]),
            Step("arch-qcom-services", "Install rmtfs and tqftpserv (modem)", "linux", [
                Phone("ssh", px + "if pacman -S --noconfirm --needed rmtfs tqftpserv; then :; else "
                      "mkdir -p /root/a23xq/src && cd /root/a23xq/src && "
                      "for r in rmtfs tqftpserv; do "
                      "[ -d $r ] || git clone --depth 1 https://github.com/linux-msm/$r || exit 1; "
                      "( cd $r && if [ -f meson.build ]; then "
                      "arch-meson build && meson compile -C build && meson install -C build; "
                      "else make && make prefix=/usr install; fi ) || exit 1; done; fi && "
                      "systemctl daemon-reload && command -v rmtfs && command -v tqftpserv && "
                      "systemctl cat rmtfs.service tqftpserv.service >/dev/null", timeout=3600)]),
        ]
        if cfg.firmware:
            steps.append(Step("arch-firmware", "Install the firmware from your phone", "linux",
                              firmware_push_actions(cfg, "ssh", "")))
        if cfg.macs:
            steps.append(Step("arch-macs", "Factory Wi-Fi/Bluetooth addresses from the efs backup", "linux", [
                Phone("ssh", "mkdir -p /etc/a23xq && umask 077 && cat > /etc/a23xq/macs",
                      stdin_secret="macs")],
                skip=lambda ctx: None if ctx.dry_run or ctx.secrets.get("macs") else "no addresses found in the efs backup"))
        steps += [
            Step("arch-setup", "Run scripts/arch-setup.sh", "linux", [
                # the key is already in authorized_keys (overlay); don't put it on a command line
                Phone("ssh", 'bash /root/a23xq/arch-setup.sh "$(head -n1 /root/.ssh/authorized_keys)"',
                      timeout=1800)]),
            Step("arch-password", "Set the password of user alarm", "linux", [
                Phone("ssh", "chpasswd", stdin_secret="password")]),
        ]
        if cfg.sensors:
            steps.append(self._sensor_step(cfg, px))
        units = SERVICES + (["hexagonrpcd-adsp-sensorspd", "iio-sensor-proxy", "a23xq-ssc-resume"]
                            if cfg.sensors else [])
        other = SHELL_UNITS["plasma" if cfg.shell == "phosh" else "phosh"]
        steps += [
            Step("arch-services", "Enable services and the phone shell", "linux", [
                Phone("ssh", "systemctl enable " + " ".join(units)),
                Phone("ssh", f"systemctl disable {other} 2>/dev/null; systemctl enable {SHELL_UNITS[cfg.shell]} && "
                             "systemctl set-default graphical.target")]),
            Step("arch-depmod", "Index the kernel modules", "linux", [
                Phone("ssh", f"depmod -a {rel}")]),
        ]
        return steps

    def _sensor_step(self, cfg, px):
        from ..engine import DirTar
        src = DirTar("packages", lambda ctx: [TarEntry("a23xq-packages", src=cfg.repo / "packages")])
        build = (px + "cd /root/a23xq/a23xq-packages && chown -R alarm:alarm . && "
                 "for p in " + " ".join(SENSOR_PACKAGES) + "; do "
                 "( cd $p && deps=$(runuser -u alarm -- makepkg --printsrcinfo | "
                 "sed -n 's/^\\t\\(make\\)\\{0,1\\}depends = \\([^<>=]*\\).*/\\2/p' | "
                 "grep -vx 'hexagonrpcd\\|libssc\\|iio-sensor-proxy-ssc'); "
                 "[ -z \"$deps\" ] || pacman -S --noconfirm --needed $deps; "
                 "runuser -u alarm -- env " + ("all_proxy=$all_proxy " if cfg.proxy else "") +
                 "makepkg -f --noconfirm && pacman -U --noconfirm --ask=4 ./*.pkg.tar.* ) || exit 1; done")
        return Step("arch-sensors", "Build and install the sensor packages (packages/)", "linux", [
            PushTar("ssh", src, "/root/a23xq", "packages", "/var/tmp/a23xq"),
            Phone("ssh", build, timeout=3 * 3600)])

    def next_steps(self, cfg):
        shell = "Phosh" if cfg.shell == "phosh" else "Plasma Mobile"
        return [
            f"The phone boots into Arch with {shell} as user 'alarm' (the password you chose).",
            "Don't press any button during the 3-second window at boot (that stays in the initramfs).",
            "Wi-Fi: Settings, or `nmcli device wifi connect <ssid> --ask` over SSH. The Wi-Fi board file "
            "is not chosen automatically yet: the bdwlan candidates are in /usr/share/a23xq/bdwlan "
            "(see dmesg for the ath10k board id).",
            "SSH: `ssh root@172.16.42.1` over USB (key only), or over Wi-Fi once connected.",
            "Switch shells later with `a23xq-shell phosh|plasma`. Dual SIM: `a23xq-sim 1|2`.",
            "Plasma Dialer and Spacebar are in the AUR (INSTALL.md).",
            "Time zone is Asia/Bangkok (arch-setup.sh): `timedatectl set-timezone <zone>`.",
            "Getting Android back: flash backup/a23-backup/boot.img to boot in TWRP (or the stock AP "
            "with Odin), then factory reset in recovery. Never flash the efs/modem backups unless they "
            "really got corrupted.",
        ]
