#!/usr/bin/env bash
# Build a bootable image for a23xq: mainline kernel + mainline dtb behind the
# dtb-swap shim, packaged the way Samsung's ABL accepts it.
#
# Why: ABL hangs unless it gets the stock dtb (docs/SURVEY.md "Boot tests").
# So ABL gets: header v2 boot, gzip "kernel" with the stock dtb appended, stock
# dtb in the header too. The "kernel" is shim + mainline dtb + mainline Image;
# the shim boots Image with the mainline dtb. The initramfs is built into the
# kernel and the command line lives in the dts, because ABL patches only the
# stock dtb.
#
# Steps: initramfs -> kernel (Image + dtb) -> shim payload -> boot image.
# Output: out/boot-mainline.img (BOOT partition only).
set -eu
cd "$(dirname "$0")/.."
PROJ=$PWD
SRC=${SRC:-$HOME/Development/linux-mainline}
BUILD=${BUILD:-$HOME/Development/build-a23xq}
BB=${BB:-$(nix build --no-link --print-out-paths nixpkgs#pkgsCross.aarch64-multiplatform.pkgsStatic.busybox)}
STOCK_DTB=backup/a23xq-stock.dtb
OUT=out
mkdir -p "$OUT"

NIXPKGS=(nixpkgs#llvmPackages.clang-unwrapped nixpkgs#llvmPackages.bintools-unwrapped nixpkgs#lld
	nixpkgs#flex nixpkgs#bison nixpkgs#bc nixpkgs#gnumake nixpkgs#perl nixpkgs#python3
	nixpkgs#gcc nixpkgs#binutils nixpkgs#rustc nixpkgs#rust-bindgen-unwrapped)
# Rust (for the Rust binder used by Android app runners) needs the std source
export RUST_LIB_SRC=${RUST_LIB_SRC:-$(nix build --no-link --print-out-paths nixpkgs#rustPlatform.rustLibSrc)}
# bindgen must use the same libclang as the kernel's clang (the wrapped
# bindgen brings a newer clang that rejects the kernel's flags)
export LIBCLANG_PATH=${LIBCLANG_PATH:-$(nix build --no-link --print-out-paths nixpkgs#llvmPackages.libclang.lib)/lib}

echo "== initramfs"
R=$(mktemp -d)
trap 'rm -rf "$R"' EXIT
mkdir -p "$R"/{bin,sbin,proc,sys,dev,tmp,etc}
cp "$BB/bin/busybox" "$R/bin/busybox"
ln -s busybox "$R/bin/sh"   # the rest are linked by /init (busybox --install)
install -m 755 initramfs/init "$R/init"
# Static e2fsprogs (mkfs.ext4, e2fsck, tune2fs) for the userdata rootfs
E2FS=${E2FS:-$(nix build --no-link --print-out-paths 'nixpkgs#pkgsCross.aarch64-multiplatform.pkgsStatic.e2fsprogs.bin')}
for t in mke2fs mkfs.ext4 e2fsck fsck.ext4 tune2fs dumpe2fs resize2fs; do cp "$E2FS/bin/$t" "$R/sbin/$t"; done
(cd "$R" && find . | sort | cpio -o -H newc --owner=0:0 --quiet) > "$OUT/initramfs.cpio"

echo "== kernel"
"$SRC/scripts/config" --file "$BUILD/.config" --set-str INITRAMFS_SOURCE "$PROJ/$OUT/initramfs.cpio"
nix shell "${NIXPKGS[@]}" -c bash -c "cd '$SRC' && source ../build-a23xq.env && kmake O='$BUILD' olddefconfig >/dev/null && kmake O='$BUILD' Image qcom/sm6375-samsung-a23xq.dtb 2>&1 | grep -E 'error|warning: ' || true"
IMAGE=$BUILD/arch/arm64/boot/Image
DTB=$BUILD/arch/arm64/boot/dts/qcom/sm6375-samsung-a23xq.dtb
[ "$IMAGE" -nt "$OUT/initramfs.cpio" ] || { echo "kernel build failed"; exit 1; }

# Drivers that request firmware at probe are modules: they must load after
# switch_root, when /lib/firmware exists. Install them into the rootfs (/usr/lib/modules).
MODOUT=${MODOUT:-$OUT/modules}
rm -rf "$MODOUT"
nix shell "${NIXPKGS[@]}" -c bash -c "cd '$SRC' && source ../build-a23xq.env && kmake O='$BUILD' modules 2>&1 | grep -E 'error|warning: ' ; kmake O='$BUILD' INSTALL_MOD_PATH='$PROJ/$MODOUT' INSTALL_MOD_STRIP=1 DEPMOD=true modules_install >/dev/null"
rm -f "$MODOUT"/lib/modules/*/build
echo "  modules: $(find "$MODOUT" -name '*.ko*' | wc -l) in $MODOUT"

echo "== shim payload"
nix shell nixpkgs#llvmPackages.clang-unwrapped nixpkgs#lld nixpkgs#llvmPackages.bintools-unwrapped -c bash -c "
	clang --target=aarch64-none-elf -c shim/shim.S -o '$OUT/shim.o' &&
	ld.lld --image-base=0 -Ttext=0 -e _start '$OUT/shim.o' -o '$OUT/shim.elf' &&
	llvm-objcopy -O binary '$OUT/shim.elf' '$OUT/shim.bin'"
python3 -I shim/mkpayload.py "$OUT/shim.bin" "$DTB" "$IMAGE" "$OUT/payload.bin"
gzip -9 -n -c "$OUT/payload.bin" > "$OUT/payload.bin.gz"
cat "$OUT/payload.bin.gz" "$STOCK_DTB" > "$OUT/payload.gz-stockdtb"

echo "== boot image"
# Empty ramdisk: the real initramfs is inside the kernel. Cmdline is in the dts.
(cd "$R" && echo . | cpio -o -H newc --owner=0:0 --quiet | gzip -9) > "$OUT/ramdisk-empty.cpio.gz"
mkbootimg --header_version 2 \
	--kernel "$OUT/payload.gz-stockdtb" --ramdisk "$OUT/ramdisk-empty.cpio.gz" --dtb "$STOCK_DTB" \
	--base 0x00000000 --kernel_offset 0x00008000 --ramdisk_offset 0x02000000 \
	--tags_offset 0x01e00000 --dtb_offset 0x01f00000 --pagesize 4096 \
	--os_version 14.0.0 --os_patch_level 2025-09 -o "$OUT/boot-mainline.img"

size=$(stat -c%s "$OUT/boot-mainline.img")
[ "$size" -le 100663296 ] || { echo "image too big for boot (96 MiB): $size"; exit 1; }
ls -la "$OUT/boot-mainline.img"
