"""Request tab "Browse" rows: the groups of titles (trending, popular, streaming services) shown above the recent requests,
like Seerr's Discover page. Which rows appear is configurable in Settings."""
import re

# key -> (label, Seerr path, extra query). Streaming services use Seerr's watch-provider filter (TMDB provider ids).
BASE = {
    "trending": ("Trending", "/discover/trending", {}, None),
    "movies_popular": ("Popular movies", "/discover/movies", {"sortBy": "popularity.desc"}, "movie"),
    "tv_popular": ("Popular shows", "/discover/tv", {"sortBy": "popularity.desc"}, "tv"),
    "movies_upcoming": ("Upcoming movies", "/discover/movies/upcoming", {}, "movie"),
    "tv_upcoming": ("Upcoming shows", "/discover/tv/upcoming", {}, "tv"),
}
SERVICES = {"netflix": ("Netflix", 8), "prime": ("Amazon Prime Video", 9), "disney": ("Disney+", 337), "max": ("Max", 1899),
            "apple": ("Apple TV+", 350), "hulu": ("Hulu", 15), "paramount": ("Paramount+", 531), "peacock": ("Peacock", 386)}
KEYS = list(BASE) + ["svc_" + k for k in SERVICES]
FIELDS = ("browse_rows", "browse_region")
DEFAULTS = {"browse_rows": "trending,movies_popular,tv_popular,movies_upcoming", "browse_region": "US"}


def labels():
    return {**{k: v[0] for k, v in BASE.items()}, **{"svc_" + k: v[0] for k, v in SERVICES.items()}}


def validate(values):
    for k, v in values.items():
        if k not in FIELDS:
            return f"unknown setting: {k}"
        if not isinstance(v, str) or len(v) > 300:
            return f"invalid value for {k}"
        v = v.strip()
        if k == "browse_rows" and v and any(x not in KEYS for x in v.split(",")):
            return "unknown browse row"
        if k == "browse_region" and not re.fullmatch(r"[A-Za-z]{2}", v):
            return "region must be a two-letter country code, e.g. US"
    return None


def parse(raw):
    d = {**DEFAULTS, **{k: str(v).strip() for k, v in (raw or {}).items() if k in FIELDS}}
    rows = [x for x in d["browse_rows"].split(",") if x in KEYS]
    return {"rows": list(dict.fromkeys(rows)), "region": d["browse_region"].upper()}


def request_for(key, region, page):
    """(path, params, default media type) for a row, or None."""
    if key in BASE:
        _, path, extra, kind = BASE[key]
        return path, {**extra, "page": page}, kind
    if key.startswith("svc_") and key[4:] in SERVICES:
        pid = SERVICES[key[4:]][1]
        return None, {"watchProviders": str(pid), "watchRegion": region, "page": page, "sortBy": "popularity.desc"}, None
    return None
