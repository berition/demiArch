#!/usr/bin/env python3
"""Small FAT32 reader and writer for disk images, used by the Advanced VM harness.

It works on a FAT32 filesystem stored inside an image file, so no root access,
loop devices or mtools are needed. Only names that fit the 8.3 format are
written; long names are read but never created.

  fat32.py put   IMAGE OFFSET FILE VFAT_PATH   copy FILE into the filesystem
  fat32.py mkdir IMAGE OFFSET VFAT_PATH        create a directory (and parents)
  fat32.py list  IMAGE OFFSET                  print every file with its sha256
"""
import hashlib
import os
import struct
import sys

EOC = 0x0FFFFFFF


class Fat32:
    def __init__(self, path, offset=0):
        if any(x == "/dev" or x.startswith("/dev/")
               for x in (os.path.abspath(path), os.path.realpath(path))):
            raise ValueError(f"refusing to use {path}: only image files are allowed, never devices")
        if not os.path.isfile(path):
            raise ValueError(f"{path} is not a regular image file")
        self.f = open(path, "r+b")
        self.base = offset
        boot = self.read(0, 512)
        if boot[510:512] != b"\x55\xaa":
            raise ValueError("no FAT boot sector signature")
        self.bps, self.spc = struct.unpack_from("<HB", boot, 11)
        self.reserved, self.nfats = struct.unpack_from("<HB", boot, 14)
        self.fat_size = struct.unpack_from("<I", boot, 36)[0]
        self.root = struct.unpack_from("<I", boot, 44)[0]
        total16, = struct.unpack_from("<H", boot, 19)
        total32, = struct.unpack_from("<I", boot, 32)
        total = total16 or total32
        if self.fat_size == 0 or struct.unpack_from("<H", boot, 17)[0] != 0:
            raise ValueError("not a FAT32 filesystem")
        data_sectors = total - self.reserved - self.nfats * self.fat_size
        self.clusters = data_sectors // self.spc
        if self.clusters < 65525:
            raise ValueError("not a FAT32 filesystem (too few clusters)")
        self.csize = self.bps * self.spc
        self.fsinfo, = struct.unpack_from("<H", boot, 48)

    def read(self, off, size):
        self.f.seek(self.base + off)
        data = self.f.read(size)
        if len(data) != size:
            raise EOFError("short read in FAT image")
        return data

    def write(self, off, data):
        self.f.seek(self.base + off)
        self.f.write(data)

    def fat_offset(self, cluster):
        return self.reserved * self.bps + cluster * 4

    def fat_get(self, cluster):
        value, = struct.unpack("<I", self.read(self.fat_offset(cluster), 4))
        return value & 0x0FFFFFFF

    def fat_set(self, cluster, value):
        for n in range(self.nfats):
            off = self.fat_offset(cluster) + n * self.fat_size * self.bps
            old, = struct.unpack("<I", self.read(off, 4))
            new = (old & 0xF0000000) | (value & 0x0FFFFFFF)
            self.write(off, struct.pack("<I", new))

    def chain(self, start):
        out = []
        c = start
        while 2 <= c < EOC - 7:
            out.append(c)
            if len(out) > self.clusters + 2:
                raise ValueError("FAT chain loop")
            c = self.fat_get(c)
        return out

    def cluster_offset(self, cluster):
        sector = self.reserved + self.nfats * self.fat_size + (cluster - 2) * self.spc
        return sector * self.bps

    def read_chain(self, start):
        return b"".join(self.read(self.cluster_offset(c), self.csize) for c in self.chain(start))

    def alloc(self, count, zero=True):
        free = []
        c = 2
        while len(free) < count and c < self.clusters + 2:
            if self.fat_get(c) == 0:
                free.append(c)
            c += 1
        if len(free) < count:
            raise OSError("FAT filesystem is full")
        for i, cl in enumerate(free):
            self.fat_set(cl, free[i + 1] if i + 1 < len(free) else EOC)
            if zero:
                self.write(self.cluster_offset(cl), bytes(self.csize))
        return free

    # Directory entries -------------------------------------------------
    @staticmethod
    def short_name(name):
        if name in (".", ".."):
            return (name + " " * (11 - len(name))).encode("ascii")
        base, _, ext = name.rpartition(".")
        if not _:
            base, ext = name, ""
        if len(base) > 8 or len(ext) > 3 or not base:
            raise ValueError(f"{name!r} does not fit an 8.3 FAT name")
        text = (base + " " * (8 - len(base)) + ext + " " * (3 - len(ext))).upper()
        return text.encode("ascii")

    @staticmethod
    def lfn_part(entry):
        chars = entry[1:11] + entry[14:26] + entry[28:32]
        return chars.decode("utf-16le", "replace")

    def entries(self, dir_cluster):
        """Yield (name, attr, first_cluster, size, entry_offsets) for a directory."""
        data = self.read_chain(dir_cluster)
        chain = self.chain(dir_cluster)
        lfn = []
        for i in range(0, len(data), 32):
            e = data[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = []
                continue
            attr = e[11]
            if attr == 0x0F:
                lfn.insert(0, self.lfn_part(e))
                continue
            if attr & 0x08:
                lfn = []
                continue
            if lfn:
                name = "".join(lfn).split("\x00")[0].split("\uffff")[0]
            else:
                base = e[0:8].decode("cp437").rstrip()
                ext = e[8:11].decode("cp437").rstrip()
                if e[0] == 0x05:
                    base = "\xe5" + base[1:]
                name = base + ("." + ext if ext else "")
            lfn = []
            first = (struct.unpack_from("<H", e, 20)[0] << 16) | struct.unpack_from("<H", e, 26)[0]
            size, = struct.unpack_from("<I", e, 28)
            yield name, attr, first, size

    def find(self, dir_cluster, name):
        for entry in self.entries(dir_cluster):
            if entry[0].lower() == name.lower():
                return entry
        return None

    def entry_slot(self, dir_cluster):
        """Return the absolute offset of a free directory entry, extending the directory if needed."""
        chain = self.chain(dir_cluster)
        for c in chain:
            data = self.read(self.cluster_offset(c), self.csize)
            for i in range(0, len(data), 32):
                if data[i] in (0x00, 0xE5):
                    return self.cluster_offset(c) + i
        new = self.alloc(1)[0]
        self.fat_set(chain[-1], new)
        return self.cluster_offset(new)

    @staticmethod
    def fits_short(name):
        base, dot, ext = name.rpartition(".")
        if not dot:
            base, ext = name, ""
        ok = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&'()-@^_`{}~"
        return (0 < len(base) <= 8 and len(ext) <= 3 and name == name.upper()
                and all(c in ok for c in base + ext))

    @staticmethod
    def lfn_checksum(short):
        s = 0
        for b in short:
            s = (((s & 1) << 7) + (s >> 1) + b) & 0xFF
        return s

    def free_slots(self, dir_cluster, count):
        """Return offsets of `count` consecutive free entries, extending the directory if needed."""
        while True:
            chain = self.chain(dir_cluster)
            run = []
            for c in chain:
                data = self.read(self.cluster_offset(c), self.csize)
                for i in range(0, len(data), 32):
                    if data[i] in (0x00, 0xE5):
                        run.append(self.cluster_offset(c) + i)
                        if len(run) == count:
                            return run
                    else:
                        run = []
            new = self.alloc(1)[0]
            self.fat_set(chain[-1], new)

    def add_entry(self, dir_cluster, name, attr, first, size):
        e = bytearray(32)
        e[11] = attr
        struct.pack_into("<H", e, 20, first >> 16)
        struct.pack_into("<H", e, 26, first & 0xFFFF)
        struct.pack_into("<I", e, 28, size)
        if name in (".", "..") or self.fits_short(name):
            e[0:11] = self.short_name(name)
            self.write(self.free_slots(dir_cluster, 1)[0], bytes(e))
            return
        # Long name: generate a unique "XXXXXX~N" short alias and write the LFN entries before it.
        existing = {n.lower() for n, _, _, _ in self.entries(dir_cluster)}
        stem = "".join(c for c in name.upper() if c.isalnum())[:6] or "FILE"
        n = 1
        while True:
            alias = f"{stem}~{n}"
            base, dot, ext = name.rpartition(".")
            short_ext = "".join(c for c in ext.upper() if c.isalnum())[:3] if dot else ""
            alias_full = alias + ("." + short_ext if short_ext else "")
            if alias_full.lower() not in existing:
                break
            n += 1
        short = self.short_name(alias_full)
        e[0:11] = short
        units = name.encode("utf-16le")
        units = units + b"\x00\x00"
        while len(units) % 26:
            units += b"\xff\xff"
        chunks = [units[i:i + 26] for i in range(0, len(units), 26)]
        checksum = self.lfn_checksum(short)
        slots = self.free_slots(dir_cluster, len(chunks) + 1)
        for idx in range(len(chunks), 0, -1):
            chunk = chunks[idx - 1]
            l = bytearray(32)
            l[0] = idx | (0x40 if idx == len(chunks) else 0)
            l[1:11] = chunk[0:10]
            l[11] = 0x0F
            l[13] = checksum
            l[14:26] = chunk[10:22]
            l[28:32] = chunk[22:26]
            self.write(slots[len(chunks) - idx], bytes(l))
        self.write(slots[-1], bytes(e))

    def lookup_dir(self, path, create=False):
        cluster = self.root
        for part in [p for p in path.replace("\\", "/").split("/") if p]:
            found = self.find(cluster, part)
            if found is None:
                if not create:
                    raise FileNotFoundError(path)
                cluster = self.mkdir_in(cluster, part)
                continue
            if not found[1] & 0x10:
                raise NotADirectoryError(part)
            cluster = found[2]
        return cluster

    def mkdir_in(self, parent, name):
        new = self.alloc(1)[0]
        self.add_entry(parent, name, 0x10, new, 0)
        self.add_entry(new, ".", 0x10, new, 0)
        # ".." of a directory in the root points to cluster 0.
        dotdot = 0 if parent == self.root else parent
        off = self.entry_slot(new)
        e = bytearray(32)
        e[0:11] = b"..         "
        e[11] = 0x10
        struct.pack_into("<H", e, 20, dotdot >> 16)
        struct.pack_into("<H", e, 26, dotdot & 0xFFFF)
        self.write(off, bytes(e))
        return new

    def put(self, src, dest):
        parent, _, name = dest.replace("\\", "/").rstrip("/").rpartition("/")
        dir_cluster = self.lookup_dir(parent, create=True)
        if self.find(dir_cluster, name) is not None:
            raise FileExistsError(dest)
        with open(src, "rb") as fh:
            data = fh.read()
        count = max(1, (len(data) + self.csize - 1) // self.csize)
        chain = self.alloc(count, zero=False)
        for i, c in enumerate(chain):
            chunk = data[i * self.csize:(i + 1) * self.csize]
            self.write(self.cluster_offset(c), chunk + bytes(self.csize - len(chunk)))
        self.add_entry(dir_cluster, name, 0x20, chain[0], len(data))

    def walk(self, cluster=None, prefix=""):
        if cluster is None:
            cluster = self.root
        for name, attr, first, size in self.entries(cluster):
            if name in (".", ".."):
                continue
            path = prefix + "/" + name
            if attr & 0x10:
                yield path + "/", None
                yield from self.walk(first, path)
            else:
                data = self.read_chain(first)[:size] if size else b""
                yield path, hashlib.sha256(data).hexdigest()

    def update_fsinfo(self):
        """Refresh the free cluster count and next free cluster hint in the FSInfo sector."""
        if not 0 < self.fsinfo < self.reserved:
            return
        off = self.fsinfo * self.bps
        info = bytearray(self.read(off, 512))
        if info[0:4] != b"RRaA" or info[484:488] != b"rrAa":
            return
        free = 0
        nxt = 0xFFFFFFFF
        for c in range(2, self.clusters + 2):
            if self.fat_get(c) == 0:
                free += 1
                if nxt == 0xFFFFFFFF:
                    nxt = c
        struct.pack_into("<II", info, 488, free, nxt)
        self.write(off, bytes(info))

    def close(self):
        self.f.flush()
        os.fsync(self.f.fileno())
        self.f.close()


def main(argv):
    if len(argv) < 4:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, image, offset = argv[1], argv[2], int(argv[3], 0)
    fs = Fat32(image, offset)
    try:
        if cmd == "put" and len(argv) == 6:
            fs.put(argv[4], argv[5])
        elif cmd == "mkdir" and len(argv) == 5:
            fs.lookup_dir(argv[4], create=True)
        elif cmd == "list" and len(argv) == 4:
            for path, digest in fs.walk():
                print(f"{digest or '-'}  {path}")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    finally:
        if cmd in ("put", "mkdir"):
            fs.update_fsinfo()
        fs.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
