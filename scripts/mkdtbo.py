#!/usr/bin/env python3
# Pack DT overlays into an Android dtbo image (dt_table format v0, big-endian).
import struct, sys
out, dtbs = sys.argv[1], sys.argv[2:]
HDR, ENT, PAGE = 32, 32, 4096
blobs = [open(p, 'rb').read() for p in dtbs]
off = HDR + ENT * len(blobs)
entries, data = b'', b''
for b in blobs:
    entries += struct.pack('>IIIIIIII', len(b), off + len(data), 0, 0, 0, 0, 0, 0)
    data += b
total = off + len(data)
hdr = struct.pack('>IIIIIIII', 0xd7b7ab1e, total, HDR, ENT, len(blobs), HDR, PAGE, 0)
open(out, 'wb').write(hdr + entries + data)
print(out, total, 'bytes,', len(blobs), 'entries')
