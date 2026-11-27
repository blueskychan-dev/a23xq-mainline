#!/usr/bin/env python3
"""Build the dtb-swap payload: shim + mainline dtb + mainline Image.

usage: mkpayload.py shim.bin mainline.dtb Image out.bin
"""
import struct
import sys

SZ_2M = 0x200000
DTB_OFF = 0x1000
KERNEL_OFF = SZ_2M
RESERVE = 0x80000            # kernel never moves below base + 512 KiB

shim_path, dtb_path, image_path, out_path = sys.argv[1:5]
shim = bytearray(open(shim_path, 'rb').read())
dtb = open(dtb_path, 'rb').read()
image = open(image_path, 'rb').read()

assert len(shim) <= DTB_OFF, f'shim too big: {len(shim)}'
assert DTB_OFF + len(dtb) <= RESERVE, f'dtb too big: {len(dtb)}'
assert struct.unpack_from('<I', dtb, 0)[0] == 0xedfe0dd0, 'not a dtb'
assert image[0x38:0x3c] == b'ARM\x64', 'not an arm64 Image'
assert shim[0x38:0x3c] == b'ARM\x64', 'shim header missing'

# Memory the kernel needs from its load address (includes BSS)
k_image_size = struct.unpack_from('<Q', image, 0x10)[0]
k_text_offset = struct.unpack_from('<Q', image, 0x08)[0]
assert k_text_offset == 0, f'unexpected text_offset {k_text_offset:#x}'

copy_len = (len(image) + 63) & ~63
image = image + b'\0' * (copy_len - len(image))

# Patch shim header and constants
struct.pack_into('<Q', shim, 0x10, KERNEL_OFF + k_image_size)   # image_size
consts = 0x40
struct.pack_into('<QQQQ', shim, consts, DTB_OFF, KERNEL_OFF, copy_len, RESERVE)

payload = bytearray(KERNEL_OFF)
payload[0:len(shim)] = shim
payload[DTB_OFF:DTB_OFF + len(dtb)] = dtb
payload += image
open(out_path, 'wb').write(payload)
print(f'{out_path}: {len(payload)} bytes, kernel image_size {k_image_size:#x}, '
      f'payload image_size {KERNEL_OFF + k_image_size:#x}')
