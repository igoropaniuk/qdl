#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Check a qdl disk image against the files and GPT it was built from."""
import hashlib
import os
import struct
import sys
import uuid
import xml.etree.ElementTree as ET
import zlib

image_path, workdir = sys.argv[1], sys.argv[2]
dump_dir = sys.argv[3] if len(sys.argv) > 3 else None
SECTOR = 512
UEFISECAPP = uuid.UUID("BE8A7E08-1B7A-4CAE-993A-D5B7FB55B3C2")
failures = []


def check(ok, text):
    print("%s %s" % ("ok  " if ok else "FAIL", text))
    if not ok:
        failures.append(text)


size = os.path.getsize(image_path)
total = size // SECTOR
print("image: %d bytes, %d sectors" % (size, total))
image = open(image_path, "rb")


def sector(expr):
    expr = expr.rstrip(".")
    if expr.startswith("NUM_DISK_SECTORS"):
        return total - int(expr[len("NUM_DISK_SECTORS-"):] or 0)
    return int(expr)


# Every flashed file must be found where its <program> puts it.
for program in ET.parse(os.path.join(workdir, "rawprogram0.xml")).getroot().iter("program"):
    name = program.get("filename")
    if not name or name.startswith("gpt_"):  # the GPT is patched afterwards
        continue
    offset = sector(program.get("start_sector")) * SECTOR
    image.seek(offset)
    same = True
    with open(os.path.join(workdir, name), "rb") as src:
        while True:
            want = src.read(1024 * 1024)
            if not want:
                break
            if image.read(len(want)) != want:
                same = False
                break
    check(same, "%s (%s) at offset %d" % (program.get("label"), name, offset))


def header(lba):
    image.seek(lba * SECTOR)
    raw = image.read(92)
    crc = struct.unpack_from("<I", raw, 16)[0]
    my, alt, first, last = struct.unpack_from("<QQQQ", raw, 24)
    entries_lba, num, entry_size, entries_crc = struct.unpack_from("<QIII", raw, 72)
    ok_crc = zlib.crc32(raw[:16] + bytes(4) + raw[20:]) == crc
    image.seek(entries_lba * SECTOR)
    entries = image.read(num * entry_size)
    return {
        "sig": raw[:8] == b"EFI PART", "crc": ok_crc, "my": my, "alt": alt,
        "first": first, "last": last, "num": num, "entry_size": entry_size,
        "entries_crc": zlib.crc32(entries) == entries_crc, "entries": entries,
    }


primary = header(1)
print("primary: my=%(my)d alt=%(alt)d first=%(first)d last=%(last)d num=%(num)d" % primary)
check(primary["sig"], "primary GPT signature")
check(primary["crc"], "primary GPT header CRC")
check(primary["entries_crc"], "primary GPT entries CRC")
check(primary["alt"] == total - 1, "backup GPT header is the last sector")
check(primary["last"] == total - 34, "last usable LBA")

backup = header(total - 1)
print("backup:  my=%(my)d alt=%(alt)d first=%(first)d last=%(last)d num=%(num)d" % backup)
check(backup["sig"], "backup GPT signature")
check(backup["crc"], "backup GPT header CRC")
check(backup["entries_crc"], "backup GPT entries CRC")
check(backup["my"] == total - 1 and backup["alt"] == 1, "backup GPT header locations")
check(backup["entries"] == primary["entries"], "backup entries match the primary ones")

found = False
table = []
for i in range(primary["num"]):
    entry = primary["entries"][i * primary["entry_size"]:][:primary["entry_size"]]
    if entry[:16] == bytes(16):
        continue
    first, last = struct.unpack_from("<QQ", entry, 32)
    label = entry[56:128].decode("utf-16-le").rstrip("\0")
    check(first <= last <= primary["last"], "partition %d '%s' %d-%d" % (i + 1, label, first, last))
    table.append((i + 1, label, first, last, entry))
    if uuid.UUID(bytes_le=entry[:16]) == UEFISECAPP:
        found = True
check(found, "a partition with the uefisecapp type GUID exists")

image.seek(0x1BE)
mbr = image.read(16)
image.seek(510)
check(mbr[4] == 0xEE and struct.unpack_from("<I", mbr, 8)[0] == 1 and image.read(2) == b"\x55\xaa",
      "protective MBR")

digest = hashlib.sha256()
image.seek(0)
for chunk in iter(lambda: image.read(8 * 1024 * 1024), b""):
    digest.update(chunk)
print("sha256: %s" % digest.hexdigest())

if dump_dir:
    # Small enough to keep as a build artifact, unlike the image itself.
    os.makedirs(dump_dir, exist_ok=True)

    def dump(name, first_sector, sectors):
        image.seek(first_sector * SECTOR)
        with open(os.path.join(dump_dir, name), "wb") as out:
            out.write(image.read(sectors * SECTOR))

    dump("gpt_primary.bin", 0, 34)
    dump("gpt_backup.bin", total - 33, 33)
    with open(os.path.join(dump_dir, "partitions.txt"), "w") as out:
        out.write("image %d bytes, sha256 %s\n" % (size, digest.hexdigest()))
        out.write("# num label first_lba last_lba type_guid unique_guid attributes sha256\n")
        for num, label, first, last, entry in table:
            part = hashlib.sha256()
            image.seek(first * SECTOR)
            left = (last - first + 1) * SECTOR
            while left:
                chunk = image.read(min(left, 8 * 1024 * 1024))
                part.update(chunk)
                left -= len(chunk)
            out.write("%d %s %d %d %s %s 0x%016x %s\n" % (
                num, label, first, last, uuid.UUID(bytes_le=entry[:16]),
                uuid.UUID(bytes_le=entry[16:32]), struct.unpack_from("<Q", entry, 48)[0],
                part.hexdigest()))
    print("dumps written to %s" % dump_dir)

if failures:
    print("%d check(s) failed" % len(failures))
    sys.exit(1)
print("all checks passed")
