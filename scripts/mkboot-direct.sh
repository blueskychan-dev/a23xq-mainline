#!/usr/bin/env bash
# OLD: direct v2/v3 images with a mainline dtb. Samsung ABL hangs on these (docs/SURVEY.md). Kept for reference; use mkboot.sh.
# Build a header v2 Android boot image for a23xq from the mainline build.
# Output: out/boot-mainline.img (+ .tar for Odin). Only for the boot partition.
set -eu
cd "$(dirname "$0")/.."
BUILD=${BUILD:-$HOME/Development/build-a23xq}
BB=${BB:-$(nix build --no-link --print-out-paths nixpkgs#pkgsCross.aarch64-multiplatform.pkgsStatic.busybox)}
OUT=out
CMDLINE="console=tty0 clk_ignore_unused pd_ignore_unused rdinit=/init loglevel=7 printk.devkmsg=on"

# initramfs
R=$(mktemp -d)
trap 'rm -rf "$R"' EXIT
mkdir -p "$R"/{bin,sbin,proc,sys,dev,tmp,etc}
cp "$BB/bin/busybox" "$R/bin/busybox"
ln -s busybox "$R/bin/sh"   # the rest are linked by /init (busybox --install)
install -m 755 initramfs/init "$R/init"
(cd "$R" && find . | sort | cpio -o -H newc --owner=0:0 --quiet | gzip -9) > "$OUT/initramfs.cpio.gz"

DTB="$BUILD/arch/arm64/boot/dts/qcom/sm6375-samsung-a23xq.dtb"
KERNEL="$BUILD/arch/arm64/boot/${KIMG:-Image}"
if [ "${HDR:-3}" = 2 ]; then
	# Header v2: dtb inside boot. Samsung's bootloader did not start it (2026-11-28).
	mkbootimg --header_version 2 --kernel "$KERNEL" --ramdisk "$OUT/initramfs.cpio.gz" --dtb "$DTB" \
		--cmdline "$CMDLINE" --base 0x00000000 --kernel_offset 0x00008000 --ramdisk_offset 0x02000000 \
		--tags_offset 0x01e00000 --dtb_offset 0x01f00000 --pagesize 4096 \
		--os_version 14.0.0 --os_patch_level 2025-09 -o "$OUT/boot-mainline.img"
else
	# Header v3, same layout as stock: kernel+initramfs in boot, dtb in vendor_boot.
	# Board name SRPVE23A017 and addresses copied from the stock vendor_boot.
	(R2=$(mktemp -d) && cd "$R2" && echo . | cpio -o -H newc --owner=0:0 --quiet | gzip -9 && rm -rf "$R2") > "$OUT/vendor-ramdisk-empty.cpio.gz"
	mkbootimg --header_version 3 --kernel "$KERNEL" --ramdisk "$OUT/initramfs.cpio.gz" \
		--os_version 14.0.0 --os_patch_level 2025-09 -o "$OUT/boot-mainline.img"
	mkbootimg --header_version 3 --vendor_boot "$OUT/vendor_boot-mainline.img" \
		--vendor_ramdisk "$OUT/vendor-ramdisk-empty.cpio.gz" --dtb "$DTB" --vendor_cmdline "$CMDLINE" \
		--board SRPVE23A017 --base 0x00000000 --kernel_offset 0x00008000 --ramdisk_offset 0x02000000 \
		--tags_offset 0x01e00000 --dtb_offset 0x01f00000 --pagesize 4096
fi

size=$(stat -c%s "$OUT/boot-mainline.img")
[ "$size" -le 100663296 ] || { echo "image too big for boot (96 MiB): $size"; exit 1; }
(cd "$OUT" && cp boot-mainline.img boot.img && tar -H ustar -cf boot-mainline.tar boot.img && rm boot.img)
ls -la "$OUT"
