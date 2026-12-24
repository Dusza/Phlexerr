"""One-time "look up my history" for the MaxMind source. Two steps, so nothing is spent before you agree:
1. scan: read the Tautulli history and count the addresses that have no MaxMind answer yet (no credit used).
2. run: look those addresses up, newest first, until done or until the monthly limit is reached."""
import threading
import time

from . import clients, ipinfo, ipstore, maxmind

SCAN_MAX_PLAYS = 100000
PAUSE = 0.12                      # seconds between lookups, to stay well under MaxMind's rate limit
_lock = threading.Lock()
_s = {"phase": "idle", "total": 0, "done": 0, "failed": 0, "message": "", "todo": [], "cancel": False}


def status(cfg):
    with _lock:
        out = {k: v for k, v in _s.items() if k not in ("todo", "cancel")}
    c = maxmind.cap(cfg.ipinfo_raw)
    left = max(0, c - ipstore.used(cfg, maxmind.SOURCE)) if c else None
    out["room"] = left                                  # lookups left under the monthly limit (None = no limit)
    return out


def _set(**kw):
    with _lock:
        _s.update(kw)


def _scan(cfg):
    try:
        t = clients.Tautulli(cfg)
        last, start, seen = {}, 0, 0
        while seen < SCAN_MAX_PLAYS:
            rows, total = t.recent(start, 1000)
            if not rows:
                break
            for r in rows:
                clean, why = ipinfo.classify(str(r.get("ip_address") or ""))
                if not why:
                    try:
                        ts = int(float(r.get("started") or r.get("date") or 0))
                    except (TypeError, ValueError):
                        ts = 0
                    last[clean] = max(last.get(clean, 0), ts)
            seen += len(rows)
            start += len(rows)
            if start >= total:
                break
        have = ipstore.get_many(cfg, set(last), maxmind.SOURCE)
        todo = sorted((ip for ip in last if ip not in have), key=lambda ip: -last[ip])
        _set(phase="ready", todo=todo, total=len(todo), done=0, failed=0, message=f"Read {seen:,} plays and found {len(last):,} addresses. {len(todo):,} have no MaxMind answer yet.")
    except Exception as e:                              # shown in Settings; never crash the thread silently
        _set(phase="error", message=f"Could not read the Tautulli history: {e}")


def _run(cfg):
    with _lock:
        todo = list(_s["todo"])
    done = failed = 0
    why = ""
    for ip in todo:
        with _lock:
            if _s["cancel"]:
                why = "Stopped."
                break
        d = maxmind.lookup(cfg, ip)
        if d.get("error") and d.get("stop"):
            why = d["error"]
            break
        done, failed = done + (0 if d.get("error") else 1), failed + (1 if d.get("error") else 0)
        _set(done=done, failed=failed)
        time.sleep(PAUSE)
    left = len(todo) - done - failed
    _set(phase="done", done=done, failed=failed, todo=[], message=(why + " " if why else "") + f"Looked up {done:,} addresses." + (f" {left:,} are left; run it again to continue." if left > 0 else ""))


def plan(cfg):
    with _lock:
        if _s["phase"] in ("scanning", "running"):
            return False
        _s.update(phase="scanning", todo=[], total=0, done=0, failed=0, message="Reading the Tautulli history…", cancel=False)
    threading.Thread(target=_scan, args=(cfg,), daemon=True).start()
    return True


def run(cfg):
    with _lock:
        if _s["phase"] != "ready" or not _s["todo"]:
            return False
        _s.update(phase="running", done=0, failed=0, message="Looking up addresses…", cancel=False)
    threading.Thread(target=_run, args=(cfg,), daemon=True).start()
    return True


def cancel():
    with _lock:
        if _s["phase"] == "running":
            _s["cancel"] = True
        elif _s["phase"] in ("ready", "error", "done"):
            _s.update(phase="idle", todo=[], total=0, message="")
