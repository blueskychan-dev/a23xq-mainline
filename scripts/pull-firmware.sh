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
#   persist   sda5  (ext4)  -> /mnt/vendor/persist      (sensors/registry only)
#
# Two sources:
#   default      over SSH from the phone running mainline Linux (PHONE=root@172.16.42.1)
#   FW_IMAGES=d  from raw partition images in d/ (modem.img apnhlos.img dsp.img
#                persist.img super.img), e.g. read in TWRP with adb by installer/.
#                Nothing touches the phone in this mode.
set -eu
cd "$(dirname "$0")/.."
PHONE=${PHONE:-root@172.16.42.1}
SSHO=(-o UserKnownHostsFile=${KNOWN_HOSTS:-$HOME/.ssh/known_hosts} -o ConnectTimeout=5)
S=backup/stock-fw
mkdir -p $S

FW_IMAGES=${FW_IMAGES:-}
[ -z "$FW_IMAGES" ] || FW_IMAGES=$(cd "$FW_IMAGES" && pwd)
# Copy a filesystem image's contents (or one subdirectory of it) to a local directory.
img_extract() { # image fstype dest [subdir]
	local img=$1 fs=$2 dest=$3 sub=${4:-}
	[ -s "$img" ] || { echo "missing $img"; exit 1; }
	if [ "$fs" = vfat ]; then
		nix shell nixpkgs#mtools -c mcopy -s -n -i "$img" '::*' "$dest/"
	else
		# rdump warns that it can't chown as a normal user; the files are fine
		nix shell nixpkgs#e2fsprogs -c debugfs -R "rdump /$sub $dest" "$img" 2>&1 | grep -v 'changing ownership' || true
	fi
	[ -n "$(ls -A "$dest")" ] || { echo "nothing extracted from $img"; exit 1; }
}

pull_fs() { # name dev fstype
	local name=$1 dev=$2 fs=$3
	[ -e "$S/$name/.done" ] && { echo "  $name: already pulled"; return; }
	mkdir -p "$S/$name"
	if [ -n "$FW_IMAGES" ]; then
		img_extract "$FW_IMAGES/$name.img" $fs "$S/$name"
		touch "$S/$name/.done"
		echo "  $name: $(find "$S/$name" -type f | wc -l) files"
		return
	fi
	ssh "${SSHO[@]}" "$PHONE" "set -e; m=\$(mktemp -d); mount -t $fs -o ro$( [ $fs = ext4 ] && echo ,noload ) /dev/$dev \$m; tar -C \$m -cf - .; umount \$m; rmdir \$m" | tar -C "$S/$name" -xf -
	touch "$S/$name/.done"
	echo "  $name: $(find "$S/$name" -type f | wc -l) files"
}

echo "== pulling small firmware partitions"
pull_fs modem sda24 vfat
pull_fs apnhlos sda19 vfat
# bluetooth (sde5) is blank (0xff) on this unit; BT firmware comes from vendor/modem instead
pull_fs dsp sda17 ext4

echo "== pulling the sensor registry from persist (read-only)"
if [ ! -e $S/persist/.done ]; then
	mkdir -p $S/persist
	if [ -n "$FW_IMAGES" ]; then mkdir -p $S/persist/sensors && img_extract "$FW_IMAGES/persist.img" ext4 $S/persist/sensors sensors/registry
	else ssh "${SSHO[@]}" "$PHONE" "set -e; m=\$(mktemp -d); mount -t ext4 -o ro,noload /dev/sda5 \$m; tar -C \$m -cf - sensors/registry; umount \$m; rmdir \$m" | tar -C $S/persist -xf -
	fi
	touch $S/persist/.done
fi

echo "== pulling super (vendor) — ~8.4 GB"
if [ ! -e $S/vendor/.done ]; then
	if [ -n "$FW_IMAGES" ]; then [ -e $S/super.img ] || ln -s "$FW_IMAGES/super.img" $S/super.img
	else [ -s $S/super.img ] || ssh "${SSHO[@]}" "$PHONE" "dd if=/dev/sda28 bs=4M 2>/dev/null" > $S/super.img
	fi
	T=$(mktemp -d)
	nix shell nixpkgs#android-tools -c lpunpack -p vendor $S/super.img "$T"
	mkdir -p $S/vendor
	# vendor is f2fs on this unit (no userspace extractor): list inodes with a
	# dry-run fsck and dump the files we need one by one (dump.f2fs -> ./lost_found).
	nix shell nixpkgs#f2fs-tools -c fsck.f2fs --dry-run -t "$T/vendor.img" > "$T/tree.txt" 2>&1 || true
	for f in td4375_a23xq_boe.bin td4375_a23xq_tianma.bin apbtfw11.tlv apnv11.bin apnv11.b71 \
		 crbtfw21.tlv crnv21.bin crnv21.b71 sns_reg_config a619_gmu.bin; do
		ino=$(grep -m1 -- "-- $f <ino" "$T/tree.txt" | sed 's/.*<ino = \(0x[0-9a-f]*\)>.*/\1/')
		[ -n "$ino" ] || { echo "  WARN: $f not in vendor"; continue; }
		(cd "$T" && echo y | nix shell nixpkgs#f2fs-tools -c dump.f2fs -i $ino vendor.img >/dev/null 2>&1)
		cp "$T/lost_found/$f" $S/vendor/
	done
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
squash modem; squash adsp; squash cdsp; squash a615_zap; squash ipa_fws
for f in wlanmdsp.mbn modemr.jsn adspr.jsn adsps.jsn adspua.jsn cdspr.jsn; do
	p=$(findf $f); [ -n "$p" ] && cp "$p" $D/ && echo "  $f"
done
mp=$(find $S -type d -name modem_pr | head -n1); [ -n "$mp" ] && cp -r "$mp" $D/ && echo "  modem_pr/"
# GPU GMU firmware for A619 (not in linux-firmware): from vendor/firmware, or the early firmware backup
p=$(findf a619_gmu.bin); [ -n "$p" ] || p=backup/firmware/a619_gmu.bin
[ -e "$p" ] || { echo "a619_gmu.bin not found (vendor/firmware)"; exit 1; }
mkdir -p $F/qcom && cp "$p" $F/qcom/ && echo "  qcom/a619_gmu.bin"
# GPU microcode (also in linux-firmware)
p=$(findf a630_sqe.fw); [ -n "$p" ] && mkdir -p $F/qcom && cp "$p" $F/qcom/ && echo "  a630_sqe.fw"
# Bluetooth NVM + rampatch (WCN3988)
for f in apnv11.bin apnv11.b71 apbtfw11.tlv; do p=$(findf $f); [ -n "$p" ] && cp "$p" $F/qca/samsung/a23xq/ && echo "  qca/samsung/a23xq/$f"; done
# Touch firmware (flashless TD4375: downloaded at every power-on)
for f in td4375_a23xq_tianma.bin; do p=$(findf $f); [ -n "$p" ] && cp "$p" $F/; done
p=$(findf td4375_a23xq_boe.bin); [ -n "$p" ] && cp "$p" $F/ && echo "  td4375_a23xq_boe.bin"
# WiFi board files: all candidates; the right one is picked after ath10k reports its board id
mkdir -p out/firmware/bdwlan && find $S -type f -name 'bdwlan*' -exec cp {} out/firmware/bdwlan/ \;
echo "  bdwlan candidates: $(ls out/firmware/bdwlan | wc -l)"
du -sh out/firmware

# Sensor core (SSC) files served to the ADSP by hexagonrpcd, installed to /usr/share/qcom.
# No sensors/config JSON on purpose: with configs the DSP rebuilds the registry and
# crashes when the (read-only) write fails. The registry from persist is complete.
# The DSP picks configs by hw_platform and the Samsung board revision, which mainline
# doesn't expose, so they are provided as plain files (REV = androidboot.revision).
echo "== building out/hexagonfs"
H=out/hexagonfs/usr/share/qcom/sm6375/Samsung/a23xq
rm -rf out/hexagonfs && mkdir -p $H/dsp $H/sensors $H/socinfo $H/ssc_core
cp -r $S/dsp/adsp $H/dsp/
cp -r $S/persist/sensors/registry/registry $H/sensors/registry
cp $S/persist/sensors/registry/sns_reg_version $H/sensors/
cp $S/vendor/sns_reg_config $H/sensors/sns_reg.conf
printf '%s\n' Snapdragon > $H/socinfo/family; printf '%s\n' SM6375 > $H/socinfo/machine
printf '%s\n' 1.0 > $H/socinfo/revision; printf '%s\n' 507 > $H/socinfo/soc_id
printf '%s\n' MTP > $H/socinfo/hw_platform; printf '%s\n' Unknown > $H/socinfo/platform_subtype
printf '%s\n' 0 > $H/socinfo/platform_subtype_id; printf '%s\n' 65536 > $H/socinfo/platform_version
printf '%s\n' "${REV:-11}" > $H/ssc_core/ssc_hw_rev
chmod -R a+rX out/hexagonfs
echo "  registry: $(ls $H/sensors/registry | wc -l) entries"
