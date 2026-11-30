# Install guide

## Using the installer

`installer/a23xq-install` automates this whole guide: backups in TWRP, the boot
image, userdata, the rootfs, firmware from your phone and the Arch setup. Boot the
phone into TWRP, connect it, and run:

```sh
installer/a23xq-install --dry-run   # first: print every command, change nothing
installer/a23xq-install             # the wizard
```

It writes only to `boot` and `userdata`, and can be re-run after a failure (finished
steps are skipped). It is new and not yet tested on a phone, so read the dry run
first. See [installer/README.md](../installer/README.md) for options, safety
details and supported distros (Arch Linux ARM, or any rootfs tarball).

## Manual install

This is the manual path used to set up the test phone. It is for people who are
comfortable with a shell, TWRP and recovering a Samsung phone with Odin.

**It erases `userdata`.** Your Android apps and files will be gone. Android itself
stays on the phone: flash your stock `boot` back to get it again, then factory
reset in recovery.

## 0. What you need

- Galaxy A23 5G **SM-A236E / SM-A236B** with an **unlocked bootloader**
  (OEM unlock, then unlock in Download mode) and **TWRP** in `recovery`.
- A Linux PC with a USB-C cable, plus `adb`, `mkbootimg`, `ssh` and an OpenBSD-style `nc`.
- [Nix](https://nixos.org/download/) on the PC. `scripts/mkboot.sh` uses it for the
  cross toolchain (clang/LLVM), a static busybox and e2fsprogs. Any distro works,
  not just NixOS.
- The stock firmware for your phone (an `AP_*.tar.md5` from your firmware version),
  in case you need Odin.

## 1. Backups (in TWRP)

Boot into TWRP and back up over `adb shell`. Keep these files safe; **never** flash
the modem/efs ones back unless they really got corrupted.

```sh
adb shell
mkdir -p /sdcard/a23-backup && cd /sdcard/a23-backup
for p in boot vendor_boot dtbo vbmeta efs sec_efs persist modemst1 modemst2 fsg fsc; do
  dd if=/dev/block/by-name/$p of=$p.img
done
sha256sum *.img > SHA256SUMS
exit
adb pull /sdcard/a23-backup
```

Then put the stock device tree in this repo. ABL only starts a kernel that comes
with it, and the shim swaps in the mainline one:

```sh
unpack_bootimg --boot_img a23-backup/boot.img --out stock-boot
cp stock-boot/dtb backup/a23xq-stock.dtb      # backup/ is not committed
```

(If you have root on Android, `cat /sys/firmware/fdt` gives the same tree.)

## 2. Build the kernel and the boot image

```sh
mkdir -p ~/Development && cd ~/Development
git clone -b a23xq-next https://github.com/blueskychan-dev/linux-a23xq linux-mainline
git clone https://github.com/blueskychan-dev/a23xq-mainline
mkdir build-a23xq && cp a23xq-mainline/kernel/a23xq.config build-a23xq/.config
cp a23xq-mainline/scripts/build.env build-a23xq.env   # defines kmake
cd a23xq-mainline && scripts/mkboot.sh
```

You get:
- `out/boot-mainline.img`, for the `boot` partition only.
- `out/modules/lib/modules/<version>`, the kernel modules for the rootfs.

On NixOS, `kmake` also needs the openssl/elfutils headers through `HOSTCFLAGS`
(see the comments in `scripts/build.env`).

## 3. First boot: the initramfs

Flash the image to `boot` from TWRP:

```sh
adb push out/boot-mainline.img /tmp/
adb shell dd if=/tmp/boot-mainline.img of=/dev/block/by-name/boot
adb reboot
```

The phone boots mainline Linux. With no Linux root yet, it stays in the initramfs:

- The PC gets `172.16.42.2` over USB (NCM).
- `telnet 172.16.42.1` gives a root shell. `/dev/ttyACM0` is a serial shell too.
- Every UFS partition is read-only except `sda35` (userdata).

## 4. Install Arch Linux ARM to userdata

In the telnet shell on the phone:

```sh
mkfs.ext4 -F -L a23root /dev/sda35
mkdir -p /part && mount /dev/sda35 /part && mkdir /part/arch
echo arch > /part/.a23root          # boot /part/arch as the root
nc -l -p 1234 | tar -xzpf - -C /part/arch
```

On the PC, download `ArchLinuxARM-aarch64-latest.tar.gz` from archlinuxarm.org and
send it:

```sh
nc -N 172.16.42.1 1234 < ArchLinuxARM-aarch64-latest.tar.gz
```

Send the kernel modules the same way: run `nc -l -p 1234 | tar -xpf - -C /part/arch/usr/lib/modules`
on the phone, then this on the PC:

```sh
tar -C out/modules/lib/modules -cf - . | nc -N 172.16.42.1 1234
```

Then copy this repo's userspace files in: `rootfs/` to `/`, `ucm/ucm2/` to
`/usr/share/alsa/ucm2/`, and `scripts/arch-setup.sh` to `/tmp/`. Reboot the phone
with `reboot -f`. During the 3-second window, don't press any button, and it
switches to the Arch root.

## 5. Packages and setup

The Arch root needs internet: use Wi-Fi with `nmcli`, or share the PC's connection
over usb0. Install the packages, then run the setup script as root:

```sh
pacman -Syu base-devel networkmanager modemmanager bluez bluez-utils openssh \
  linux-firmware-qcom alsa-utils pipewire wireplumber qrtr libqmi \
  plasma-mobile plasma-nm plasma-pa plasma-settings powerdevil   # or: phosh phoc squeekboard
/tmp/arch-setup.sh "$(cat your-ssh-key.pub)"
```

Also build and install `rmtfs` and `tqftpserv` (from github.com/linux-msm). The modem
needs them. Plasma Dialer and Spacebar are in the AUR.

Then:

- **Firmware:** run `scripts/pull-firmware.sh` from the PC. It reads your phone's own
  Android firmware partitions and builds the `/lib/firmware` tree. Copy that tree to the
  phone.
- **Sensors:** build and install the packages in `packages/` (see its README). Copy
  `out/hexagonfs/` (made by `pull-firmware.sh`) to `/`, and enable
  `hexagonrpcd-adsp-sensorspd` and `iio-sensor-proxy`.
- **Cameras:** install `libcamera`, `libcamera-ipa` and `plasma-camera`. The
  `rootfs/` files set up the dma-buf heap and the HI5021 tuning file.
- **Factory MACs (optional):** put the Wi-Fi and Bluetooth factory addresses in
  `/etc/a23xq/macs` as `BT=..` and `WIFI=..`. They come from the efs backup. Keep this
  file on the phone, never in git.
- **Services:** enable `a23xq-audio`, `a23xq-voiced` and `a23xq-rtc-*`. For the shell,
  use `systemctl enable plasma-mobile` or `phosh`; `a23xq-shell plasma|phosh` switches
  between them.
- **Dual SIM:** `a23xq-sim 1|2` switches the active SIM. In Plasma Mobile, add the
  "SIM" tile in Settings → Quick Settings.
- Change the `alarm` password: `passwd alarm`.

## Later updates

A new kernel only needs the boot image and the modules. Over SSH:

```sh
scp out/boot-mainline.img root@172.16.42.1:/tmp/boot.img
ssh root@172.16.42.1 'blockdev --setrw /dev/sda25 && dd if=/tmp/boot.img of=/dev/sda25 conv=fsync && sync'
tar -C out/modules/lib/modules -cf - . | ssh root@172.16.42.1 'tar -C /usr/lib/modules -xf - && depmod -a'
```

`sda25` is `boot` on the test unit. Check with `ls -l /dev/disk/by-partlabel/boot`
before writing, and verify the sha256 after.

## Getting Android back

Flash your backed-up `boot.img` with TWRP, or the stock `AP` tar with Odin. Then
factory reset in recovery, which recreates `userdata`.

## In-call audio

`a23xq-voiced` watches ModemManager and routes the call through the ADSP when a call
is up:

```sh
a23xq-voice speaker     # loudspeaker
a23xq-voice earpiece    # earpiece (default)
```
