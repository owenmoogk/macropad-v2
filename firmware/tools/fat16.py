"""Minimal FAT16 image builder (with long file names) for the CIRCUITPY drive.

Builds a FAT16 volume laid out the way CircuitPython's own formatter does on
this board (512-byte sectors, 2 KiB clusters, 1 FAT, volume label CIRCUITPY),
pre-filled with a directory tree. Files are stored in contiguous clusters
starting at cluster 2, so everything after `used_bytes` is free space and does
not need to be written to flash.
"""

import struct
import zlib

SECTOR = 512
SECTORS_PER_CLUSTER = 4          # 2 KiB clusters, same as CircuitPython's mkfs
CLUSTER = SECTOR * SECTORS_PER_CLUSTER
RESERVED_SECTORS = 1
NUM_FATS = 1
ROOT_ENTRIES = 512
DIR_ENTRY = 32

ATTR_DIR = 0x10
ATTR_ARCHIVE = 0x20
ATTR_VOLUME = 0x08
ATTR_LFN = 0x0F

# Fixed timestamp so identical inputs give byte-identical images.
DOS_DATE = ((2026 - 1980) << 9) | (1 << 5) | 1   # 2026-01-01
DOS_TIME = 0

_SHORT_OK = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'()-@^_`{}~")


class Dir:
    def __init__(self):
        self.children = {}   # name -> Dir | bytes

    def add_file(self, path, data):
        parts = path.split("/")
        d = self
        for p in parts[:-1]:
            d = d.children.setdefault(p, Dir())
            if not isinstance(d, Dir):
                raise ValueError("%s: parent is a file" % path)
        d.children[parts[-1]] = data


def _clean(s):
    return "".join(c if c in _SHORT_OK else "_" for c in s.upper().replace(" ", ""))


def _short_name(name, taken):
    """Return (11-byte 8.3 name, needs_lfn)."""
    if name.startswith(".") or name.count(".") > 1:
        base, ext = name.lstrip("."), ""
        if "." in base:
            base, ext = base.rsplit(".", 1)
    elif "." in name:
        base, ext = name.rsplit(".", 1)
    else:
        base, ext = name, ""
    b, e = _clean(base), _clean(ext)[:3]
    exact = (len(base) <= 8 and len(ext) <= 3 and base == b and ext == e
             and name == name.upper() and b)
    if exact:
        short = b.ljust(8) + e.ljust(3)
        if short not in taken:
            return short.encode("ascii"), False
    for n in range(1, 100000):
        tail = "~%d" % n
        short = (b[:8 - len(tail)] + tail).ljust(8) + e.ljust(3)
        if short not in taken:
            return short.encode("ascii"), True
    raise ValueError("too many similar names: " + name)


def _lfn_checksum(short):
    s = 0
    for c in short:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


def _lfn_entries(name, short):
    chars = [ord(c) for c in name]
    if any(c > 0xFFFF for c in chars):
        raise ValueError("unsupported character in " + name)
    n = (len(chars) + 12) // 13
    chars += [0x0000] + [0xFFFF] * (n * 13 - len(chars) - 1) if len(chars) % 13 else []
    chk = _lfn_checksum(short)
    out = []
    for i in range(n, 0, -1):          # stored last-part first
        seg = chars[(i - 1) * 13:i * 13]
        seq = i | (0x40 if i == n else 0)
        out.append(struct.pack("<B5HBBB6HH2H", seq, *seg[0:5], ATTR_LFN, 0, chk,
                               *seg[5:11], 0, *seg[11:13]))
    return out


def _entry(short, attr, cluster, size):
    return struct.pack("<11sBBBHHHHHHHI", short, attr, 0, 0, DOS_TIME, DOS_DATE,
                       DOS_DATE, 0, DOS_TIME, DOS_DATE, cluster, size)


def build_image(root, total_bytes, label="CIRCUITPY"):
    """Return (image_bytes, used_bytes). image is the full volume."""
    total_sectors = total_bytes // SECTOR
    root_dir_sectors = ROOT_ENTRIES * DIR_ENTRY // SECTOR
    fat_sectors = 1
    while True:   # find FAT size that covers all clusters
        data_sectors = total_sectors - RESERVED_SECTORS - NUM_FATS * fat_sectors - root_dir_sectors
        clusters = data_sectors // SECTORS_PER_CLUSTER
        need = ((clusters + 2) * 2 + SECTOR - 1) // SECTOR
        if need <= fat_sectors:
            break
        fat_sectors = need
    if not 4085 <= clusters < 65525:
        raise ValueError("volume size gives %d clusters; not FAT16" % clusters)

    fat_start = RESERVED_SECTORS * SECTOR
    root_start = fat_start + NUM_FATS * fat_sectors * SECTOR
    data_start = root_start + root_dir_sectors * SECTOR

    fat = [0] * (clusters + 2)
    fat[0], fat[1] = 0xFFF8, 0xFFFF
    next_cluster = [2]
    blobs = {}   # cluster -> bytes

    def alloc(data):
        if not data:
            return 0
        n = (len(data) + CLUSTER - 1) // CLUSTER
        first = next_cluster[0]
        if first + n > clusters + 2:
            raise ValueError("filesystem full")
        for i in range(n):
            fat[first + i] = first + i + 1 if i < n - 1 else 0xFFFF
        next_cluster[0] += n
        blobs[first] = data
        return first

    def dir_entries(d):
        """Yield (name, short, lfn_entries, child) with unique short names."""
        taken, items = set(), []
        for name in sorted(d.children, key=str.lower):
            short, needs_lfn = _short_name(name, taken)
            taken.add(short.decode("ascii"))
            items.append((name, short, _lfn_entries(name, short) if needs_lfn else [],
                          d.children[name]))
        return items

    def emit_dir(d, is_root, parent_cluster=0):
        items = dir_entries(d)
        entries = []
        my_cluster = 0
        if not is_root:
            n_entries = 2 + sum(1 + len(l) for _, _, l, _ in items) + 1
            size = ((n_entries * DIR_ENTRY + CLUSTER - 1) // CLUSTER) * CLUSTER
            my_cluster = alloc(b"\0" * size)   # reserve now, fill below
            entries.append(_entry(b".          ", ATTR_DIR, my_cluster, 0))
            entries.append(_entry(b"..         ", ATTR_DIR, parent_cluster, 0))
        else:
            vol = label.upper()[:11].ljust(11).encode("ascii")
            entries.append(_entry(vol, ATTR_VOLUME, 0, 0))
        for name, short, lfn, child in items:
            entries.extend(lfn)
            if isinstance(child, Dir):
                c = emit_dir(child, False, my_cluster)
                entries.append(_entry(short, ATTR_DIR, c, 0))
            else:
                c = alloc(child)
                entries.append(_entry(short, ATTR_ARCHIVE, c, len(child)))
        raw = b"".join(entries)
        if is_root:
            if len(raw) > ROOT_ENTRIES * DIR_ENTRY:
                raise ValueError("too many entries in root directory")
            return raw
        blob = blobs[my_cluster]
        if len(raw) > len(blob):
            raise AssertionError("directory overflow")
        blobs[my_cluster] = raw + b"\0" * (len(blob) - len(raw))
        return my_cluster

    root_raw = emit_dir(root, True)

    vol_id = zlib.crc32(root_raw) & 0xFFFFFFFF
    boot = bytearray(SECTOR)
    boot[0:3] = b"\xEB\x3C\x90"
    boot[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", boot, 11,
                     SECTOR, SECTORS_PER_CLUSTER, RESERVED_SECTORS, NUM_FATS,
                     ROOT_ENTRIES, total_sectors if total_sectors < 0x10000 else 0,
                     0xF8, fat_sectors, 63, 255, 0,
                     total_sectors if total_sectors >= 0x10000 else 0)
    struct.pack_into("<BBBI11s8s", boot, 36, 0x80, 0, 0x29, vol_id,
                     label.upper()[:11].ljust(11).encode("ascii"), b"FAT16   ")
    boot[510:512] = b"\x55\xAA"

    used_bytes = data_start + (next_cluster[0] - 2) * CLUSTER
    img = bytearray(used_bytes)
    img[0:SECTOR] = boot
    fat_raw = struct.pack("<%dH" % len(fat), *fat)
    for i in range(NUM_FATS):
        off = fat_start + i * fat_sectors * SECTOR
        img[off:off + len(fat_raw)] = fat_raw
    img[root_start:root_start + len(root_raw)] = root_raw
    for cl, data in blobs.items():
        off = data_start + (cl - 2) * CLUSTER
        img[off:off + len(data)] = data
    return bytes(img), used_bytes, {
        "total_sectors": total_sectors, "clusters": clusters,
        "fat_sectors": fat_sectors, "used_clusters": next_cluster[0] - 2,
    }
