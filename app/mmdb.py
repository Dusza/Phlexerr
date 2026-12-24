"""A small, read-only reader for .mmdb files (the common IP-database file format).
Used for the free DB-IP Lite databases. It memory-maps the file, so a lookup reads only a few KB."""
import ipaddress
import mmap
import struct

MARKER = b"\xab\xcd\xefMaxMind.com"


class MmdbError(Exception):
    pass


class Reader:
    def __init__(self, path):
        self._f = open(path, "rb")
        try:
            self.buf = mmap.mmap(self._f.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError) as e:
            self._f.close()
            raise MmdbError(f"cannot read {path}: {e}")
        pos = self.buf.rfind(MARKER)
        if pos < 0:
            self.close()
            raise MmdbError("not an mmdb file")
        self.meta = self._decode(pos + len(MARKER), pos + len(MARKER))[0]
        try:
            self.nodes = int(self.meta["node_count"])
            self.rec = int(self.meta["record_size"])
            self.ipv = int(self.meta["ip_version"])
        except (KeyError, TypeError, ValueError):
            self.close()
            raise MmdbError("bad mmdb metadata")
        if self.rec not in (24, 28, 32):
            self.close()
            raise MmdbError("unsupported record size")
        self.node_bytes = self.rec // 4
        self.tree = self.node_bytes * self.nodes
        self.data0 = self.tree + 16
        self._v4_start = None

    def close(self):
        try:
            self.buf.close()
        except Exception:
            pass
        self._f.close()

    def _read(self, node, bit):
        o, b = node * self.node_bytes, self.buf
        if self.rec == 24:
            return int.from_bytes(b[o + 3 * bit:o + 3 * bit + 3], "big")
        if self.rec == 28:
            if bit == 0:
                return ((b[o + 3] & 0xF0) << 20) | int.from_bytes(b[o:o + 3], "big")
            return ((b[o + 3] & 0x0F) << 24) | int.from_bytes(b[o + 4:o + 7], "big")
        return int.from_bytes(b[o + 4 * bit:o + 4 * bit + 4], "big")

    def get(self, ip):
        """The record for an address (a dict), or None."""
        a = ipaddress.ip_address(str(ip))
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        if a.version == 6 and self.ipv == 4:
            return None
        bits, node, start = a.max_prefixlen, 0, 0
        if a.version == 4 and self.ipv == 6:
            if self._v4_start is None:                   # IPv4 lives under ::/96
                n = 0
                for _ in range(96):
                    if n >= self.nodes:
                        break
                    n = self._read(n, 0)
                self._v4_start = n
            node = self._v4_start
        n = int(a)
        for i in range(start, bits):
            if node >= self.nodes:
                break
            node = self._read(node, (n >> (bits - 1 - i)) & 1)
        if node == self.nodes:
            return None
        if node < self.nodes:
            raise MmdbError("corrupt search tree")
        return self._decode(self.tree + node - self.nodes, self.data0)[0]

    def _decode(self, off, base):
        buf = self.buf
        ctrl = buf[off]
        off += 1
        t = ctrl >> 5
        if t == 1:                                        # pointer
            sz = (ctrl >> 3) & 3
            v = ctrl & 7
            if sz == 0:
                p, off = (v << 8) | buf[off], off + 1
            elif sz == 1:
                p, off = ((v << 16) | int.from_bytes(buf[off:off + 2], "big")) + 2048, off + 2
            elif sz == 2:
                p, off = ((v << 24) | int.from_bytes(buf[off:off + 3], "big")) + 526336, off + 3
            else:
                p, off = int.from_bytes(buf[off:off + 4], "big"), off + 4
            return self._decode(base + p, base)[0], off
        if t == 0:
            t, off = 7 + buf[off], off + 1
        size = ctrl & 0x1F
        if size == 29:
            size, off = 29 + buf[off], off + 1
        elif size == 30:
            size, off = 285 + int.from_bytes(buf[off:off + 2], "big"), off + 2
        elif size == 31:
            size, off = 65821 + int.from_bytes(buf[off:off + 3], "big"), off + 3
        if t == 7:                                        # map
            out = {}
            for _ in range(size):
                k, off = self._decode(off, base)
                out[k], off = self._decode(off, base)
            return out, off
        if t == 11:                                       # array
            out = []
            for _ in range(size):
                v, off = self._decode(off, base)
                out.append(v)
            return out, off
        if t == 14:                                       # boolean: the value is in the size
            return bool(size), off
        raw = bytes(buf[off:off + size])
        off += size
        if t == 2:
            return raw.decode("utf-8", "replace"), off
        if t == 3:
            return struct.unpack(">d", raw)[0], off
        if t == 15:
            return struct.unpack(">f", raw)[0], off
        if t in (5, 6, 9, 10):
            return int.from_bytes(raw, "big"), off
        if t == 8:
            return int.from_bytes(raw, "big", signed=True) if raw else 0, off
        if t == 4:
            return raw, off
        raise MmdbError(f"unknown data type {t}")
