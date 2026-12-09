"""Read, write and merge UF2 files (RP2040 flavour)."""

import struct

MAGIC0, MAGIC1, MAGIC_END = 0x0A324655, 0x9E5D5157, 0x0AB16F30
FLAG_FAMILY = 0x00002000
RP2040_FAMILY = 0xE48BFF56
PAYLOAD = 256


def read_blocks(path):
    """Return list of (address, payload_bytes) and the family id."""
    data = open(path, "rb").read()
    if len(data) % 512:
        raise ValueError("%s: not a UF2 file" % path)
    blocks, families = [], set()
    for i in range(0, len(data), 512):
        m0, m1, flags, addr, size, _, _, fam = struct.unpack_from("<8I", data, i)
        if m0 != MAGIC0 or m1 != MAGIC1:
            raise ValueError("%s: bad UF2 block %d" % (path, i // 512))
        blocks.append((addr, data[i + 32:i + 32 + size]))
        families.add(fam if flags & FLAG_FAMILY else None)
    return blocks, families


def blocks_from_bytes(base_addr, data):
    if base_addr % PAYLOAD:
        raise ValueError("base address must be 256-byte aligned")
    pad = (-len(data)) % PAYLOAD
    data = data + b"\0" * pad
    return [(base_addr + o, data[o:o + PAYLOAD]) for o in range(0, len(data), PAYLOAD)]


SECTOR = 4096
PAGES_PER_SECTOR = SECTOR // PAYLOAD


def _pad_to_sectors(blocks):
    """Make every touched 4 KiB sector contain exactly 16 blocks, in order.

    The RP2040 boot ROM decides when to erase by *block number*: block numbers
    16k..16k+15 share one "erased" flag, and the first of them to arrive erases
    the 4 KiB sector at its address. If a sector's blocks straddle two such
    groups, the second group's erase wipes what the first one wrote (this is
    what destroyed the filesystem boot sector when CircuitPython's 3613-block
    image was followed directly by the filesystem). Padding each sector to 16
    blocks keeps block groups and sectors aligned. Padding is 0xFF, which is
    what an erased page holds anyway.
    """
    by_addr = dict(blocks)
    if len(by_addr) != len(blocks):
        raise ValueError("duplicate UF2 block addresses")
    out = []
    for sector in sorted({a & ~(SECTOR - 1) for a in by_addr}):
        for page in range(sector, sector + SECTOR, PAYLOAD):
            out.append((page, by_addr.get(page, b"\xff" * PAYLOAD)))
    return out


def write(path, blocks, family=RP2040_FAMILY):
    for a, d in blocks:
        if a % PAYLOAD or len(d) != PAYLOAD:
            raise ValueError("UF2 blocks must be 256-byte pages (0x%08x)" % a)
    blocks = _pad_to_sectors(blocks)
    n = len(blocks)
    with open(path, "wb") as f:
        for i, (addr, payload) in enumerate(blocks):
            hdr = struct.pack("<8I", MAGIC0, MAGIC1, FLAG_FAMILY, addr, len(payload), i, n, family)
            body = payload + b"\0" * (476 - len(payload))
            f.write(hdr + body + struct.pack("<I", MAGIC_END))
