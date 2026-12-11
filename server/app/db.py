"""SQLite: temperature/humidity samples and device state."""
import sqlite3
import threading
import time

from .config import DATA_DIR

_lock = threading.Lock()
_conn = sqlite3.connect(DATA_DIR / "e1002.db", check_same_thread=False)
_conn.executescript("""
CREATE TABLE IF NOT EXISTS samples(
  device TEXT NOT NULL, ts INTEGER NOT NULL, t REAL NOT NULL, h REAL NOT NULL,
  PRIMARY KEY(device, ts));
CREATE TABLE IF NOT EXISTS devices(
  device TEXT PRIMARY KEY, last_seen INTEGER, battery_v REAL, battery_pct REAL,
  last_page TEXT, last_wake TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS battery(
  device TEXT NOT NULL, ts INTEGER NOT NULL, v REAL, pct REAL,
  PRIMARY KEY(device, ts));
""")


def add_samples(device, rows):
    """rows: [(ts, t, h)]; idempotent (resending creates no duplicates)."""
    with _lock:
        _conn.executemany("INSERT OR IGNORE INTO samples VALUES (?,?,?,?)",
                          [(device, ts, t, h) for ts, t, h in rows])
        _conn.commit()


def history(device, since_ts):
    with _lock:
        return _conn.execute("SELECT ts,t,h FROM samples WHERE device=? AND ts>=? ORDER BY ts",
                             (device, since_ts)).fetchall()


def latest(device):
    with _lock:
        return _conn.execute("SELECT ts,t,h FROM samples WHERE device=? ORDER BY ts DESC LIMIT 1",
                             (device,)).fetchone()


def _ensure_columns():
    with _lock:
        cols = {r[1] for r in _conn.execute("PRAGMA table_info(devices)").fetchall()}
        for name, typ in (("fw", "TEXT"), ("fw_at", "INTEGER")):
            if name not in cols:
                _conn.execute(f"ALTER TABLE devices ADD COLUMN {name} {typ}")
        _conn.commit()


_ensure_columns()


def touch_device(device, **kw):
    with _lock:
        _conn.execute("INSERT OR IGNORE INTO devices(device) VALUES (?)", (device,))
        kw["last_seen"] = int(time.time())
        sets = ",".join(f"{k}=?" for k in kw)
        _conn.execute(f"UPDATE devices SET {sets} WHERE device=?", (*kw.values(), device))
        _conn.commit()


def device(device_id):
    with _lock:
        r = _conn.execute("SELECT last_seen,battery_v,battery_pct,last_page,last_wake,fw,fw_at FROM devices WHERE device=?",
                          (device_id,)).fetchone()
    if not r:
        return None
    return dict(zip(("last_seen", "battery_v", "battery_pct", "last_page", "last_wake", "fw", "fw_at"), r))


def add_battery(device, rows):
    """rows: [(ts, v, pct)]; idempotent."""
    with _lock:
        _conn.executemany("INSERT OR IGNORE INTO battery VALUES (?,?,?,?)",
                          [(device, ts, v, pct) for ts, v, pct in rows])
        _conn.commit()


def battery_history(device, since_ts):
    with _lock:
        return _conn.execute("SELECT ts,v,pct FROM battery WHERE device=? AND ts>=? ORDER BY ts",
                             (device, since_ts)).fetchall()


def purge_future(device, now_ts, slack=600):
    """Deletes samples timestamped in the future (device clock was wrong)."""
    with _lock:
        a = _conn.execute("DELETE FROM samples WHERE device=? AND ts>?", (device, now_ts + slack)).rowcount
        b = _conn.execute("DELETE FROM battery WHERE device=? AND ts>?", (device, now_ts + slack)).rowcount
        _conn.commit()
    return a, b


def purge(device, before_ts):
    """Deletes a device's samples and battery data with ts <= before_ts (e.g. test data)."""
    with _lock:
        a = _conn.execute("DELETE FROM samples WHERE device=? AND ts<=?", (device, before_ts)).rowcount
        b = _conn.execute("DELETE FROM battery WHERE device=? AND ts<=?", (device, before_ts)).rowcount
        _conn.commit()
    return a, b


def get_settings() -> dict:
    import json
    with _lock:
        rows = _conn.execute("SELECT key, value FROM settings").fetchall()
    return {k: json.loads(v) for k, v in rows}


def set_settings(values: dict):
    """Replaces all saved overrides with values (an empty dict resets to ENV)."""
    import json
    with _lock:
        _conn.execute("DELETE FROM settings")
        _conn.executemany("INSERT INTO settings VALUES (?,?)", [(k, json.dumps(v)) for k, v in values.items()])
        _conn.commit()
