"""Wireless ADB routes shared by the console, scheduler and independent workers."""
from contextlib import closing, contextmanager
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time


LIMIT = 3
BACKOFF = (30, 120)
CHANGED = "连续 3 次连接失败，端口可能已变更。已暂停自动重连，请核对 IP 和端口。"
BUSY = "暂时无法确认 ADB 状态，请稍后重试"


def endpoint(addr):
    """Return a normalized IP:port or hostname:port, never a USB or mDNS serial."""
    if not isinstance(addr, str):
        return None
    host, _, port = addr.strip().rpartition(":")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        return None
    if ("[" in host or "]" in host) and not re.fullmatch(r"\[[0-9a-fA-F:]+\]", host):
        return None
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        host = str(ip) if ip.version == 4 else f"[{ip}]"
    except ValueError:
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host)
                or not re.search("[a-zA-Z]", host)):
            return None
    return f"{host}:{int(port)}"


def mdns(addr):
    return isinstance(addr, str) and addr.endswith("._adb-tls-connect._tcp")


def paused(row):
    return bool(row.get("disabled")) or row.get("failures", 0) >= LIMIT


def read_identity(addr, run):
    for prop in ("ro.serialno", "ro.boot.serialno"):
        value = run(["adb", "-s", addr, "shell", "getprop", prop], 5).strip()
        if (re.fullmatch(r"[A-Za-z0-9_-]{4,128}", value)
                and value.lower() not in {"unknown", "null", "none", "0123456789abcdef", "__err__"}):
            return value
    return None


class Routes:
    """Small transactions reserve a single attempt. No database lock is held during ADB."""

    def __init__(self, folder):
        self.path = Path(folder) / "wireless.sqlite3"

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS routes (
                device TEXT PRIMARY KEY, addr TEXT NOT NULL, failures INTEGER DEFAULT 0,
                retry_at REAL DEFAULT 0, lease REAL DEFAULT 0, disabled INTEGER DEFAULT 0,
                label TEXT DEFAULT '')""")
            yield db

    def saved(self):
        if not self.path.exists():
            return {}
        with closing(sqlite3.connect(self.path, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='routes'").fetchone():
                return {}
            return {r["device"]: dict(r) for r in db.execute("SELECT * FROM routes")}

    def records(self, conf):
        # Keep one preferred route per physical device. Old aliases remain in the
        # profile for historical logs, remarks and schedules, never as a retry loop.
        records = {}
        for addr, identity in conf.get("device_identities", {}).items():
            key = "hw:" + identity
            if endpoint(addr) or (mdns(addr) and key not in records):
                records[key] = {"device": key, "addr": addr}
        aliases = conf.get("device_identities", {})
        # Historical model/remark entries alone are not active connection settings.
        for addr in (*(conf.get("daily_devices") or []), conf.get("device")):
            if not addr or addr.startswith("hw:") or not (endpoint(addr) or mdns(addr)):
                continue
            if addr not in aliases:
                records[addr] = {"device": addr, "addr": addr}
            elif addr == conf.get("device") and endpoint(addr):
                key = "hw:" + aliases[addr]
                records[key] = {"device": key, "addr": addr}
        records.update(self.saved())
        return records

    def pause(self, key, addr, label=""):
        with self.transaction() as db:
            db.execute("""INSERT INTO routes(device,addr,disabled,label) VALUES (?,?,1,?)
                          ON CONFLICT(device) DO UPDATE SET disabled=1,lease=0""", (key, addr, label))

    def confirmed(self, devices):
        """A verified recovery breaks a streak. Explicitly paused routes stay paused."""
        if not self.path.exists():
            return
        rows = self.saved()
        for d in devices:
            if not d.get("identity_verified") or not (endpoint(d["serial"]) or mdns(d["serial"])):
                continue
            key = "hw:" + d["identity"]
            # A device saved before the first successful scan now has a hardware ID.
            if d["serial"] in rows:
                with self.transaction() as db:
                    db.execute("""UPDATE OR IGNORE routes SET device=? WHERE device=? AND addr=? AND lease=0""",
                               (key, d["serial"], d["serial"]))
                    db.execute("""DELETE FROM routes WHERE device=? AND addr=? AND lease=0 AND disabled=0
                                  AND EXISTS(SELECT 1 FROM routes WHERE device=?)""",
                               (d["serial"], d["serial"], key))
                rows = self.saved()
            row = rows.get(key)
            if (row and row["addr"] == d["serial"] and not paused(row)
                    and (row["failures"] or row["retry_at"])):
                with self.transaction() as db:
                    db.execute("""UPDATE routes SET failures=0,retry_at=0 WHERE device=? AND addr=?
                                  AND lease=0 AND disabled=0 AND failures<?""", (key, d["serial"], LIMIT))

    def connect(self, key, addr, run, *, manual=False, previous=None):
        addr = endpoint(addr)
        if not addr:
            return {"ok": False, "error": "请填写有效的 IP 和端口（1–65535）"}
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO routes(device,addr) VALUES (?,?)", (key, previous or addr))
            row = dict(db.execute("SELECT * FROM routes WHERE device=?", (key,)).fetchone())
            if previous and row["addr"] != previous:
                return {"ok": False, "error": "地址已更新，请刷新设备"}
            now = time.time()
            if row["lease"] > now:
                return {"ok": False, "error": "正在连接这台设备，请稍候", "retry_adb": True}
            if not manual:
                if paused(row):
                    return {"ok": False, "paused": True,
                            "error": "已暂停自动连接" if row["disabled"] else CHANGED}
                if row["retry_at"] > now:
                    return {"ok": False, "retry_in": int(row["retry_at"] - now) + 1, "retry_adb": True,
                            "error": "无线重连间隔尚未结束"}
                addr = endpoint(row["addr"]) or addr
            lease = now + 60
            db.execute("UPDATE routes SET lease=? WHERE device=?", (lease, key))

        identity = None
        error = BUSY
        failed = False
        try:
            output = run(["adb", "connect", addr], 25).strip()
            if output.startswith("__ERR__") and "timed out" in output.lower():
                # Distinguish an unreachable endpoint from a blocked local server.
                listing = run(["adb", "devices"], 5)
                if listing.startswith("List of devices attached") and not re.search(
                        r"(?im)^(?:adb(?:\.exe)?:|error:|__ERR__)", listing):
                    online = any(line.strip() == addr + "\tdevice" for line in listing.splitlines())
                    output = "connected to " + addr if online else "failed to connect"
            if re.search(r"(?im)^(?:already )?connected to ", output):
                identity = read_identity(addr, run)
                if identity and key.startswith("hw:") and key != "hw:" + identity:
                    identity = None
                    failed = True
                    error = "该地址属于另一台设备，已保留原记录"
            elif "authenticat" in output.lower() or "unauthorized" in output.lower():
                error = "请先确认无线调试配对和授权"
            elif (not output.startswith("__ERR__") and
                  not re.search(r"(?i)daemon|adb server|connect to (?:the )?server", output)):
                failed = bool(re.search(r"(?i)cannot connect|failed to connect|unable to connect|"
                                        r"refused|timed out|unreachable|no route", output))
                if failed:
                    error = "无法连接，请检查无线调试 IP 和端口"
        except (OSError, subprocess.SubprocessError):
            pass

        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM routes WHERE device=? AND lease=?", (key, lease)).fetchone():
                return {"ok": False, "error": "连接设置已变化，请刷新设备"}
            if identity:
                resolved = "hw:" + identity
                db.execute("DELETE FROM routes WHERE device=?", (key,))
                db.execute("""INSERT INTO routes(device,addr,label) VALUES (?,?,?)
                              ON CONFLICT(device) DO UPDATE SET addr=excluded.addr,failures=0,
                              disabled=0,retry_at=0,lease=0""", (resolved, addr, row["label"]))
                return {"ok": True, "addr": addr, "identity": identity, "label": row["label"]}
            count = row["failures"]
            if failed and addr == row["addr"] and not row["disabled"]:
                count = min(LIMIT, count + 1)
            delay = BACKOFF[0] if count < 2 else BACKOFF[1]
            db.execute("UPDATE routes SET failures=?,retry_at=?,lease=0 WHERE device=?",
                       (count, time.time() + delay, key))
        stopped = count >= LIMIT or bool(row["disabled"])
        return {"ok": False, "failures": count, "paused": stopped, "retry_adb": error == BUSY and not stopped,
                "retry_in": delay, "error": CHANGED if count == LIMIT and addr == row["addr"] else error}


class Unavailable(ConnectionError):
    def __init__(self, result):
        self.paused = result.get("paused", False)
        self.retry_in = result.get("retry_in", BACKOFF[0])
        super().__init__(result["error"])


def recover(connect, wait, remaining=300):
    """Retry within the worker's grace period. The route owns the shared attempt count."""
    for attempt in range(LIMIT + 1):
        try:
            return connect()
        except Unavailable as exc:
            if exc.paused or attempt == LIMIT or not 0 < exc.retry_in <= remaining:
                raise
            wait(exc.retry_in, str(exc))
            remaining -= exc.retry_in


def run_client(args, timeout):
    try:
        proc = subprocess.run(args, timeout=timeout, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return "__ERR__ timed out"
    except (OSError, subprocess.SubprocessError):
        return "__ERR__"
    if args[1] == "devices":
        return proc.stdout if proc.returncode == 0 else "__ERR__"
    return (proc.stdout + proc.stderr).strip()


def worker_device(u2, serial):
    """Give uiautomator2 a resolved device so it cannot loop disconnect/connect on an IP."""
    if not endpoint(serial) and not mdns(serial):
        return u2.connect(serial)
    import adbutils
    folder = Path(os.environ.get("LINGO_DATA_DIR") or Path.cwd())
    store = Routes(folder)
    try:
        conf = json.loads((folder / "lingo_web.json").read_bytes())
    except (OSError, ValueError):
        conf = {}
    identity = conf.get("device_identities", {}).get(serial)
    key = os.environ.get("LINGO_DEVICE_KEY") or ("hw:" + identity if identity else serial)
    listing = run_client(["adb", "devices"], 12)
    if not listing.startswith("List of devices attached") or re.search(
            r"(?im)^(?:adb(?:\.exe)?:|error:|__ERR__)", listing):
        raise Unavailable({"error": BUSY})
    online = {line.rsplit("\t", 1)[0] for line in listing.splitlines() if line.endswith("\tdevice")}
    saved = store.records(conf).get(key, {})
    addr = serial if serial in online else saved.get("addr", serial)
    if addr not in online and key.startswith("hw:"):
        # A verified USB/mDNS route may already be available. Never probe past ports.
        addr = next((a for a, value in conf.get("device_identities", {}).items()
                     if value == key[3:] and a in online), addr)
    if addr in online:
        if key.startswith("hw:") and read_identity(addr, run_client) != key[3:]:
            raise Unavailable({"error": "无法确认原设备身份"})
        if key.startswith("hw:"):
            store.confirmed([{"identity": key[3:], "serial": addr, "identity_verified": True}])
    elif endpoint(addr):
        result = store.connect(key, addr, run_client)
        if not result["ok"]:
            raise Unavailable(result)
        addr = result["addr"]
        os.environ["LINGO_DEVICE_KEY"] = "hw:" + result["identity"]
    else:
        raise Unavailable({"error": "无线设备尚未上线"})
    return u2.connect(adbutils.adb.device(serial=addr))
