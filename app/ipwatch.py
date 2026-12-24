"""Spots unusual IP addresses in one user's play history: a new address, one far from home, a new country,
a VPN or hosting address, many addresses, two places at once, and travel that is too fast to be real.
Pure functions: main.py supplies the plays and the (optional) location of each address.
A warning is a hint only. IP locations are approximate."""
import math

from . import ipinfo

NEW_DAYS = 7           # an address first used within this many days is "new" (if the user has older history)
FAR_MI = 300           # miles from the user's usual place
MANY_IPS = 5           # more than this many different addresses ...
MANY_DAYS = 30         # ... within this many days
TRAVEL_MPH = 500       # faster than this between two plays is not possible travel
TRAVEL_MIN_MI = 100    # ignore short distances (location errors are common)
TRAVEL_MAX_H = 48      # only compare plays this close in time
LOOKBACK_DAYS = 90     # plays older than this are not compared for overlap/travel
DAY = 86400


def miles(a, b):
    """Great-circle distance in miles between two location dicts with lat/lon, or None."""
    try:
        la1, lo1, la2, lo2 = (math.radians(float(x)) for x in (a["lat"], a["lon"], b["lat"], b["lon"]))
    except (TypeError, ValueError, KeyError):
        return None
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _public(ip):
    return ipinfo.classify(ip)[1] is None


def _place(info):
    return ", ".join(x for x in (info.get("city"), info.get("region"), info.get("country")) if x) if info else ""


def analyze(plays, geo, now):
    """plays: [{ip, ts, stopped, wan}]; geo: {ip: location dict or None}. Returns the per-address list and the warnings."""
    groups = {}
    for p in plays:
        ip = p["ip"]
        g = groups.setdefault(ip, dict(ip=ip, plays=0, first=p["ts"], last=p["ts"], wan=False, platforms=set(), players=set()))
        g["plays"] += 1
        if p["ts"]:
            g["first"] = min(g["first"] or p["ts"], p["ts"])
            g["last"] = max(g["last"], p["ts"])
        g["wan"] = g["wan"] or bool(p.get("wan"))
        if p.get("platform"):
            g["platforms"].add(p["platform"])
        if p.get("player"):
            g["players"].add(p["player"])
    out = sorted(groups.values(), key=lambda g: g["last"], reverse=True)
    pub = [g for g in out if _public(g["ip"])]
    oldest = min((g["first"] for g in pub if g["first"]), default=0)
    has_older = bool(oldest) and oldest < now - NEW_DAYS * DAY
    home = None
    for g in sorted(pub, key=lambda g: g["plays"], reverse=True):
        if (geo.get(g["ip"]) or {}).get("lat") is not None:
            home = g
            break
    home_info = geo.get(home["ip"]) if home else None
    for g in out:
        g["flags"], g["place"], g["miles"], g["country"] = [], "", None, ""
        g["platforms"], g["players"] = sorted(g["platforms"]), sorted(g["players"])
        g["home"] = bool(home and g is home)
        if not _public(g["ip"]):
            continue
        info = geo.get(g["ip"])
        if has_older and g["first"] and g["first"] >= now - NEW_DAYS * DAY:
            g["flags"].append(dict(k="new", label="New address"))
        if info:
            g["place"], g["country"] = _place(info), info.get("country") or ""
            g["info"] = {k: info.get(k) for k in ("city", "region", "country", "zip", "lat", "lon", "timezone", "isp", "org", "asn", "host", "mobile", "proxy", "hosting")}
            if home_info and not g["home"]:
                g["miles"] = miles(home_info, info)
                if g["miles"] is not None:
                    g["miles"] = int(round(g["miles"]))
                    if g["miles"] > FAR_MI:
                        g["flags"].append(dict(k="far", label=f"{g['miles']:,} miles from usual"))
                if g["country"] and home_info.get("country") and g["country"] != home_info["country"]:
                    earlier = {(geo.get(o["ip"]) or {}).get("country") for o in pub if o is not g and o["first"] and o["first"] < g["first"]}
                    if g["country"] not in earlier:
                        g["flags"].append(dict(k="country", label=f"New country: {g['country']}"))
            if info.get("proxy") or info.get("hosting"):
                g["flags"].append(dict(k="vpn", label="VPN or hosting address"))
    # --- many addresses
    recent = [g for g in pub if g["last"] >= now - MANY_DAYS * DAY]
    many = len(recent) if len(recent) > MANY_IPS else 0
    # --- two places at once / impossible travel
    alerts, seen = [], set()
    plist = sorted((p for p in plays if p["ts"] and p["ts"] >= now - LOOKBACK_DAYS * DAY and _public(p["ip"])), key=lambda p: p["ts"])
    for i, b in enumerate(plist):
        for a in reversed(plist[max(0, i - 12):i]):
            if a["ip"] == b["ip"]:
                continue
            a_end = a.get("stopped") or now
            d = miles(geo.get(a["ip"]) or {}, geo.get(b["ip"]) or {})
            d = None if d is None else int(round(d))
            if b["ts"] < a_end:
                kind, hours = "overlap", 0
            else:
                hours = (b["ts"] - a_end) / 3600
                if hours > TRAVEL_MAX_H or d is None or d < TRAVEL_MIN_MI or d / max(hours, 0.05) <= TRAVEL_MPH:
                    continue
                kind = "travel"
            key = (kind, frozenset((a["ip"], b["ip"])), b["ts"] // DAY)
            if key in seen:
                break
            seen.add(key)
            alerts.append(dict(kind=kind, ip_a=a["ip"], ip_b=b["ip"], at=b["ts"], miles=d, hours=round(hours, 1)))
            break
    alerts.sort(key=lambda x: x["at"], reverse=True)
    return dict(ips=out, alerts=alerts[:10], many=many, many_days=MANY_DAYS,
                home=dict(ip=home["ip"], place=_place(home_info)) if home else None)
