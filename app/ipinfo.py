"""Optional IP lookup for the Activity tab, using the free ip-api.com service (no account, no key).
Off by default: turning it on means the address you click is sent to ip-api.com. Private/LAN addresses are never sent.
Results are remembered in the data folder, so each address is looked up once."""
import ipaddress
import time

import requests

from . import geodb, store

FIELDS = ("ip_lookup", "ip_provider")
DEFAULTS = {"ip_lookup": "false", "ip_provider": "ipapi"}
PROVIDERS = ("ipapi", "dbip")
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
        elif not isinstance(v, str) or v.strip() not in ("true", "false"):
            return "invalid on/off value"
    return None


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


def peek_many(cfg, ips):
    """{ip: remembered result} for the addresses already looked up. Never calls ip-api.com."""
    if provider(cfg.ipinfo_raw) == "dbip":              # local files: every address can be answered at once
        out = {}
        for ip in ips:
            d = None if classify(ip)[1] else geodb.lookup(cfg, classify(ip)[0])
            if d and not d.get("error"):
                out[ip] = d
        return out
    cache, out = store.read_json(cfg, CACHE_FILE, {}), {}
    for ip in ips:
        clean, why = classify(ip)
        hit = None if why else cache.get(clean)
        if hit and time.time() - hit.get("at", 0) < TTL:
            out[ip] = hit["d"]
    return out


def lookup(cfg, ip):
    """Return a dict for the UI: {"private": True} for LAN addresses, {"error": "..."} on failure, else the details."""
    clean, why = classify(ip)
    if why == "invalid":
        return {"error": "That doesn't look like an IP address."}
    if why == "private":
        return {"private": True}
    if provider(cfg.ipinfo_raw) == "dbip":
        geodb.maybe_refresh(cfg)
        d = geodb.lookup(cfg, clean)
        return d if d is not None else {"error": "The DB-IP database is not downloaded yet. Open Settings and press Download database."}
    cache = store.read_json(cfg, CACHE_FILE, {})
    hit = cache.get(clean)
    if hit and time.time() - hit.get("at", 0) < TTL:
        return {**hit["d"], "cached": True}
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
    cache[clean] = {"at": int(time.time()), "d": d}
    if len(cache) > MAX_CACHE:
        for k in sorted(cache, key=lambda x: cache[x].get("at", 0))[:len(cache) - MAX_CACHE]:
            cache.pop(k, None)
    store.write_json(cfg, CACHE_FILE, cache, private=True)
    return d
