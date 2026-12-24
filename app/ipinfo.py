"""Optional IP lookup for the Activity tab, using the free ip-api.com service (no account, no key).
Off by default: turning it on means the address you click is sent to ip-api.com. Private/LAN addresses are never sent.
Results are remembered in the data folder, so each address is looked up once."""
import ipaddress
import time

import requests

from . import geodb, ipstore, maxmind, store

FIELDS = ("ip_lookup", "ip_provider", "mm_account", "mm_edition", "mm_refresh_days", "mm_cap")
DEFAULTS = {"ip_lookup": "false", "ip_provider": "ipapi", **maxmind.DEFAULTS}
PROVIDERS = ("ipapi", "dbip", "maxmind")
CACHE_FILE = "ipinfo.json"
TTL = 30 * 86400
MAX_CACHE = 2000
API_FIELDS = "status,message,country,countryCode,regionName,city,zip,lat,lon,timezone,isp,org,as,reverse,mobile,proxy,hosting,query"


def validate(values):
    for k, v in values.items():
        if k not in FIELDS:
            return f"unknown setting: {k}"
        if k == "ip_provider":
            if not isinstance(v, str) or v.strip() not in PROVIDERS:
                return "unknown IP lookup source"
        elif k.startswith("mm_"):
            if not isinstance(v, str):
                return "invalid value"
        elif not isinstance(v, str) or v.strip() not in ("true", "false"):
            return "invalid on/off value"
    return maxmind.validate({k: v for k, v in values.items() if k.startswith("mm_")})


def enabled(raw):
    return str((raw or {}).get("ip_lookup", DEFAULTS["ip_lookup"])).strip() == "true"


def provider(raw):
    p = str((raw or {}).get("ip_provider", DEFAULTS["ip_provider"])).strip()
    return p if p in PROVIDERS else DEFAULTS["ip_provider"]


def classify(ip):
    """Return (clean ip string, None) for a public address, or (None, reason)."""
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return None, "invalid"
    if a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified or \
            (a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10")):
        return None, "private"
    return str(a), None


def _old_cache(cfg):
    """Copy the answers of the old ipinfo.json file into the store (once)."""
    old = store.read_json(cfg, CACHE_FILE, None)
    if old:
        ipstore.import_old_json(cfg, old)


def peek_many(cfg, ips):
    """{ip: remembered result} for the addresses already looked up. Never calls an online service."""
    prov = provider(cfg.ipinfo_raw)
    if prov == "dbip":                                  # local files: every address can be answered at once
        out = {}
        for ip in ips:
            d = None if classify(ip)[1] else geodb.lookup(cfg, classify(ip)[0])
            if d and not d.get("error"):
                out[ip] = d
        return out
    _old_cache(cfg)
    clean = {ip: classify(ip)[0] for ip in ips if not classify(ip)[1]}
    rows = ipstore.get_many(cfg, set(clean.values()), prov)
    out = {}
    if prov == "ipapi":
        for ip, c in clean.items():
            hit = rows.get(c)
            if hit and time.time() - hit[1] < TTL:
                out[ip] = {**hit[0], "source": "ipapi"}
        return out
    other = ipstore.get_other(cfg, {c for c in clean.values() if c not in rows}, prov)   # MaxMind: show an older answer rather than pay again
    for ip, c in clean.items():
        if c in rows:
            out[ip] = {**rows[c][0], "source": "maxmind"}   # any age: it is refreshed only when that address is opened by itself
        elif c in other:
            out[ip] = {**other[c][0], "source": other[c][2]}
    return out


def lookup(cfg, ip, force=False):
    """Return a dict for the UI: {"private": True} for LAN addresses, {"error": "..."} on failure, else the details.
    force=True skips the saved answer and asks the online service again (MaxMind: uses one credit)."""
    clean, why = classify(ip)
    if why == "invalid":
        return {"error": "That doesn't look like an IP address."}
    if why == "private":
        return {"private": True}
    prov = provider(cfg.ipinfo_raw)
    if prov == "dbip":
        geodb.maybe_refresh(cfg)
        d = geodb.lookup(cfg, clean)
        return d if d is not None else {"error": "The DB-IP database is not downloaded yet. Open Settings and press Download database."}
    _old_cache(cfg)
    if prov == "maxmind":
        return _maxmind(cfg, clean, force)
    hit = ipstore.get(cfg, clean, "ipapi")
    if hit and not force and time.time() - hit[1] < TTL:
        return {**hit[0], "cached": True, "source": "ipapi", "saved": hit[1]}
    try:
        r = requests.get(f"{cfg.ipinfo_api}/json/{clean}", params={"fields": API_FIELDS}, timeout=8)
    except requests.RequestException:
        return {"error": "Couldn't reach ip-api.com. Try again in a moment."}
    if r.status_code == 429:
        return {"error": "ip-api.com's free limit was reached (45 lookups a minute). Try again in a minute."}
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code != 200 or j.get("status") != "success":
        return {"error": f"ip-api.com couldn't look that up ({j.get('message') or 'HTTP ' + str(r.status_code)})."}
    d = {"ip": clean, "city": j.get("city") or "", "region": j.get("regionName") or "", "country": j.get("country") or "",
         "country_code": j.get("countryCode") or "", "zip": j.get("zip") or "", "lat": j.get("lat"), "lon": j.get("lon"),
         "timezone": j.get("timezone") or "", "isp": j.get("isp") or "", "org": j.get("org") or "", "asn": j.get("as") or "",
         "host": j.get("reverse") or "", "mobile": bool(j.get("mobile")), "proxy": bool(j.get("proxy")), "hosting": bool(j.get("hosting"))}
    ipstore.put(cfg, clean, "ipapi", d)
    return {**d, "source": "ipapi"}


def _maxmind(cfg, clean, force=False):
    days = maxmind.refresh_days(cfg.ipinfo_raw)
    hit = ipstore.get(cfg, clean, maxmind.SOURCE)
    if hit and not force and time.time() - hit[1] < days * 86400:
        d = hit[0]
        return {"error": "MaxMind has no data for this address."} if d.get("none") else {**d, "cached": True, "source": "maxmind", "saved": hit[1]}
    d = maxmind.lookup(cfg, clean)
    if d.get("error") and hit and not hit[0].get("none"):
        return {**hit[0], "cached": True, "stale": True, "source": "maxmind", "saved": hit[1], "stale_error": d["error"]}      # a failed refresh keeps the old answer
    if not d.get("error"):
        d["source"] = "maxmind"
    return d
