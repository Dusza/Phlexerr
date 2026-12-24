"""A permanent local store of IP lookup answers (SQLite, in the data folder).
One row per address and source. It saves lookups, and so saves money with a paid source.
It also keeps a count of paid lookups for each month, for the monthly limit."""
import json
import os
import sqlite3
import threading
import time

FILE = "ipcache.db"
_lock = threading.Lock()
_ready = set()


def _connect(cfg):
    path = os.path.join(cfg.config_dir, FILE)
    os.makedirs(cfg.config_dir, exist_ok=True)
    new = not os.path.exists(path)
    if new:                                           # the file holds addresses, so keep it private
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    if path not in _ready:
        with _lock:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE IF NOT EXISTS ips (ip TEXT NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY (ip, source))")
            con.execute("CREATE TABLE IF NOT EXISTS usage (month TEXT NOT NULL, source TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (month, source))")
            con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            con.commit()
        _ready.add(path)
    return con


def month_key(now=None):
    return time.strftime("%Y-%m", time.gmtime(now if now is not None else time.time()))


def get(cfg, ip, source):
    """(answer dict, time it was looked up) or None."""
    con = _connect(cfg)
    try:
        r = con.execute("SELECT at, data FROM ips WHERE ip=? AND source=?", (ip, source)).fetchone()
    finally:
        con.close()
    if not r:
        return None
    try:
        return json.loads(r["data"]), int(r["at"])
    except ValueError:
        return None


def get_many(cfg, ips, source):
    """{ip: (answer, at)} for the addresses that have an answer from this source."""
    out, ips = {}, list(ips)
    con = _connect(cfg)
    try:
        for i in range(0, len(ips), 500):
            part = ips[i:i + 500]
            q = "SELECT ip, at, data FROM ips WHERE source=? AND ip IN (%s)" % ",".join("?" * len(part))
            for r in con.execute(q, [source, *part]):
                try:
                    out[r["ip"]] = (json.loads(r["data"]), int(r["at"]))
                except ValueError:
                    pass
    finally:
        con.close()
    return out


def get_other(cfg, ips, not_source):
    """{ip: (answer, at, source)}: the newest answer from any other source (a fallback to show)."""
    out, ips = {}, list(ips)
    con = _connect(cfg)
    try:
        for i in range(0, len(ips), 500):
            part = ips[i:i + 500]
            q = "SELECT ip, at, data, source FROM ips WHERE source<>? AND ip IN (%s) ORDER BY at ASC" % ",".join("?" * len(part))
            for r in con.execute(q, [not_source, *part]):
                try:
                    out[r["ip"]] = (json.loads(r["data"]), int(r["at"]), r["source"])
                except ValueError:
                    pass
    finally:
        con.close()
    return out


def put(cfg, ip, source, data, at=None):
    con = _connect(cfg)
    try:
        con.execute("INSERT OR REPLACE INTO ips (ip, source, at, data) VALUES (?,?,?,?)", (ip, source, int(at if at is not None else time.time()), json.dumps(data)))
        con.commit()
    finally:
        con.close()


def count(cfg, source=None):
    con = _connect(cfg)
    try:
        if source:
            return con.execute("SELECT COUNT(*) FROM ips WHERE source=?", (source,)).fetchone()[0]
        return con.execute("SELECT COUNT(*) FROM ips").fetchone()[0]
    finally:
        con.close()


def used(cfg, source, month=None):
    con = _connect(cfg)
    try:
        r = con.execute("SELECT n FROM usage WHERE month=? AND source=?", (month or month_key(), source)).fetchone()
    finally:
        con.close()
    return int(r["n"]) if r else 0


def add_use(cfg, source, n=1):
    con = _connect(cfg)
    try:
        con.execute("INSERT INTO usage (month, source, n) VALUES (?,?,?) ON CONFLICT(month, source) DO UPDATE SET n = n + excluded.n", (month_key(), source, n))
        con.commit()
    finally:
        con.close()


def meta_get(cfg, k, default=""):
    con = _connect(cfg)
    try:
        r = con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    finally:
        con.close()
    return r["v"] if r else default


def meta_set(cfg, k, v):
    con = _connect(cfg)
    try:
        con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?,?)", (k, str(v)))
        con.commit()
    finally:
        con.close()


def import_old_json(cfg, old):
    """Copy the answers of the old ipinfo.json file into the store, once. `old` is that file's content."""
    if meta_get(cfg, "imported_ipinfo_json") == "1":
        return 0
    n = 0
    con = _connect(cfg)
    try:
        for ip, v in (old or {}).items():
            if isinstance(v, dict) and isinstance(v.get("d"), dict):
                con.execute("INSERT OR IGNORE INTO ips (ip, source, at, data) VALUES (?,?,?,?)", (ip, "ipapi", int(v.get("at") or 0), json.dumps(v["d"])))
                n += 1
        con.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('imported_ipinfo_json', '1')")
        con.commit()
    finally:
        con.close()
    return n


def stamp(cfg):
    """Changes whenever an answer is added or replaced (used to drop cached history pages)."""
    con = _connect(cfg)
    try:
        r = con.execute("SELECT COUNT(*), COALESCE(MAX(at), 0) FROM ips").fetchone()
    finally:
        con.close()
    return (int(r[0]), int(r[1]))
