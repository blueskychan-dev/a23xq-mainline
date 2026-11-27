# Phase 0 survey: SM-A236E (a23xq), 2026-11-28

Collected by `scripts/survey.sh` over adb (KernelSU root), while running
Wonderful kernel 5.4.254-0.9 on firmware A236EXXSHEZI1 (Android 14).
Raw output is in this directory; firmware blobs are in `../backup/` (not in git).

## Board
- Board: "Samsung A23XQ PROJECT (board-id,10)", revision 11, dtb_idx=0, dtbo_idx=3
- RAM: 8 GB (dram_info 01,08,10,8G), 7.4 GB visible
- SKU: hcesim, CSC THL

## Boot
- Boot image **header v3**, so the dtb comes from `vendor_boot` / dtbo, not from `boot`
- Partition sizes: boot, recovery and vendor_boot are 96 MiB each; dtbo 8 MiB; vbmeta 64 KiB
- verifiedbootstate=orange (unlocked)
- Stock kernel 41.6 MB (uncompressed Image), ramdisk 0.8 MB
- UFS host at 4804000.ufshc, USB at 4e00000.dwc3
- Debug UART: /dev/ttyHS5 (`nohyp_uart`, console=null)

## Display
- Panel: **BOE panel, OmniVision (ex-Synaptics) TD4375 TDDI, "A23XQ_TD4375_BS066FBM"**, lcd_id 5B6220
- 1080x2408 @ 120 Hz, video mode, 4 lanes, **DSC 1.1** (slice 540x8, 8 bpp)
- Porches: H pulse/back/front 20/106/148, V 8/10/38
- Physical size 68 x 152 mm
- Backlight: ktz8864b over I2C (33-0011)
- Splash framebuffer: `0x85200000`, size 0xb00000. A 1080x2408x4 buffer fits, so
  simple-framebuffer uses stride 4320, a8r8g8b8 (verify the format on first boot)

## Touch
- **ovt_tcm_spi bound on spi0.1** (OmniVision TD4375 TCM). The nt36523 and lxs_ts modules
  load but don't bind on this unit. Mainline has no driver for it; check
  how close it is to the Synaptics TCM (`hid-over-spi`/`synaptics_tcm`) protocol

## Power
- PMIC: PM6125 (pm6125_lNN regulators); camera PMIC s2mpb03
- Charger/fuel gauge/PD: **SM5714** (i2c 35-0049, 35-0033); direct charger **HL7132** (35-005e)
- No mainline drivers for SM5714 or HL7132

## Audio
- holi-mtp-snd-card: bolero (rx/tx/va macro) + WCD937x + TAS256x amp (18-004c)

## Wireless
- BT SoC version 0x40020150 = **WCN3988** (same as Xperia 10 IV) -> ath10k-snoc + btqca
- Wi-Fi firmware: wlanmdsp.mbn, bdwlan.* board files

## Other
- NFC: ST21NFC (34-0008); grip sensor ISG6320 (32-0028)
- Input: qpnp_pon (power), gpio-keys (volume)

## GPU firmware present
- a630_sqe.fw, a619_gmu.bin, a615_zap.* (mdt split). Mainline a619 uses
  a630_sqe + a619_gmu + a615_zap: all present

## Notes
- dmesg has a workqueue WARN at `__flush_work` (binder, around 478 s) on the
  Wonderful kernel. Not related to this project. Look at it in the Wonderful repo.

## Boot tests (2026-11-28)
Samsung ABL (A236EXXSHEZI1) and a mainline kernel:

| boot | dtb | vendor_boot / dtbo | Result |
|---|---|---|---|
| v2, Image.gz | mainline, in header | stock / stock | hangs on logo + warning panel, ABL keeps USB (04e8:685d) |
| v2, Image | mainline, in header | stock / stock | same |
| v2, Image | mainline, in header | stock / no-op overlay | same |
| v3, Image | mainline, in vendor_boot | custom / no-op | same |
| v2, Image.gz + appended dtb | **stock A23 dtb** | stock / stock | **ABL hands off**: warning panel gone, USB drops, kernel runs blind |

Conclusion: ABL only starts a kernel when it gets a stock-style dtb (it edits Samsung nodes
before jumping). A mainline dtb can't be passed directly; a middle stage is needed
(Mu-Silicium UEFI, as on the Galaxy Tab A9+ gta9pwifi, also SM6375; or U-Boot) that receives the
stock dtb from ABL and then boots Linux with the mainline dtb.
| v2, gzip(**shim** + mainline dtb + Image) + appended stock dtb | stock for ABL, **mainline for Linux** | stock / stock | **Mainline boots**: fb console, USB NCM shell (2026-11-28) |
