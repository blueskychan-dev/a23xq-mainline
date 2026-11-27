#!/usr/bin/env bash
# Pull the stock firmware from the phone's Android partitions (read-only) to
# backup/stock-fw/, then build the Linux firmware tree in out/firmware/lib/firmware.
#
# Sources (UFS partitions, all read-only under mainline):
#   modem     sda24 (vfat)  -> /vendor/firmware-modem   (modem.mdt/.bNN, wlanmdsp.mbn, modem_pr/)
#   apnhlos   sda19 (vfat)  -> /vendor/firmware_mnt     (adsp, cdsp, a615_zap, ...)
#   bluetooth sde5  (vfat)  -> /vendor/bt_firmware      (apbtfw*.tlv, apnv*.bin)
#   dsp       sda17 (ext4)  -> /vendor/dsp
#   super     sda28 (dynamic partitions) -> vendor image -> /vendor/firmware (touch fw, ...)
set -eu
cd "$(dirname "$0")/.."
PHONE=${PHONE:-root@172.16.42.1}
SSHO=(-o UserKnownHostsFile=${KNOWN_HOSTS:-$HOME/.ssh/known_hosts} -o ConnectTimeout=5)
S=backup/stock-fw
mkdir -p $S

pull_fs() { # name dev fstype
	local name=$1 dev=$2 fs=$3
	[ -e "$S/$name/.done" ] && { echo "  $name: already pulled"; return; }
	mkdir -p "$S/$name"
	ssh "${SSHO[@]}" "$PHONE" "set -e; m=\$(mktemp -d); mount -t $fs -o ro$( [ $fs = ext4 ] && echo ,noload ) /dev/$dev \$m; tar -C \$m -cf - .; umount \$m; rmdir \$m" | tar -C "$S/$name" -xf -
	touch "$S/$name/.done"
	echo "  $name: $(find "$S/$name" -type f | wc -l) files"
}

echo "== pulling small firmware partitions"
pull_fs modem sda24 vfat
pull_fs apnhlos sda19 vfat
pull_fs bluetooth sde5 vfat
pull_fs dsp sda17 ext4

echo "== pulling super (vendor) — ~8.4 GB"
if [ ! -e $S/vendor/.done ]; then
	[ -s $S/super.img ] || ssh "${SSHO[@]}" "$PHONE" "dd if=/dev/sda28 bs=4M 2>/dev/null" > $S/super.img
	T=$(mktemp -d)
	nix shell nixpkgs#android-tools -c lpunpack -p vendor $S/super.img "$T"
	mkdir -p $S/vendor
	if nix shell nixpkgs#erofs-utils -c dump.erofs "$T/vendor.img" >/dev/null 2>&1; then
		nix shell nixpkgs#erofs-utils -c fsck.erofs --extract=$S/vendor "$T/vendor.img" >/dev/null
	else
		nix shell nixpkgs#e2fsprogs -c debugfs -R "rdump /firmware $S/vendor" "$T/vendor.img" >/dev/null 2>&1
	fi
	rm -rf "$T"
	touch $S/vendor/.done
fi
echo "  vendor: $(find $S/vendor -type f | wc -l) files"

echo "== building out/firmware"
F=out/firmware/lib/firmware
D=$F/qcom/sm6375/samsung/a23xq
rm -rf out/firmware && mkdir -p $D $F/qca/samsung/a23xq $F/ath10k/WCN3990/hw1.0
SQ=tools/pil-squasher
findf() { find $S -type f -name "$1" | head -n1; }
squash() { # name -> $D/name.mbn
	local mdt; mdt=$(findf "$1.mdt")
	[ -n "$mdt" ] || { echo "  WARN: $1.mdt not found"; return; }
	$SQ "$D/$1.mbn" "$mdt" && echo "  $1.mbn"
}
squash modem; squash adsp; squash cdsp; squash a615_zap
for f in wlanmdsp.mbn modemr.jsn adspr.jsn adsps.jsn adspua.jsn cdspr.jsn; do
	p=$(findf $f); [ -n "$p" ] && cp "$p" $D/ && echo "  $f"
done
mp=$(find $S -type d -name modem_pr | head -n1); [ -n "$mp" ] && cp -r "$mp" $D/ && echo "  modem_pr/"
# GPU microcode (also in linux-firmware)
p=$(findf a630_sqe.fw); [ -n "$p" ] && mkdir -p $F/qcom && cp "$p" $F/qcom/ && echo "  a630_sqe.fw"
# Bluetooth NVM + rampatch (WCN3988)
for f in apnv11.bin apbtfw11.tlv; do p=$(findf $f); [ -n "$p" ] && cp "$p" $F/qca/samsung/a23xq/ && echo "  qca/samsung/a23xq/$f"; done
# Touch firmware (flashless TD4375: downloaded at every power-on)
p=$(findf td4375_a23xq_boe.bin); [ -n "$p" ] && cp "$p" $F/ && echo "  td4375_a23xq_boe.bin"
# WiFi board files: all candidates; the right one is picked after ath10k reports its board id
mkdir -p out/firmware/bdwlan && find $S -type f -name 'bdwlan*' -exec cp {} out/firmware/bdwlan/ \;
echo "  bdwlan candidates: $(ls out/firmware/bdwlan | wc -l)"
du -sh out/firmware
