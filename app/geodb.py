"""The free DB-IP Lite databases (city + network) kept in the data folder, for IP lookups that never leave your server.
Data by DB-IP.com, licensed CC BY 4.0 (a link back to https://db-ip.com is shown wherever results are used)."""
import datetime
import gzip
import os
import re
import threading
import time
import zlib

import requests

from . import mmdb, store

KINDS = {"city": "dbip-city-lite", "asn": "dbip-asn-lite"}
SUBDIR = "geodb"
MAX_BYTES = 1_200_000_000      # safety limit for one unpacked file
STALE_DAYS = 40                # the files are published monthly
RETRY_SECONDS = 86400          # after a failed automatic update, wait a day

_lock = threading.Lock()
_state = {"updating": False, "error": "", "done": 0.0}
_readers = {}


def _dir(cfg):
    return os.path.join(cfg.config_dir, SUBDIR)


def path(cfg, kind):
    return os.path.join(_dir(cfg), KINDS[kind] + ".mmdb")


def _reader(cfg, kind):
    p = path(cfg, kind)
    try:
        st = os.stat(p)
    except OSError:
        return None
    key = (p, st.st_mtime_ns, st.st_size)
    hit = _readers.get(p)
    if hit and hit[0] == key:
        return hit[1]
    try:
        r = mmdb.Reader(p)
    except (mmdb.MmdbError, OSError):
        return None
    _readers[p] = (key, r)
    return r


def status(cfg):
    out = {"updating": _state["updating"], "error": _state["error"]}
    for kind in KINDS:
        r = _reader(cfg, kind)
        if r is None:
            out[kind] = None
            continue
        built = int(r.meta.get("build_epoch") or 0)
        out[kind] = {"built": datetime.datetime.fromtimestamp(built, datetime.timezone.utc).strftime("%Y-%m-%d") if built else "",
                     "size": os.path.getsize(path(cfg, kind)), "type": r.meta.get("database_type", "")}
    out["ready"] = out["city"] is not None
    return out


def _months():
    d = datetime.date.today().replace(day=1)
    yield d.strftime("%Y-%m")
    yield (d - datetime.timedelta(days=1)).strftime("%Y-%m")


def _download(cfg, kind):
    """Fetch this month's file (or last month's if it is not out yet), unpack it and check it before it replaces the old one."""
    os.makedirs(_dir(cfg), exist_ok=True)
    last = "no file found"
    for ym in _months():
        url = f"{cfg.dbip_url}/{KINDS[kind]}-{ym}.mmdb.gz"
        part = path(cfg, kind) + ".part"
        try:
            with requests.get(url, stream=True, timeout=(10, 60)) as r:
                if r.status_code == 404:
                    last = f"{KINDS[kind]}-{ym} is not published"
                    continue
                if r.status_code != 200:
                    last = f"HTTP {r.status_code} from the download server"
                    continue
                dec, size = zlib.decompressobj(16 + zlib.MAX_WBITS), 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        data = dec.decompress(chunk)
                        size += len(data)
                        if size > MAX_BYTES:
                            raise ValueError("the file is larger than expected")
                        f.write(data)
                    f.write(dec.flush())
            chk = mmdb.Reader(part)
            ok = "dbip" in str(chk.meta.get("database_type", "")).lower()
            chk.close()
            if not ok:
                raise ValueError("this is not a DB-IP database")
            os.replace(part, path(cfg, kind))
            _readers.pop(path(cfg, kind), None)
            return None
        except (requests.RequestException, zlib.error, OSError, ValueError, mmdb.MmdbError) as e:
            last = f"{type(e).__name__}: {e}"
            try:
                os.remove(part)
            except OSError:
                pass
            if isinstance(e, requests.RequestException):
                break                                           # no internet: do not try the older month too
    return last


def _run(cfg):
    errs = []
    for kind in KINDS:
        e = _download(cfg, kind)
        if e and kind == "city":
            errs.append(f"city database: {e}")
        elif e:
            errs.append(f"network database: {e}")              # the network (ISP) file is optional
    with _lock:
        _state.update(updating=False, error="; ".join(errs), done=time.time())
    store.write_json(cfg, "geodb_update.json", {"at": int(time.time()), "error": bool(errs)})


def start_update(cfg):
    """Start a background download. Returns False if one is already running."""
    with _lock:
        if _state["updating"]:
            return False
        _state.update(updating=True, error="")
    threading.Thread(target=_run, args=(cfg,), daemon=True).start()
    return True


def maybe_refresh(cfg):
    """Keep the files fresh: start an update when the files are old (at most one try a day)."""
    st = status(cfg)
    if not st["ready"] or _state["updating"]:
        return
    built = st["city"]["built"]
    if not built:
        return
    age = (datetime.date.today() - datetime.date.fromisoformat(built)).days
    last = store.read_json(cfg, "geodb_update.json", {}).get("at", 0)
    if age > STALE_DAYS and time.time() - last > RETRY_SECONDS:
        start_update(cfg)


HOSTING_RE = re.compile(r"hosting|data ?cent|datacent|\bcloud|\bvpn\b|server|colo(cation)?\b|amazon|\baws\b|google (llc|cloud)|microsoft|digitalocean|\bovh|hetzner|linode|akamai|vultr|choopa|leaseweb|m247|contabo|oracle|alibaba|tencent|zenlayer|quadranet|datacamp|nordvpn|mullvad|proton|expressvpn|private internet|cdn77|cloudflare", re.I)


def lookup(cfg, ip):
    """Details for one public address from the local files, in the same shape as the ip-api.com result. None if there is no city file."""
    city = _reader(cfg, "city")
    if city is None:
        return None
    try:
        rec = city.get(ip) or {}
    except (mmdb.MmdbError, ValueError, IndexError, OSError):
        rec = {}
    if not rec:
        return {"error": "The database has no location for that address."}
    asn = {}
    ar = _reader(cfg, "asn")
    if ar is not None:
        try:
            asn = ar.get(ip) or {}
        except (mmdb.MmdbError, ValueError, IndexError, OSError):
            asn = {}
    n = lambda x: ((x or {}).get("names") or {}).get("en") or ""
    loc = rec.get("location") or {}
    subs = rec.get("subdivisions") or []
    org = str(asn.get("autonomous_system_organization") or "")
    num = asn.get("autonomous_system_number")
    return {"ip": ip, "city": n(rec.get("city")), "region": n(subs[0]) if subs else "", "country": n(rec.get("country")),
            "country_code": (rec.get("country") or {}).get("iso_code") or "", "zip": (rec.get("postal") or {}).get("code") or "",
            "lat": loc.get("latitude"), "lon": loc.get("longitude"), "timezone": loc.get("time_zone") or "",
            "isp": org, "org": "", "asn": (f"AS{num} {org}".strip() if num else ""), "host": "", "mobile": False, "proxy": False,
            "hosting": bool(org and HOSTING_RE.search(org)), "source": "dbip"}
