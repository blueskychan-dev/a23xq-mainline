# Mainline Linux on the Samsung Galaxy A23 5G (a23xq)

Mainline Linux (7.4-rc4) for the **Samsung Galaxy A23 5G, SM-A236E / SM-A236B
(codename a23xq, Qualcomm SM6375 / Snapdragon 695)**. Arch Linux ARM runs on the
phone as a daily-driver test system, with Plasma Mobile or Phosh.

- Kernel: [blueskychan-dev/linux-a23xq](https://github.com/blueskychan-dev/linux-a23xq),
  branch `a23xq-next`. It contains all the other branches: `a23xq` → `a23xq-display` →
  `a23xq-audio` → `a23xq-voice` → `a23xq-next`.
- This repo holds the device tree, the boot-image tooling (the dtb-swap shim), the
  initramfs, the userspace config (UCM, systemd units, helper scripts) and the docs.

> **Status: experimental.** Installing it wipes `userdata` (Android data is lost).
> Use the TUI installer (`installer/a23xq-install`, new and not yet tested on a
> phone: dry-run it first) or the manual steps in [docs/INSTALL.md](docs/INSTALL.md).

## What works

| Area | Status | Notes |
|---|---|---|
| Boot | ✅ | Samsung ABL → dtb-swap shim → mainline kernel and dtb (ABL hangs with a mainline dtb on its own) |
| UFS storage | ✅ | HS-G3, all LUNs. Android partitions are kept read-only |
| CPU | ✅ | 8 cores, cpufreq (300 MHz – 2.2 GHz), thermal zones |
| Display | ✅ | BOE BS066FBM panel, 1080×2408 @ 120 Hz, DSC |
| Touchscreen | ✅ | Synaptics TouchComm SPI (TD4375 TDDI) |
| GPU | ✅ | Adreno 619, Mesa freedreno, GLES 3.2 |
| Wi-Fi | ✅ | WCN3988 (ath10k-snoc), factory MAC from efs |
| Bluetooth | ✅ | WCN3988, factory address from efs |
| Modem | ✅ | LTE / 5G NR registration, SMS (ModemManager over QRTR) |
| Voice calls | ✅ | In-call audio both ways through the ADSP (q6voice, VoiceMMode1), routed automatically by `a23xq-voiced`; earpiece by default, and the dialer's speaker and mute buttons work (Plasma Dialer, GNOME Calls) |
| Earpiece | ✅ | WCD937x EAR output (needs the HPHL SoundWire port) |
| Speaker | ✅ | TAS2562 amp, as loud as on Android |
| Main microphone | ✅ | |
| Battery / charger | ✅ | SM5714 charger and fuel gauge |
| Buttons | ✅ | Power, volume up and down |
| Vibrator | ✅ | |
| Suspend | ✅ | s2idle (the firmware rejects PSCI deep sleep); wakes on the power key and RTC |
| Clock | ✅ | Kept across reboots by a saved RTC offset (the PMIC RTC can't be set) |
| USB (device) | ✅ | NCM networking (172.16.42.1) and a serial console |
| USB-C port | ✅ | SM5714 Type-C driver: role detection, host mode (OTG) with VBUS; the SM5714 MUIC switch is set to USB in host mode |
| USB host | ✅ | USB 2.0: hubs, mice/keyboards, USB-C headphones (USB audio) |
| Flashlight | ✅ | SM5714 torch (`white:torch`), Plasma Mobile flashlight tile |
| Auto-rotate | ✅ | Accelerometer through the ADSP sensor core |
| GPS | ✅ | Modem GNSS through ModemManager and geoclue (the engine lock is cleared at boot) |
| Front camera | ✅ | GalaxyCore GC08A3 8 MP through CAMSS, libcamera software ISP, Plasma Camera |
| Plasma Mobile / Phosh | ✅ | Plasma Dialer and Spacebar for calls and SMS |

## Partly working or untested

| Area | Status | Notes |
|---|---|---|
| Mobile data | 🟡 | IPA v4.11 data path connects; traffic untested (no data plan) |
| Second microphone | 🟡 | Untested |
| Battery life in suspend | 🟡 | Not yet measured overnight; incoming call wake from suspend still to test |
| Echo cancellation in calls | 🟡 | Off: the ECNS topologies need Android's ACDB calibration and output silence without it |
| Sensors | 🟡 | Accelerometer, gyroscope and magnetometer through the ADSP sensor core (hexagonrpcd + libssc + iio-sensor-proxy, see `packages/`); the daemon is stopped for each suspend, because a DSP call during the s2idle freeze crashes the ADSP. There is no proximity or light sensor chip (Android uses the touchscreen for proximity) |
| Rear camera | 🟡 | SK Hynix HI5021 50 MP (new driver), 4080×3060 at 30 fps binned, with a libcamera tuning file. The DW9825A focus motor works (`focus_absolute` on the lens subdev), but libcamera's software ISP has no autofocus algorithm yet. The GPU debayer runs 4080×3060 at 30 fps (it fails only for output widths that aren't a multiple of 16, e.g. 2040). Some units ship an S5KJN1 instead |
| Audio after an ADSP crash | 🟡 | The sound card does not come back until a reboot |
| Dual SIM | 🟡 | One SIM at a time: switch with the "SIM" quick setting in Plasma Mobile or `a23xq-sim 1\|2` (ModemManager can't run both at once) |

## Not working yet

| Area | Notes |
|---|---|
| Fingerprint | Very hard: the sensor (Goodix GW36T3) is owned by TrustZone and only Samsung's closed fingerprint app can read it; skipped for now |
| External display | Not possible over USB-C: the port is USB 2.0 only (no SuperSpeed or DisplayPort lanes, so no DP Alt Mode or DeX). A DisplayLink USB adapter (evdi) could work over USB host |
| Wired headset (3.5 mm) | Jack and UCM profiles are in place, but plug-in detection doesn't fire; not pursued |
| kexec | Hangs the phone. Only needed for a Linux boot menu (petitboot style); UEFI + GRUB would cover that |

## Repo layout

| Path | Contents |
|---|---|
| `dts/` | Board device tree (also in the kernel tree) |
| `shim/` | dtb-swap shim: makes ABL boot the mainline kernel with the mainline dtb |
| `initramfs/` | Minimal busybox initramfs: USB networking, rescue shell, `switch_root` to the rootfs |
| `kernel/a23xq.config` | Kernel config the phone runs |
| `scripts/mkboot.sh` | Builds the kernel, modules and `out/boot-mainline.img` |
| `scripts/pull-firmware.sh` | Copies the firmware from the phone's own Android partitions (read-only) |
| `scripts/arch-setup.sh` | Sets up an Arch Linux ARM rootfs for the phone |
| `installer/` | TUI installer: backups, boot image, rootfs, firmware and setup (see its README) |
| `rootfs/` | Files installed into the rootfs: systemd units, `a23xq-*` helpers, WirePlumber config |
| `ucm/` | ALSA UCM2 config for the sound card |
| `packages/` | Arch PKGBUILDs for the sensor stack |
| `docs/` | Hardware survey, stock device tree, boot logs (device identifiers redacted) |

Firmware is **not** in this repo. It comes from your own phone (`scripts/pull-firmware.sh`).

## Safety

- Images only go to the `boot` partition. Keep a backup of your stock `boot` and TWRP.
- Never write to `modem`, `efs`, `sec_efs`, `persist`, `modemst1/2` or `fsg`. Back up `efs`
  before you start.
- Download mode (Odin) always works for recovery: flash the stock firmware to get Android back.

## Plans

- TUI flasher / installer
- Fedora, Void and NixOS rootfs with the same kernel
- Camera autofocus algorithm and a faster ISP; DisplayLink
- UEFI (separate project, a Mu-Silicium device port): boots generic ARM64 ISOs, and would replace the dtb-swap shim
