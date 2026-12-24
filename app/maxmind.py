"""MaxMind GeoIP web service as an IP lookup source (paid, or the free GeoLite version).
Each lookup uses one credit, so every answer is kept in the local store (ipstore.py) and a monthly limit stops spending.
Only the address that is looked up is sent to MaxMind, with your Account ID and license key. The key is never logged or shown."""
import time

import requests

from . import ipstore

SOURCE = "maxmind"
EDITIONS = {"city": ("GeoIP City Plus", "geoip.maxmind.com", "city"),
            "insights": ("GeoIP Insights", "geoip.maxmind.com", "insights"),
            "geolite": ("GeoLite City (free)", "geolite.info", "city")}
DEFAULTS = {"mm_account": "", "mm_edition": "city", "mm_refresh_days": "90", "mm_cap": "1000"}
_state = {"no_funds": False, "bad_login": False}


def _int(raw, key, lo, hi):
    try:
        return max(lo, min(hi, int(str((raw or {}).get(key, DEFAULTS[key])).strip())))
    except ValueError:
        return int(DEFAULTS[key])


def edition(raw):
    e = str((raw or {}).get("mm_edition", DEFAULTS["mm_edition"])).strip()
    return e if e in EDITIONS else DEFAULTS["mm_edition"]


def refresh_days(raw):
    return _int(raw, "mm_refresh_days", 1, 3650)


def cap(raw):
    return _int(raw, "mm_cap", 0, 10_000_000)            # 0 = no limit


def configured(cfg):
    return bool(str(cfg.ipinfo_raw.get("mm_account", "")).strip() and cfg.mm_key)


def validate(values):
    for k, v in values.items():
        if k == "mm_account" and v.strip() and not (v.strip().isdigit() and len(v.strip()) <= 12):
            return "The MaxMind Account ID is a number (for example 1234567)"
        if k == "mm_edition" and v.strip() not in EDITIONS:
            return "unknown MaxMind service"
        if k == "mm_refresh_days" and not (v.strip().isdigit() and 1 <= int(v.strip()) <= 3650):
            return "Refresh age must be a whole number of days between 1 and 3650"
        if k == "mm_cap" and not (v.strip().isdigit() and 0 <= int(v.strip()) <= 10_000_000):
            return "The monthly limit must be a whole number (0 means no limit)"
    return None


def _url(cfg, ip):
    _, host, path = EDITIONS[edition(cfg.ipinfo_raw)]
    base = cfg.mm_api or f"https://{host}"
    return f"{base}/geoip/v2.1/{path}/{ip}"


def _name(o):
    return ((o or {}).get("names") or {}).get("en") or ""


def parse(ip, j):
    """MaxMind JSON -> the same dict the other sources give."""
    loc, tr = j.get("location") or {}, j.get("traits") or {}
    an = j.get("anonymous") or {}
    subs = j.get("subdivisions") or [{}]
    country = j.get("country") or j.get("registered_country") or {}
    asn = tr.get("autonomous_system_number")
    ut = str(tr.get("user_type") or "")
    proxy = bool(an.get("is_anonymous_vpn") or an.get("is_public_proxy") or an.get("is_tor_exit_node") or an.get("is_residential_proxy") or tr.get("is_residential_proxy"))
    return {"ip": ip, "city": _name(j.get("city")), "region": _name(subs[0]), "country": _name(country), "country_code": country.get("iso_code") or "",
            "zip": (j.get("postal") or {}).get("code") or "", "lat": loc.get("latitude"), "lon": loc.get("longitude"), "timezone": loc.get("time_zone") or "",
            "isp": tr.get("isp") or tr.get("autonomous_system_organization") or "", "org": tr.get("organization") or "",
            "asn": (f"AS{asn} {tr.get('autonomous_system_organization') or ''}".strip() if asn else ""), "host": "",
            "mobile": ut == "cellular", "proxy": proxy, "hosting": bool(an.get("is_hosting_provider") or ut in ("hosting", "content_delivery_network", "search_engine_spider")),
            "accuracy_km": loc.get("accuracy_radius")}


def status(cfg):
    raw = cfg.ipinfo_raw
    return {"configured": configured(cfg), "edition": edition(raw), "edition_name": EDITIONS[edition(raw)][0], "used": ipstore.used(cfg, SOURCE), "cap": cap(raw),
            "stored": ipstore.count(cfg, SOURCE), "month": ipstore.month_key(), "remaining": ipstore.meta_get(cfg, "mm_remaining", ""),
            "no_funds": _state["no_funds"], "bad_login": _state["bad_login"]}


def lookup(cfg, ip, count_use=True):
    """Ask MaxMind for one public address (the caller has already checked the store). Returns a dict for the UI."""
    if not configured(cfg):
        return {"error": "MaxMind is not set up. Open Settings and enter your Account ID and license key.", "stop": True}
    if _state["no_funds"]:
        return {"error": "Your MaxMind account has no credit left, so the limit was reached. Add credit, then press Test connection in Settings.", "stop": True}
    c = cap(cfg.ipinfo_raw)
    if c and ipstore.used(cfg, SOURCE) >= c:
        return {"error": f"Your monthly MaxMind limit ({c:,} lookups) is reached. Raise it in Settings to look up more.", "capped": True, "stop": True}
    try:
        r = requests.get(_url(cfg, ip), auth=(str(cfg.ipinfo_raw["mm_account"]).strip(), cfg.mm_key), headers={"Accept": "application/json"}, timeout=10)
    except requests.RequestException:
        return {"error": "Couldn't reach MaxMind. Try again in a moment.", "stop": True}
    try:
        j = r.json()
    except ValueError:
        j = {}
    code = str(j.get("code") or "") if isinstance(j, dict) else ""
    if r.status_code == 403:                              # the login is fine, but this account may not use this service
        name = EDITIONS[edition(cfg.ipinfo_raw)][0]
        return {"error": f"Your MaxMind account is not allowed to use {name} ({code or 'HTTP 403'}). It needs a GeoIP trial or service credit for that service. If you only have a free GeoLite account, choose \"GeoLite City (free)\" as the MaxMind service.", "stop": True}
    if r.status_code == 401:
        _state["bad_login"] = True
        return {"error": f"MaxMind did not accept the Account ID or license key ({code or 'HTTP 401'}). Use the Account ID number and a license key from your MaxMind account portal, not the Account ID twice. A key that you replaced or deleted no longer works.", "stop": True}
    _state["bad_login"] = False
    if r.status_code == 402:
        _state["no_funds"] = True
        return {"error": "Your MaxMind account has no credit left, so the limit was reached. Add credit, then press Test connection in Settings.", "stop": True}
    if r.status_code == 429:
        return {"error": "MaxMind's rate limit was reached. Try again in a minute.", "stop": True}
    if r.status_code == 404:
        ipstore.put(cfg, ip, SOURCE, {"ip": ip, "none": True})        # MaxMind has nothing for it: do not ask again
        return {"error": "MaxMind has no data for this address."}
    if r.status_code != 200:
        return {"error": f"MaxMind couldn't look that up ({j.get('error') or 'HTTP ' + str(r.status_code)})."}
    _state["no_funds"] = False
    if count_use:
        ipstore.add_use(cfg, SOURCE)
    left = (j.get("maxmind") or {}).get("queries_remaining")
    if left is not None:
        ipstore.meta_set(cfg, "mm_remaining", left)
    d = parse(ip, j)
    ipstore.put(cfg, ip, SOURCE, d)
    return d


def stored(cfg, ip, max_age_days):
    """The stored answer if it is not older than max_age_days, else None."""
    hit = ipstore.get(cfg, ip, SOURCE)
    if hit and time.time() - hit[1] < max_age_days * 86400:
        return hit[0]
    return None


def test(cfg):
    """One real lookup (it uses one credit) to check the Account ID and license key. Returns (ok, message)."""
    _state["no_funds"] = False
    d = lookup(cfg, "8.8.8.8")
    if d.get("error"):
        return False, d["error"]
    left = ipstore.meta_get(cfg, "mm_remaining", "")
    where = ", ".join(x for x in (d.get("city"), d.get("region"), d.get("country")) if x)
    return True, f"It works. MaxMind placed 8.8.8.8 in {where or 'an unknown place'}." + (f" Lookups left on your account: {int(left):,}." if str(left).isdigit() else "")
