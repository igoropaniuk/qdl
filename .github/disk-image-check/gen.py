#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Create deterministic stand-ins for the files rawprogram0.xml flashes."""
import hashlib
import os
import sys
import xml.etree.ElementTree as ET

workdir, rootfs_bytes = sys.argv[1], int(sys.argv[2])
MIB = 1024 * 1024

names = {"prog_firehose_ddr.elf"}
for program in ET.parse(os.path.join(workdir, "rawprogram0.xml")).getroot().iter("program"):
    if program.get("filename"):
        names.add(program.get("filename"))

for name in sorted(names):
    path = os.path.join(workdir, name)
    if os.path.exists(path):
        continue
    with open(path, "wb") as out:
        if name == "rootfs.img":
            # Every MiB carries its own index, so misplaced data is visible.
            for block in range(rootfs_bytes // MIB):
                out.write(block.to_bytes(8, "little") * (MIB // 8))
        else:
            data = b""
            counter = 0
            while len(data) < 70000:
                data += hashlib.sha256(("%s:%d" % (name, counter)).encode()).digest()
                counter += 1
            out.write(data[:70000])
    print("created %s (%d bytes)" % (name, os.path.getsize(path)))
