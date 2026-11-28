# Galaxy A23 5G (a23xq): mainline Linux + UEFI plan

Next project after the Wonderful Kernel work. Goal: run native Linux
(Fedora, Arch, Void, NixOS, or a mobile UI such as postmarketOS with
Phosh/Plasma Mobile) on the A23 5G, and a UEFI firmware that can boot
generic ARM64 Linux ISOs. Windows is a curiosity only (see below).

## Rules

- Push to **blueskychan-dev** on GitHub, **not** wonderful-mobile.
- Plain commit messages. No AI or co-author lines.
- Commit and push only when asked. Experiments go on branches.
- Start after the Wonderful work is finished (next up there: update to 5.4.302 LTS).

## Device facts

| Item | Value |
|---|---|
| Model | SM-A236B / SM-A236E (a23xq), Samsung Galaxy A23 5G |
| SoC | Qualcomm SM6375 (Snapdragon 695), Kryo 660 (2x A78 + 6x A55), codename holi/blair |
| GPU | Adreno 619 |
| RAM | ~7.4 GB on the test unit (models with 4/6/8 GB exist) |
| Storage | UFS |
| Panel/touch | Varies by unit. Vendor modules seen: novatek_ts_nt36523, lxs_ts, ovt_td4150_spi |
| Wi-Fi/BT | Qualcomm WCN (vendor module qca_cld3_wlan); exact chip TBD |
| Audio | Qualcomm (bolero/wcd937x) + tas256x amp |
| Bootloader | Unlocked. Download mode (Odin) and TWRP available, so recovery is safe |
| Android kernel | Samsung msm-5.4 (5.4.254); source in ~/Development/stock_kernel |

## Phases

### 0. Survey (read-only, over adb)
- [x] Dump live device tree: `/sys/firmware/fdt` -> dtc -> a23xq-stock.dts
- [x] Partition layout (`/dev/block/by-name`), boot image header version and size limits
- [x] Panel ID and timings, touch controller, charger/fuel gauge, PMICs (from the stock DT and dmesg)
- [x] Wi-Fi/BT chip and firmware file names (`/vendor/firmware*`)
- [x] Back up the stock firmware blobs needed later (modem, adsp, cdsp, wlan, gpu zap shader)
- [x] Save everything in the project repo under `docs/` (see docs/SURVEY.md)

### 1. First mainline boot
- [x] Start from upstream `sm6375.dtsi` and the Sony Xperia 10 IV (pdx225) dts
- [x] `sm6375-samsung-a23xq.dts`: memory, reserved memory, simple-framebuffer from the bootloader splash
- [x] Package as an Android boot image that Samsung's bootloader accepts (header version, dtb placement, AVB/vbmeta)
- [x] Logs without UART: USB gadget (ECM/NCM networking or ACM serial), pstore/ramoops for the previous boot
- [x] Goal: shell over USB networking with a minimal initramfs (2026-11-28)

### 2. Core hardware
- [~] UFS storage (read-only verified 2026-11-28: HS-G3 rate B, 1 lane, all 6 LUNs + GPT), USB (dwc3) gadget works; host mode TODO
- [ ] CPU frequency (cpufreq-hw), thermal, regulators (RPMh)
- [x] Power key and volume keys, battery/charger, fuel gauge (SM5714)
- [x] Goal: boots a real rootfs from UFS or USB (2026-11-28: Alpine 3.24 on userdata, sda35, LABEL=a23root)

### 3. Display, touch, GPU
- [x] DPU/DSI display path; BOE BS066FBM panel driver (branch a23xq-display), 1080x2408@120
- [x] Touchscreen: Synaptics TouchComm SPI (TD4375 TDDI, host-downloaded firmware)
- [x] Adreno 619 via the upstream msm DRM driver + zap shader firmware (FD619, GLES 3.2)
- [x] Goal: graphical session (GPU-composited Phosh)

### 4. Distros
- [ ] postmarketOS device package (local only, not upstreamed: pmOS does not accept AI-assisted contributions)
- [ ] Distro-neutral support layer (firmware, UCM, a23xq-* services) + a TUI installer/flasher
- [~] Arch Linux ARM + Phosh done (sda35:/arch, scripts/arch-setup.sh); Fedora aarch64, Void aarch64 rootfs using the same kernel and dtb
- [ ] NixOS: same kernel and dtb in a flake/module (fits ~/Development/nixos-config)

### 5. Extras (hardest, may never be complete)
- [x] Wi-Fi/BT (ath10k-snoc, WCN3988, factory addresses from efs)
- [~] Audio (branch a23xq-audio): speaker (TAS2562 on i2c10) and main mic through PipeWire with UCM2 (ucm/); headphones, earpiece, headset mic untested; mic gain low; SoundWire runtime PM forced on as a workaround
- [~] Suspend: s2idle wakes after ~0.6 s (RTC is the only wakeup source seen); needs a PM_DEBUG kernel
- [x] Vibrator (gpio-vibrator, GPIO100); clock kept across reboots by a saved RTC offset (the PMIC RTC can't be set)
- [ ] Flashlight (SM5714 flash LED)
- [ ] Sensors: behind the ADSP SSC (needs hexagonrpcd/libssc)
- [~] Modem: registers on LTE, SMS/QMI via ModemManager, IPA v4.11 data path connects (traffic untested: no data plan); calls need audio
- [ ] Cameras

## UEFI

- Approach: Project Mu / EDK2 for SM6375, packaged as a boot image so
  Samsung's bootloader starts it like a kernel. Prior work: Renegade
  Project, edk2-msm, the WOA phone projects.
- From UEFI: GRUB or systemd-boot -> generic ARM64 Linux ISOs from USB-C or UFS.
  UEFI passes the device tree. ISOs only boot properly once mainline supports the board (phase 2-3).
- Windows on Arm: no Qualcomm drivers for SM6375 (UFS, USB, display, GPU).
  Experiment only, after UEFI works: GOP framebuffer first, own drivers in test-signing mode.

## Safety

- Keep a stock `boot` backup and TWRP. Test images go only to the `boot` partition.
- Odin/Download mode is always available for recovery.
- Don't touch modem/efs/persist partitions. Back up efs before any experiments.

## Links

- Upstream SM6375 support: `arch/arm64/boot/dts/qcom/sm6375*.dts*` in mainline Linux
- postmarketOS wiki: https://wiki.postmarketos.org
- Qualcomm CLO msm-5.4 (reference): https://git.codelinaro.org/clo/la/kernel/msm-5.4
- Project Mu: https://microsoft.github.io/mu/

## Status log

- 2026-11-28: plan written.
- 2026-11-28: phase 0 survey done (docs/SURVEY.md). Panel TD4375 + DSC, touch ovt_tcm_spi, WCN3988, SM5714 charger.
- 2026-11-28: backed up efs, sec_efs, modemst1/2, fsg, fsc, persist, boot (Wonderful), vendor_boot, dtbo, vbmeta to backup/partitions/. docs/ redacted (scripts/redact.sh).
- 2026-11-28: phase 1 image built (mainline 7.4-rc4, branch a23xq in ~/Development/linux-mainline). Header v2 boot image with dtb in boot: out/boot-mainline.img. Not flashed yet.
- 2026-11-28: ABL hangs with a mainline dtb (v2 and v3 both). Boots our kernel only with the stock dtb appended (Mu-Silicium recipe). Next: port Mu-Silicium UEFI (base: gta9pwifiPkg, SM6375) to a23xq, then GRUB -> mainline. See docs/SURVEY.md "Boot tests".
- 2026-11-28: **FIRST MAINLINE BOOT.** dtb-swap shim (shim/) boots 7.4-rc4 with the mainline dtb. 8 CPUs, 7 GB RAM, simpledrm console on screen, USB NCM + telnet shell, ramoops. Log: docs/dmesg-mainline-first-boot.txt. Phase 1 done.
- 2026-11-28: UFS works on mainline: new qcom,sm6375-qmp-ufs-phy (= SC7280 tables, verified register-by-register against downstream yupik no-G4, 1 lane, no MULTI_LANE_CTRL1) + ufshc/phy nodes. KM8L9001JM 128 GB, HS-G3 rate B. dtbo reads back identical to the Android backup. Devices forced read-only by /init.
- 2026-11-28: userdata (sda35) wiped and formatted ext4 LABEL=a23root (Android data gone; factory reset in recovery to get Android back). Alpine 3.24.4 installed offline (scripts/apk-fetch.sh + scripts/alpine-setup.sh). initramfs switches root after a 3 s button window. SSH root@172.16.42.1 (key only). Linux reboot works (19 s). Phase 2 rootfs goal done.
- 2026-11-28: Arch Linux ARM + Phosh installed in sda35:/arch (Alpine kept at the partition root as rescue; /.a23root selects). Helper agents drafted touch (Synaptics TouchComm SPI), GPU (A619) + display (MDSS/DSI + BOE BS066FBM panel), SM5714 battery/charger, WiFi/BT/modem DT; merged on a23xq (display stage on a23xq-display). kexec test hung the phone (kexec not usable yet). Firmware must be pulled from the phone (scripts/pull-firmware.sh).
- 2026-11-28: Arch + Phosh is the daily root. Fixed on the way: IPA v4.11 (modem crashed every 10 s without it, taking WiFi down), A619_holi catalog used full-GMU funcs (SoC reset on first GPU open), GPI SPI segments over 64k (touch ROMBOOT download), BT UART alias + BT_HCIUART_QCA, refgen turned off as unused (panel blinking), dispcc sleep/xo branch halt checks (dispcc/MDSS failed to probe), Adreno SMMU compatible (per-process page tables), touch retry after the panel's TDDI reset. Firmware-loading drivers are modules (load after switch_root). Flashing is dd to sda25 over SSH. Known-good images: out/boot-known-good.img (pre-mainline-rootfs), out/boot-known-good-display.img (current).
- 2026-11-28 (evening): kernel sources published to github.com/blueskychan-dev/linux-a23xq (branches a23xq, a23xq-display, a23xq-audio). Audio: LPI pinctrl, VA macro without NPL clock, I2C10 pin function fix (qup14) at 400 kHz, sm8250 card for a23xq, UCM2 config; speaker + mic work in PipeWire. Charger poll moved to the freezable workqueue (suspend). Vibrator added. Clock restored at boot from a saved RTC offset (a23xq-rtc-* units). GNOME Settings/Software, Flathub, Firefox (mobile-config-firefox) installed. Current image: out/boot-audio.img.
