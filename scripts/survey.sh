#!/usr/bin/env bash
# Phase 0 survey: read-only over adb. Needs root on the phone (su).
# Text output -> docs/, firmware blobs -> backup/ (gitignored).
# Nothing is written to the phone except a temp copy of the fdt in /data/local/tmp.
set -u
cd "$(dirname "$0")/.."
D=docs B=backup/firmware
mkdir -p "$D" "$B"

adb get-state >/dev/null 2>&1 || { echo "no adb device"; exit 1; }
su() { adb shell "su -c '$1'" 2>&1 | tr -d '\r'; }
sh() { adb shell "$1" 2>&1 | tr -d '\r'; }

echo "== device"
{
  sh 'getprop ro.product.model; getprop ro.product.device; getprop ro.build.fingerprint'
  sh 'getprop ro.boot.bootloader; getprop ro.boot.hardware; getprop ro.boot.verifiedbootstate'
  sh 'uname -a; cat /proc/cmdline' ; su 'cat /proc/cmdline'
  sh 'cat /proc/cpuinfo | tail -n 8; cat /proc/meminfo | head -3'
} > "$D/device.txt"

echo "== device tree"
su 'cp /sys/firmware/fdt /data/local/tmp/fdt.dtb && chmod 644 /data/local/tmp/fdt.dtb'
adb pull /data/local/tmp/fdt.dtb backup/a23xq-stock.dtb >/dev/null
sh 'rm /data/local/tmp/fdt.dtb'
nix shell nixpkgs#dtc -c dtc -q -I dtb -O dts -o "$D/a23xq-stock.dts" backup/a23xq-stock.dtb \
  && echo "  -> $D/a23xq-stock.dts"

echo "== partitions"
{
  su 'ls -l /dev/block/by-name/'
  echo; su 'cat /proc/partitions'
  echo; su 'for p in boot recovery vendor_boot dtbo vbmeta init_boot; do b=/dev/block/by-name/$p; [ -e $b ] && echo "$p $(blockdev --getsize64 $b)"; done'
} > "$D/partitions.txt"

echo "== boot image header (read 4 KiB of boot only)"
adb exec-out "su -c 'dd if=/dev/block/by-name/boot bs=4096 count=1 2>/dev/null'" > backup/boot-header.bin
python3 -I - backup/boot-header.bin > "$D/boot-header.txt" <<'EOF'
import struct, sys
h = open(sys.argv[1], 'rb').read()
print("magic", h[:8])
ver = struct.unpack_from('<I', h, 40)[0]
print("header_version", ver)
if ver >= 3:
    ks, rs, osv, hs = struct.unpack_from('<IIII', h, 8)
    print("kernel_size", ks, "ramdisk_size", rs, "header_size", hs)
else:
    ks, ka, rs, ra, ss, sa, ta, ps = struct.unpack_from('<8I', h, 8)
    print("kernel_size", ks, "kernel_addr", hex(ka), "ramdisk_size", rs, "ramdisk_addr", hex(ra))
    print("tags_addr", hex(ta), "page_size", ps)
    print("cmdline", h[64:64+512].split(b'\0')[0].decode(errors='replace'))
EOF

echo "== dmesg / hardware"
su 'dmesg' > "$D/dmesg.txt"
{
  echo "# modules"; su 'lsmod'
  echo; echo "# input"; sh 'cat /proc/bus/input/devices'
  echo; echo "# panel"; su 'cat /sys/class/lcd/panel/lcd_type /sys/class/lcd/panel/window_type 2>/dev/null'
  echo; echo "# power_supply"; su 'ls /sys/class/power_supply/'
  echo; echo "# regulators"; su 'cat /sys/class/regulator/*/name 2>/dev/null | sort -u'
  echo; echo "# i2c/spi"; su 'ls /sys/bus/i2c/devices/ /sys/bus/spi/devices/'
  echo; echo "# sound"; su 'cat /proc/asound/cards'
  echo; echo "# wlan"; su 'cat /sys/kernel/wifi/* 2>/dev/null; ls /sys/class/net/'
} > "$D/hardware.txt"
grep -iE 'panel|dsi|mdss|touch|nt36|lxs|td4150|wcn|wlan|cnss|bt|charger|fuel|pmic|pm6125|pm6350|pmr735|ufs|dwc3' "$D/dmesg.txt" > "$D/dmesg-hw.txt"

echo "== firmware list + blobs"
su 'ls -lR /vendor/firmware /vendor/firmware_mnt/image /vendor/firmware-modem 2>/dev/null' > "$D/firmware-list.txt"
for dir in /vendor/firmware_mnt/image /vendor/firmware; do
  for f in $(su "ls $dir 2>/dev/null" | grep -iE '^(modem|adsp|cdsp|wlan|a6|a619|a630|zap|ipa|venus|bdwlan|amss|qca|wcn|htbin|crnv|msbtfw|mbn)|\.(mbn|b[0-9]+|mdt)$'); do
    adb exec-out "su -c 'cat $dir/$f'" > "$B/$f"
  done
done
ls "$B" | wc -l | xargs echo "  blobs saved:"

scripts/redact.sh
echo "done. Review docs/, then commit."
