"""Builds tiny .mmdb files for the tests (a few IPv4 ranges inside an IPv6 tree, like the real DB-IP files)."""
import gzip
import ipaddress
import struct
import time


def _hdr(t, size):
    """Control bytes for a data item of type t (1-14) and payload size."""
    ext = t > 7
    first = (0 if ext else t) << 5
    if size < 29:
        b = bytes([first | size])
    elif size < 285:
        b = bytes([first | 29, size - 29])
    else:
        b = bytes([first | 30]) + (size - 285).to_bytes(2, "big")
    return b + (bytes([t - 7]) if ext else b"")


def enc(v):
    if isinstance(v, bool):
        return _hdr(14, int(v))
    if isinstance(v, str):
        d = v.encode()
        return _hdr(2, len(d)) + d
    if isinstance(v, float):
        return _hdr(3, 8) + struct.pack(">d", v)
    if isinstance(v, int):
        raw = v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big") if v else b""
        return _hdr(9 if v > 0xFFFFFFFF else 6, len(raw)) + raw
    if isinstance(v, dict):
        return _hdr(7, len(v)) + b"".join(enc(k) + enc(x) for k, x in v.items())
    if isinstance(v, list):
        return _hdr(11, len(v)) + b"".join(enc(x) for x in v)
    raise TypeError(type(v))


def build(ranges, db_type, built=None):
    """ranges: {"8.8.8.0/24": {record}}. Returns the bytes of an .mmdb file (record size 24, IPv6 tree)."""
    data, offsets, trie = b"", {}, {}
    for cidr, rec in ranges.items():
        net = ipaddress.ip_network(cidr)
        key = repr(rec)
        if key not in offsets:
            offsets[key] = len(data)
            data += enc(rec)
        bits = f"{0:096b}" + f"{int(net.network_address):032b}"[:net.prefixlen]      # IPv4 sits under ::/96
        node = trie
        for b in bits[:-1]:
            node = node.setdefault(b, {})
        node[bits[-1]] = ("data", offsets[key])
    order, queue = [], [trie]
    while queue:
        n = queue.pop(0)
        order.append(n)
        queue += [c for c in (n.get("0"), n.get("1")) if isinstance(c, dict)]
    ids = {id(n): i for i, n in enumerate(order)}
    count = len(order)

    def rec_val(c):
        if c is None:
            return count
        if isinstance(c, dict):
            return ids[id(c)]
        return count + 16 + c[1]
    tree = b"".join(rec_val(n.get("0")).to_bytes(3, "big") + rec_val(n.get("1")).to_bytes(3, "big") for n in order)
    meta = {"node_count": count, "record_size": 24, "ip_version": 6, "database_type": db_type, "binary_format_major_version": 2,
            "binary_format_minor_version": 0, "build_epoch": int(built or time.time()), "languages": ["en"], "description": {"en": "test"}}
    return tree + b"\0" * 16 + data + b"\xab\xcd\xefMaxMind.com" + enc(meta)


def city_gz():
    place = lambda city, lat, lon, cc, country: {"city": {"names": {"en": city}}, "country": {"iso_code": cc, "names": {"en": country}},
                                                  "location": {"latitude": lat, "longitude": lon}, "subdivisions": [{"names": {"en": "Test Region"}}]}
    home, far = place("Testville", 12.5, -45.25, "TL", "Testland"), place("Farville", 51.5, -0.12, "FL", "Farland")
    ranges = {f"{p}.0/24": home for p in ("8.8.8", "8.8.4", "4.4.4", "5.5.5", "6.6.6", "7.7.7")}
    ranges["1.1.1.0/24"] = far
    return gzip.compress(build(ranges, "DBIP-City-Lite"))


def asn_gz():
    ranges = {f"{p}.0/24": {"autonomous_system_number": 64500, "autonomous_system_organization": "Example ISP"} for p in ("8.8.8", "8.8.4", "4.4.4", "5.5.5", "6.6.6", "7.7.7")}
    ranges["1.1.1.0/24"] = {"autonomous_system_number": 64501, "autonomous_system_organization": "Example Hosting LLC"}
    return gzip.compress(build(ranges, "DBIP-ASN-Lite"))
