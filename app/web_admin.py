"""LingoSpeak 工作台。Windows 发行版入口为 desktop.py。"""
import os
import io
import re
import sys
import json
import time
import glob
import ctypes
import subprocess
import threading
from pathlib import Path
from run_ledger import read_report
import scrcpy_windows
import wireless

if os.name == "nt":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = Path(os.environ.get("LINGO_DATA_DIR", APP_DIR)).resolve()
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)
DEVICE_CONF = BASE_DIR / "lingo_web.json"
PORT = int(os.environ.get("LINGO_WEB_PORT", "19292"))
START_LOG_GLOB = "run_web_*.log"
CONF_LOCK = threading.RLock()
START_LOCK = threading.Lock()
SCHEDULE_LOCK = threading.Lock()
DRAINING = threading.Event()
UPDATE_STATE = None
CHAPTER_JOB = None
CHAPTER_RESULT = None
WORKER = os.environ.get("LINGO_WORKER_PYTHON") or sys.executable
DEFAULT_TIMING = {"play": 300, "next": 300, "entry": 800}


def valid_timing(value):
    return (isinstance(value, dict) and value.keys() == DEFAULT_TIMING.keys()
            and all(type(ms) is int and 0 <= ms <= 3000 for ms in value.values()))


def playback_timing(conf):
    value = conf.get("playback_ms")
    return value if valid_timing(value) else DEFAULT_TIMING


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


OEM_CP = (f"cp{ctypes.windll.kernel32.GetConsoleOutputCP() or ctypes.windll.kernel32.GetOEMCP()}"
          if os.name == "nt" else "utf-8")


def run_cmd(args, timeout=20):
    try:
        # The tray owns stdin. On Windows, a child inspecting that pipe can
        # block at startup while the control thread waits for its next command.
        r = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding=OEM_CP, errors="replace", timeout=timeout,
                           cwd=str(BASE_DIR), creationflags=0x08000000 if os.name == "nt" else 0)
        if args[:2] == ["adb", "devices"]:
            # The client can print the header before the server reports a failure.
            return (r.stdout or "").strip() if getattr(r, "returncode", 0) == 0 else "__ERR__ adb devices"
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return f"__ERR__ {e}"


# ---------------- adb ----------------
def adb_row(line):
    # mDNS can add a suffix such as " (2)" inside a wireless serial.
    match = re.match(r"^(.+?\._adb-tls-connect\._tcp|\S+)\s+(\S+)(.*)$", line.strip())
    if not match:
        return None
    serial, state, rest = match.groups()
    model = re.search(r"\bmodel:(\S+)", rest)
    model = model[1].replace("_", " ") if model else ""
    return {"serial": serial, "state": state, "model": model,
            "usb": ":" not in serial and not serial.endswith("._adb-tls-connect._tcp"),
            "name": model or serial}


def adb_devices():
    """Live scan for operations. An unsuccessful query is not an empty ADB list."""
    out = run_cmd(["adb", "devices", "-l"])
    lines = [line.strip() for line in out.splitlines()
             if line.strip() and not line.lstrip().startswith("*")]
    if not lines or lines[0] != "List of devices attached":
        return {"error": "未能读取 ADB 设备列表", "devices": []}
    devs = []
    for line in lines[1:]:
        device = adb_row(line)
        if not device or line.startswith(("adb:", "adb.exe:", "error:", "__ERR__")):
            return {"error": "ADB 返回的设备列表不完整", "devices": []}
        devs.append(device)
    identities = {d["serial"]: read_device_identity(d["serial"])
                  for d in devs if d["state"] == "device"}
    with CONF_LOCK:
        conf = load_conf()
        for d in devs:
            addr = d["serial"]
            d["identity_verified"] = bool(identities.get(addr))
            d["identity"] = identities.get(addr) or conf.get("device_identities", {}).get(addr) or addr
        before = json.dumps(conf, sort_keys=True)
        for addr, identity in identities.items():
            if identity:
                bind_device_identity(conf, addr, identity)
        if json.dumps(conf, sort_keys=True) != before:
            save_conf(conf)
    routes().confirmed(devs)
    return {"devices": devs, "remarks": conf.get("device_remarks", {})}


class DeviceDisplay:
    """One on-demand scan for all viewers. Never use its snapshot to run a command."""

    def __init__(self, wait=0.85, reuse=1.0):
        self.wait = wait
        self.reuse = reuse
        self.lock = threading.Lock()
        self.pending = None
        self.expires = self.deadline = 0
        self.last = {"devices": []}
        self.checked_at = self.error = None
        self.changed = False

    def invalidate(self):
        # A scan begun before an explicit connection change must not undo it.
        with self.lock:
            self.changed = True
            self.expires = 0

    def _scan(self, done):
        result = {"error": "未能读取 ADB 设备列表"}
        try:
            for _ in range(2):
                try:
                    result = adb_devices()
                except Exception as exc:
                    log(f"设备列表查询异常：{type(exc).__name__}")
                if not result.get("error") or DRAINING.is_set():
                    break
        finally:
            with self.lock:
                if not self.changed:
                    now = time.monotonic()
                    self.expires = now + self.reuse
                    self.error = result.get("error")
                    if not self.error:
                        self.last = result
                        self.checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
                        # A slow result must reach the next five-second page refresh,
                        # even if every scan takes longer than the HTTP wait budget.
                        if now >= self.deadline:
                            self.expires = max(self.expires, now + 6)
                self.pending = None
                done.set()

    def get(self):
        with self.lock:
            now = time.monotonic()
            if self.pending is None and now >= self.expires:
                self.changed = False
                self.pending = threading.Event()
                self.deadline = now + self.wait
                try:
                    threading.Thread(target=self._scan, args=(self.pending,), daemon=True).start()
                except RuntimeError:
                    self.pending = None
                    self.error = "暂时无法启动 ADB 查询"
            done, deadline = self.pending, self.deadline
        if done is not None:
            # All viewers share the same deadline, including during a long server stall.
            done.wait(max(0, deadline - time.monotonic()))
        with self.lock:
            pending = self.pending is not None or self.changed or bool(self.error)
            result = {**self.last, "adb_pending": pending, "adb_checked_at": self.checked_at}
            if pending:
                result["devices"] = [dict(d, state="checking", last_state=d["state"],
                                          identity_verified=False) for d in self.last["devices"]]
                if self.error:
                    result["error"] = self.error
            else:
                self.expires = min(self.expires, time.monotonic() + self.reuse)
            return result


DEVICE_DISPLAY = DeviceDisplay()


def read_device_identity(addr):
    return wireless.read_identity(addr, run_cmd)


def routes():
    return wireless.Routes(DEVICE_CONF.parent)


def wireless_records(conf):
    entries = []
    for key, row in routes().records(conf).items():
        addr = row["addr"]
        identity = key.removeprefix("hw:")
        name = (conf.get("device_identity_remarks", {}).get(identity)
                or conf.get("device_remarks", {}).get(addr) or row.get("label")
                or conf.get("device_models", {}).get(addr, {}).get("label") or addr)
        failures = row.get("failures", 0)
        entries.append({"key": key, "identity": identity, "addr": addr, "name": name,
                        "endpoint": wireless.endpoint(addr), "failures": failures,
                        "paused": wireless.paused(row)})
    return entries


def bind_device_identity(conf, addr, identity):
    aliases = conf.setdefault("device_identities", {})
    names = conf.setdefault("device_identity_remarks", {})
    remarks = conf.setdefault("device_remarks", {})
    previous = aliases.get(addr)
    if identity not in names and previous in (None, identity) and addr in remarks:
        names[identity] = remarks[addr]
    aliases[addr] = identity
    if names.get(identity):
        remarks[addr] = names[identity]
    else:
        remarks.pop(addr, None)


def update_device_remark(conf, addr, name):
    aliases = conf.get("device_identities", {})
    identity = aliases.get(addr)
    targets = [addr]
    if identity:
        # An empty value is a tombstone: old aliases must not resurrect a cleared name.
        conf.setdefault("device_identity_remarks", {})[identity] = name
        targets = [a for a, i in aliases.items() if i == identity]
    remarks = conf.setdefault("device_remarks", {})
    for target in targets:
        if name:
            remarks[target] = name
        else:
            remarks.pop(target, None)


def set_remark(addr, name):
    if not isinstance(addr, str) or not addr.strip():
        return {"ok": False, "error": "缺少设备地址"}
    identity = read_device_identity(addr)
    name = (name or "").strip()
    with CONF_LOCK:
        conf = load_conf()
        if identity:
            bind_device_identity(conf, addr, identity)
        update_device_remark(conf, addr, name)
        save_conf(conf)
    return {"ok": True, "addr": addr, "name": name,
            "remarks": conf["device_remarks"]}


def daily_key(conf, addr):
    if addr.startswith("hw:"):
        return addr
    identity = conf.get("device_identities", {}).get(addr)
    return "hw:" + identity if identity else addr


def migrate_daily_identities(conf):
    for field in ("daily_devices", "daily_tried", "daily_retried", "daily_playback_started", "playback_devices"):
        if field in conf:
            conf[field] = list(dict.fromkeys(daily_key(conf, a) for a in conf[field] if a))
    if "daily_deltas" in conf:
        conf["daily_deltas"] = {daily_key(conf, a): v
                                for a, v in conf["daily_deltas"].items()}


def online_daily_address(conf, key, devices):
    return next((d["serial"] for d in devices
                 if d["state"] == "device" and daily_key(conf, d["serial"]) == key), None)


def daily_view(conf, devices):
    records = routes().records(conf)

    def address(key):
        return (online_daily_address(conf, key, devices)
                or records.get(key, {}).get("addr")
                or next((a for a in conf.get("device_identities", {})
                         if daily_key(conf, a) == key), key))
    return {"daily_devices": [address(k) for k in conf.get("daily_devices", [])],
            "daily_tried": [address(k) for k in conf.get("daily_tried", [])],
            "daily_deltas": {address(k): v for k, v in conf.get("daily_deltas", {}).items()},
            "daily_playback_results": {address(k): v for k, v in conf.get("daily_playback_results", {}).items()}}


def connect_daily_device(key):
    scan = adb_devices()
    if scan.get("error"):
        return {"ok": False, "error": scan["error"], "retry_adb": True}
    devices = scan["devices"]
    conf = load_conf()
    key = daily_key(conf, key)
    addr = online_daily_address(conf, key, devices)
    if addr and (not key.startswith("hw:") or read_device_identity(addr) == key[3:]):
        return {"ok": True, "addr": addr}
    if addr:
        return {"ok": False, "error": "暂时无法确认原设备身份", "retry_adb": True}
    record = routes().records(conf).get(key)
    candidate = record["addr"] if record else normalize_addr(key)
    if record and wireless.paused(record):
        return {"ok": False, "paused": True,
                "error": "已暂停自动连接" if record.get("disabled") else wireless.CHANGED}
    if wireless.endpoint(candidate) and (record or not key.startswith("hw:")):
        return connect_wireless(key, candidate, manual=False)
    return {"ok": False, "error": "设备未在线，未找到匹配硬件身份的连接"}


def set_daily_devices(devices):
    if not isinstance(devices, list) or not all(isinstance(d, str) and d for d in devices):
        return {"ok": False, "error": "定时设备列表无效"}
    with CONF_LOCK:
        conf = load_conf()
        conf["daily_devices"] = list(dict.fromkeys(
            daily_key(conf, d) for d in (devices or []) if d))
        save_conf(conf)
        saved = load_conf()
    return {"ok": saved.get("daily_devices") == conf["daily_devices"],
            "daily_devices": daily_view(saved, [])["daily_devices"]}


def normalize_addr(addr):
    addr = (addr or "").strip()
    # 只给 IPv4（无端口）补 :5555；USB 序列号不是主机名，不能补
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", addr):
        addr += ":5555"
    return addr


def connect_wireless(key, addr, *, manual, previous=None):
    result = routes().connect(key, addr, run_cmd, manual=manual, previous=previous)
    DEVICE_DISPLAY.invalidate()
    if not result["ok"]:
        return result
    addr, identity = result["addr"], result["identity"]
    with CONF_LOCK:
        conf = load_conf()
        old = previous or addr
        name = conf.get("device_remarks", {}).get(old) or result.get("label")
        bind_device_identity(conf, addr, identity)
        if name and identity not in conf.get("device_identity_remarks", {}):
            update_device_remark(conf, addr, name)
        if previous and previous != addr:
            if conf.get("device") == previous:
                conf["device"] = addr
            if previous in conf.get("device_models", {}):
                conf["device_models"].setdefault(addr, conf["device_models"][previous])
            if key == previous and previous not in conf.get("device_identities", {}):
                # A previously unverified address may already be in a queue.
                bind_device_identity(conf, previous, identity)
        save_conf(conf)
    return result


def adb_connect(addr, *, key=None, previous=None):
    if not isinstance(addr, str):
        return {"ok": False, "error": "缺少设备地址"}
    addr = normalize_addr(addr)
    if not addr:
        return {"ok": False, "error": "缺少设备地址"}
    conf = load_conf()
    if key is not None or previous is not None:
        record = routes().records(conf).get(key) if isinstance(key, str) else None
        if not record or record["addr"] != previous:
            return {"ok": False, "error": "设备记录已变更，请刷新设备"}
        return connect_wireless(key, addr, manual=True, previous=previous)
    if ":" not in addr:
        # USB and auto-discovered mDNS addresses are already registered with ADB.
        rows = (adb_row(line) for line in run_cmd(["adb", "devices"], 15).splitlines())
        online = any(row and row["serial"] == addr and row["state"] == "device" for row in rows)
        return {"ok": online, "addr": addr,
                "output": "设备在线" if online else "设备不在线，请检查连接与调试授权"}
    return connect_wireless(daily_key(conf, addr), addr, manual=True)


def adb_pair(addr, code):
    addr = (addr or "").strip()
    code = (code or "").strip()
    if not addr or not code:
        return {"ok": False, "error": "需要 IP:端口 和 配对码"}
    out = run_cmd(["adb", "pair", addr, code], 25)
    DEVICE_DISPLAY.invalidate()
    ok = "successfully paired" in out.lower()
    return {"ok": ok, "addr": addr, "output": out}


def adb_disconnect(addr):
    if not isinstance(addr, str):
        return {"ok": False, "error": "请指定要断开的设备"}
    addr = normalize_addr(addr)
    if not addr or addr.startswith("-"):
        return {"ok": False, "error": "请指定要断开的设备"}
    out = run_cmd(["adb", "disconnect", addr], 25)
    DEVICE_DISPLAY.invalidate()
    if out.startswith("__ERR__"):
        return {"ok": False, "error": wireless.BUSY}
    if not re.search(r"(?im)^disconnected(?:\s|$)", out):
        return {"ok": False, "error": "断开失败，请刷新设备后重试"}
    if wireless.endpoint(addr) or wireless.mdns(addr):
        routes().pause(daily_key(load_conf(), addr), addr)
    return {"ok": True, "addr": addr, "output": out}


# ---------------- 设备配置 ----------------
def load_conf():
    with CONF_LOCK:
        try:
            conf = json.loads(DEVICE_CONF.read_text(encoding="utf-8"))
            migrate_daily_identities(conf)
            return conf
        except Exception:
            return {}


def save_conf(patch):
    with CONF_LOCK:
        conf = {**load_conf(), **patch}
        migrate_daily_identities(conf)
        try:
            temp = DEVICE_CONF.with_suffix(".json.tmp")
            temp.write_text(json.dumps(conf, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temp, DEVICE_CONF)
        except Exception as e:
            log(f"保存配置失败: {e}")
        return conf


# ---------------- 网页偏好 ----------------
def console_preferences(conf):
    return {
        "mode": conf.get("view_mode", conf.get("run_mode", "reading")),
        "multiple": [key.removeprefix("hw:") for key in conf["playback_devices"]]
                    if "playback_devices" in conf else None,
        "target_xp": conf.get("playback_target_xp"),
        "reset_once": conf.get("reset_once", False),
        "theme": conf.get("theme", "dark"),
        "log_filter": conf.get("log_filter", "summary"),
        "log_auto": conf.get("log_auto", True),
    }


def save_preferences(body):
    """Merge only the edited controls so separate browsers can edit independently."""
    enums = {"mode": ("reading", "playback_forever"), "theme": ("light", "dark"),
             "log_filter": ("all", "summary", "errors")}
    patch = {}
    if not isinstance(body, dict) or not body:
        return {"ok": False, "error": "缺少设置"}
    with CONF_LOCK:
        conf = load_conf()
        for key, value in body.items():
            if key in enums and value in enums[key]:
                patch["view_mode" if key == "mode" else key] = value
            elif key in ("reset_once", "log_auto") and type(value) is bool:
                patch[key] = value
            elif key == "target_xp" and (value is None or
                                         type(value) is int and 0 < value < 2**53):
                patch["playback_target_xp"] = value
            elif (key == "multiple" and isinstance(value, list) and len(value) <= 16
                  and all(isinstance(v, str) and 0 < len(v) <= 256 for v in value)):
                patch["playback_devices"] = list(dict.fromkeys(daily_key(conf, v) for v in value))
            elif (key == "device" and isinstance(value, str) and value
                  and value in conf.get("device_identities", {})):
                patch["device"] = value
            else:
                return {"ok": False, "error": "设置无效，请刷新设备或检查输入"}
        save_conf(patch)
        saved = load_conf()
        ok = all(k in saved and saved[k] == v for k, v in patch.items())
        return {"ok": ok, "preferences": console_preferences(saved)}


# ---------------- test.py 进程 ----------------
def lingo_processes():
    if os.environ.get("LINGO_DATA_DIR"):
        from desktop import workers
        return workers()
    out = run_cmd(["wmic", "process", "where",
                   "name like 'python%%' and (commandline like '%%test.py%%' or commandline like '%%playback_runner.py%%')",
                   "get", "processid,commandline", "/format:list"], 25)
    rows, command = [], ""
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("CommandLine="):
            command = line[12:]
        elif line.startswith("ProcessId=") and line[10:].isdigit():
            rows.append({"pid": line[10:], "command": command})
    return rows


def lingo_pids():
    rows = lingo_processes()
    return [r['pid'] for r in rows], '\n'.join(r['command'] for r in rows)


def active_tasks(processes=None, conf=None):
    processes = lingo_processes() if processes is None else processes
    rows = {r['pid']: r['command'] for r in processes}
    conf = load_conf() if conf is None else conf
    sync = CHAPTER_JOB
    tasks = [*conf.get('managed_tasks', []), *([sync] if sync else [])]
    return [t for t in tasks
            if str(t['pid']) in rows and t['run_token'] in rows[str(t['pid'])]]


def stop_forever_tasks():
    for row in lingo_processes():
        if 'playback_runner.py' in row['command'] and '--forever' in row['command']:
            run_cmd(['taskkill', '/F', '/PID', row['pid']], 15)


def _safe_tag(s):
    """清洗成文件名安全片段（保留中文/字母数字/点横杠），最长 32 字符。"""
    return (re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", str(s or "").strip(),
                   flags=re.UNICODE).strip("-.") or "")[:32] or None


def device_tag(addr):
    """日志文件名用的设备标签：备注名 + 市售名（REDMI/Galaxy 等）> 型号 > serial；
    名称缓存进 device_models，设备离线时仍能沿用上次标签。"""
    conf = load_conf()
    models = dict(conf.get("device_models") or {})
    info = dict(models.get(addr) or {})
    if not info.get("label"):
        out = run_cmd(["adb", "-s", addr, "shell", "getprop",
                       "ro.product.marketname"], 10).strip()
        if (out and not out.startswith(("adb.exe", "__ERR__"))
                and "not found" not in out):
            info["label"] = out
        else:  # 有些设备的 marketname 为空，退回 adb 列表里的型号
            found = next((d for d in adb_devices().get("devices", [])
                          if d.get("serial") == addr), None)
            if found and found.get("model"):
                info["label"] = found["model"].strip()
        if info.get("label"):
            models[addr] = info
            save_conf({"device_models": models})
    remark = (conf.get("device_remarks") or {}).get(addr) or ""
    return (_safe_tag("-".join([p for p in (remark, info.get("label")) if p]))
            or _safe_tag(addr) or addr)


def log_dev_info(name):
    """从日志文件名反查设备，返回 {name, tag, serial, label, remark}。"""
    out = {"name": name, "tag": None, "serial": None, "label": None, "remark": None}
    m = re.match(r"run_web_(.+)_\d{4}_\d{4}(?:\.|$)", name or "")
    if not m:
        return out
    tag = m.group(1)
    out["tag"] = tag
    conf = load_conf()
    models = conf.get("device_models") or {}
    remarks = conf.get("device_remarks") or {}
    serial = next((s for s, v in models.items()
                   if _safe_tag("-".join([p for p in (remarks.get(s) or "",
                                                      (v or {}).get("label") or "") if p])) == tag
                   or _safe_tag((v or {}).get("label") or "") == tag
                   or _safe_tag(s) == tag or s == tag), None)
    out["serial"] = serial
    if serial:
        out["label"] = _safe_tag((models.get(serial) or {}).get("label"))
        out["remark"] = remarks.get(serial)
    elif ":" in tag or re.fullmatch(r"[0-9a-f]{6,}", tag or ""):
        out["serial"] = tag
    return out


def _finish_chapter_sync(proc, token):
    """Wait on the process, independent of the browser and proxy request deadline."""
    global CHAPTER_JOB, CHAPTER_RESULT
    result = {"ok": False, "error": "同步未完成，请检查设备和小程序后重试"}
    try:
        out, _ = proc.communicate(timeout=110)
        payload = json.loads(out.splitlines()[-1])
        if isinstance(payload, dict) and payload.get("ok") == (proc.returncode == 0):
            result = payload
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        result["error"] = "同步超时，已保留上次核对的进度"
    except (OSError, IndexError, ValueError):
        pass
    finally:
        CHAPTER_RESULT = {"run_token": token, **result}
        CHAPTER_JOB = None
        SCHEDULE_LOCK.release()


def sync_chapters(device):
    """Reserve the scheduler until the list worker exits. Never queue a stale request."""
    global CHAPTER_JOB, CHAPTER_RESULT
    if not SCHEDULE_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "正在调度任务或同步章节，请稍后重试"}
    started = False
    try:
        with START_LOCK:
            if DRAINING.is_set() or lingo_processes():
                return {"ok": False, "error": "请等当前任务结束后再同步章节"}
            if not device:
                return {"ok": False, "error": "请选择在线设备"}
            expected = load_conf().get("device_identities", {}).get(device)
            scan = adb_devices()
            if scan.get("error"):
                return {"ok": False, "error": scan["error"]}
            row = next((d for d in scan["devices"] if d["serial"] == device and d["state"] == "device"), None)
            if not row:
                return {"ok": False, "error": "请选择在线设备"}
            if expected and (not row.get("identity_verified") or row["identity"] != expected):
                return {"ok": False, "error": "无法确认设备身份，请刷新设备"}
            token = str(time.time_ns())
            proc = subprocess.Popen(
                [WORKER, "-B", "-X", "utf8", str(APP_DIR / "test.py"),
                 "--run-token", token, "--sync-chapters"],
                cwd=str(BASE_DIR), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=0x08000000 if os.name == "nt" else 0,
                env={**os.environ, "LINGO_DEVICE": device, "LINGO_RUN_TOKEN": token,
                     "LINGO_DEVICE_KEY": daily_key(load_conf(), device),
                     "LINGO_RESET_DAILY": "0", "LINGO_FARM": "0", "PYTHONUTF8": "1"})
            CHAPTER_JOB = {"pid": proc.pid, "device": device, "run_token": token, "mode": "chapter_sync"}
            CHAPTER_RESULT = {"run_token": token}
            try:
                threading.Thread(target=_finish_chapter_sync, args=(proc, token), daemon=True).start()
            except RuntimeError:
                proc.kill()
                proc.communicate()
                CHAPTER_JOB = CHAPTER_RESULT = None
                raise
            started = True
            return {"ok": True, "run_token": token}
    except (OSError, RuntimeError):
        return {"ok": False, "error": "无法启动章节同步，请稍后重试"}
    finally:
        if not started:
            SCHEDULE_LOCK.release()


def start_lingo(device=None, reset_daily=False, device_wait=None, mode="reading", target_xp=None,
                daily_key=None):
    with START_LOCK:
        if DRAINING.is_set():
            return {"ok": False, "error": "工作台正在重启，请稍后重试"}
        if CHAPTER_JOB:
            return {"ok": False, "error": "正在同步章节，请稍后重试"}
        return _start_lingo(device, reset_daily, device_wait, mode, target_xp, daily_key)


def _start_lingo(device=None, reset_daily=False, device_wait=None, mode="reading", target_xp=None,
                 daily_key=None):
    if mode not in ("reading", "playback", "playback_forever"):
        return {"ok": False, "error": "未知运行模式"}
    if target_xp not in (None, ""):
        try:
            if isinstance(target_xp, bool) or not re.fullmatch(r"[0-9]+", str(target_xp)):
                raise ValueError()
            target_xp = int(target_xp)
            if target_xp <= 0:
                raise ValueError()
        except (ValueError, TypeError):
            return {"ok": False, "error": "目标经验须为正整数或留空"}
    else:
        target_xp = None
    addr = normalize_addr(device or load_conf().get("device") or "")
    if not addr:
        return {"ok": False, "error": "请先选择设备"}
    rows = lingo_processes()
    tasks = active_tasks()
    expected = (daily_key[3:] if daily_key and daily_key.startswith("hw:")
                else load_conf().get("device_identities", {}).get(addr))
    identity = read_device_identity(addr)
    if not identity:
        # Some devices do not expose a hardware serial. Never substitute a stored
        # identity, or start solely on the strength of a previous device list.
        if expected or run_cmd(["adb", "-s", addr, "get-state"], 5) != "device":
            return {"ok": False, "error": "暂时无法确认设备在线，请稍后重试", "retry_adb": True}
        identity = addr
    if expected and identity != expected:
        return {"ok": False, "error": "设备身份已变化，请重新选择设备"}
    if rows:
        known = {str(t['pid']) for t in tasks}
        if mode != 'playback_forever' or any(r['pid'] not in known for r in rows):
            return {"ok": False, "error": "有读课或未受管任务运行，请待其结束"}
        if any(t['mode'] != 'playback_forever' or t['identity'] == identity for t in tasks):
            return {"ok": False, "error": "设备已占用，或存在非并行任务"}
    run_token = str(time.time_ns())
    logname = f"run_web_{device_tag(addr)}_{time.strftime('%m%d_%H%M')}.{run_token}.log"
    logpath = LOGS_DIR / logname
    env = {**os.environ, "LINGO_DEVICE": addr, "PYTHONUTF8": "1",
           "LINGO_DEVICE_KEY": "hw:" + identity if identity != addr else addr,
           "LINGO_FORCE_LANDSCAPE":
               "1" if load_conf().get("force_landscape", True) else "0",
           "LINGO_RESET_DAILY": "1" if reset_daily else "0",
           "LINGO_FARM": "1" if load_conf().get("farm_mode", False) else "0"}
    if device_wait is not None:
        env["LINGO_DEVICE_WAIT"] = str(int(device_wait))
    env.pop("WECOM_USER_ID", None)
    env["LINGO_RUN_TOKEN"] = run_token
    command = [WORKER, "-B", "-X", "utf8", str(APP_DIR / "test.py"), "--run-token", run_token]
    output = None
    if mode in ("playback", "playback_forever"):
        output = str(BASE_DIR / "playback" / ("web_" + str(time.time_ns())))
        command = [WORKER, "-B", "-X", "utf8", str(APP_DIR / "playback/playback_runner.py"),
                   "--serial", addr, "--rounds", "1", "--output", output,
                   "--run-token", run_token]
        command += ["--live-timing", "--schedule-config", str(DEVICE_CONF)]
        if mode == "playback_forever":
            command += ["--forever"]
            if target_xp is not None:
                command += ["--target-xp", str(target_xp)]
    fout = open(logpath, "w", encoding="utf-8", errors="replace")
    DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        command,
        cwd=str(BASE_DIR), stdin=subprocess.DEVNULL, stdout=fout, stderr=subprocess.STDOUT,
        env=env, creationflags=DETACHED if os.name == "nt" else 0,
        close_fds=True,
    )
    fout.close()
    tasks.append({'pid': proc.pid, 'device': addr, 'identity': identity, 'mode': mode,
                  'target_xp': target_xp, 'farm': env["LINGO_FARM"] == "1",
                  'landscape': env["LINGO_FORCE_LANDSCAPE"] == "1",
                  'run_token': run_token, 'log': logname, 'output': output,
                  'daily_key': daily_key})
    update = {"managed_tasks": tasks, "last_start": time.strftime("%Y-%m-%d %H:%M:%S"),
              "log": logname, "run_mode": mode, "playback_output": output}
    if not load_conf().get("device") or (mode == "reading" and not daily_key):
        update["device"] = addr
    if reset_daily and mode == "reading":
        update["reset_once"] = False
    conf = save_conf(update)
    return {"ok": True, "device": addr, "log": logname, "started_ts": int(time.time()),
            "conf": conf, "output": output, "reset_applied": bool(reset_daily)}


def stop_lingo(device=None):
    if device:
        pids = [str(t['pid']) for t in active_tasks() if t['device'] == device]
    else:
        pids, _ = lingo_pids()
    if not pids:
        return {"ok": True, "stopped": [], "message": "当前未在运行"}
    outs = []
    for p in pids:
        outs.append(run_cmd(["taskkill", "/F", "/PID", p], 15))
    return {"ok": True, "stopped": pids, "output": outs}


# ---------------- 每日定时读课 ----------------
DAILY_DEFAULT_TIME = "07:30"


def set_daily(enabled, daily_time=None):
    patch = {"daily_enabled": bool(enabled)}
    if daily_time and re.match(r"^\d{2}:\d{2}$", daily_time):
        patch["daily_time"] = daily_time
    conf = save_conf(patch)
    return {"ok": True, "daily_enabled": conf.get("daily_enabled", False),
            "daily_time": conf.get("daily_time", DAILY_DEFAULT_TIME)}


def wait_lingo_done(max_wait=12 * 3600, exclude_forever=False):
    t0 = time.time()
    while time.time() - t0 < max_wait:
        time.sleep(20)
        rows = lingo_processes()
        if exclude_forever:
            rows = [r for r in rows if '--forever' not in r['command']]
        if not rows:
            return True
    return False


def read_score_delta(since_ts):
    """读 BASE_DIR/score_history.json 中 since_ts 之后最近一条运行记录的经验值变化。
    条目格式由 test.py 写入：started 时间 + xp_before/xp_after/xp_gained；
    读不到/无新条目返回 None。"""
    try:
        history = json.loads((BASE_DIR / "score_history.json").read_text(encoding="utf-8"))
        if not isinstance(history, list):
            return None
        latest, latest_dt = None, None
        for e in history:
            s = e.get("started") if isinstance(e, dict) else None
            if not s:
                continue
            try:
                dt = time.mktime(time.strptime(s, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                continue
            if dt >= since_ts - 120 and (latest_dt is None or dt >= latest_dt):
                latest, latest_dt = e, dt
        if not latest or "xp_gained" not in latest:
            return None
        return {"xp_gained": latest.get("xp_gained"),
                "xp_before": latest.get("xp_before"),
                "xp_after": latest.get("xp_after"),
                "stop_reason": latest.get("stop_reason")}
    except Exception:
        return None


STOP_REASON_TEXT = {
    "idle_rounds": "连续无评分熔断",
    "round_cap": "轮数上限",
    "quota_full": "额度用尽",
    "speaker_offline": "扬声器离线",
    "user_terminated": "手动终止",
    "process_died": "进程异常终止",
    "device_gone": "设备失联",
    "quota_before_start": "启动时额度已用尽",
    "not_logged_in": "企微未登录",
}


def record_daily_delta(addr, since_ts):
    """读本次运行的分数变化并写入 daily_deltas；返回 delta（可能为 None）。"""
    delta = None
    for _ in range(6):
        delta = read_score_delta(since_ts)
        if delta:
            break
        time.sleep(10)
    deltas = dict(load_conf().get("daily_deltas") or {})
    if delta:
        deltas[addr] = delta
    else:
        # 无运行记录：多半是额度已尽（test.py 在读到 XP 前就退出），否则视为进程异常终止
        cnt = 0
        today = time.strftime("%Y-%m-%d")
        try:
            for p in BASE_DIR.glob("daily_ai_score_state*.json"):
                try:
                    st = json.loads(p.read_text(encoding="utf-8"))
                    if st.get("date") == today and int(st.get("count", 0)) >= 100:
                        cnt = 100; break
                except Exception:
                    pass
        except Exception:
            cnt = -1
        deltas[addr] = {"xp_gained": None,
                        "stop_reason": "quota_before_start" if cnt >= 100 else "process_died"}
    save_conf({"daily_deltas": deltas})
    if delta and delta.get("xp_gained"):
        log(f"🏅 {addr} 今日分数变化: {delta['xp_before']} → "
            f"{delta['xp_after']}（{'+' if (delta['xp_gained'] or 0) >= 0 else ''}{delta['xp_gained']}）")
    else:
        rs = (delta or {}).get("stop_reason") or (deltas[addr] or {}).get("stop_reason")
        log(f"🏅 {addr} 未正常加分: {STOP_REASON_TEXT.get(rs, rs or '未知原因')}"
            + (f"（+{delta['xp_gained']}）" if delta and delta.get("xp_gained") is not None else ""))
    return delta or deltas[addr]


def playback_task_keys(conf, devices, live=None):
    """今日待处理刷分的设备：未启动过的，以及刷分进程仍在线的（在线用于回收结束结果）。"""
    if live is None:
        live = {t.get("daily_key") for t in active_tasks() if t.get("daily_key")}
    started = conf.get("daily_playback_started") or []
    return [d for d in devices if d not in started or d in live]


def playback_result(output_dir):
    """从 forever 运行的 events.jsonl 汇总题数、加分与结束原因。"""
    try:
        events = [json.loads(line) for line in
                  (Path(output_dir) / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        return None
    plays = [e for e in events if e["kind"] == "play"]
    stop = next((e for e in reversed(events) if e["kind"] in ("stop", "error")), None)
    reason = (stop or {}).get("reason") or (stop or {}).get("error") or "进程已结束"
    gained = (stop or {}).get("gained")
    if gained is None:
        gained = sum(e.get("gained", 0) for e in plays)
    return {"running": False, "plays": len(plays), "gained": gained, "reason": reason}


def reclaim_playback_results():
    """已结束（让路/达标/异常）的无限刷分进程：从事件文件写回最终结果。"""
    live = {t.get("daily_key") for t in active_tasks() if t.get("daily_key")}
    with CONF_LOCK:
        conf = load_conf()
        results = dict(conf.get("daily_playback_results") or {})
        changed = False
        for key in conf.get("daily_playback_started") or []:
            res = results.get(key)
            if key in live or not res or not res.get("running"):
                continue
            finished = playback_result(res.get("output")) if res.get("output") else None
            results[key] = finished or {"running": False, "reason": "进程已结束"}
            changed = True
            log(f"🏁 每日无限刷分结束 {key}: {results[key]}")
        if changed:
            save_conf({"daily_playback_results": results})


def run_daily_playback(devices):
    """读课全部完成后，多台设备同时启动无限刷分。

    每台 runner 自带「次日定时读课前 30 秒让路」，因此这里不等待进程退出；
    次日到点时调度器另有 stop_forever_tasks 兜底强停。"""
    conf = load_conf()
    if not conf.get("daily_enabled") or not conf.get("daily_playback", True):
        return
    # 先回收已结束进程的结果（即使无待启动设备也要做）
    reclaim_playback_results()
    live = {t.get("daily_key") for t in active_tasks() if t.get("daily_key")}
    pending = [k for k in playback_task_keys(conf, devices, live) if k not in live]
    # 只等非 forever 进程（读课等）结束；已在跑的 forever 不阻塞其它设备启动
    if pending and not wait_lingo_done(exclude_forever=True):
        return
    for key in pending:
        conf = load_conf()
        if not conf.get("daily_enabled") or not conf.get("daily_playback", True):
            return
        connection = connect_daily_device(key)
        result = (start_lingo(device=connection["addr"], mode="playback_forever", daily_key=key)
                  if connection.get("ok") else connection)
        if result.get("retry_adb") or result.get("retry_in") or result.get("paused"):
            log(f"保留待启动的定时播放 {key}：{result.get('error')}")
            continue
        with CONF_LOCK:
            conf = load_conf()
            started = list(dict.fromkeys((conf.get("daily_playback_started") or []) + [key]))
            results = dict(conf.get("daily_playback_results") or {})
            if result.get("ok"):
                results[key] = {"running": True, "output": result.get("output")}
                log(f"🎵 每日无限刷分已启动: {key}")
            else:
                results[key] = {"running": False, "reason": result.get("error", "启动失败")}
                log(f"⚠️ 每日无限刷分启动失败({key}): {result.get('error')}")
            save_conf({"daily_playback_started": started, "daily_playback_results": results})


def daily_scheduler_loop():
    """到点自动开始读课；当天已触发过则不再触发。
    勾选了设备（≥1台）：按 daily_devices 顺序逐台刷完（等上一进程结束再开下一台，
    到点时若有任务在跑则等它结束后继续队列）；后台重启后按 daily_tried 续跑剩余设备。
    跑完稳定在线的设备后，今天掉线被跳过的设备进入等待重试队列（每台等 5 分钟再试）。
    未勾选时维持旧行为（跑当前锁定设备，运行中则跳过）。"""
    while True:
        time.sleep(20)
        SCHEDULE_LOCK.acquire()
        try:
            if DRAINING.is_set():
                return
            conf = load_conf()
            if not conf.get("daily_enabled"):
                continue
            daily_time = conf.get("daily_time") or DAILY_DEFAULT_TIME
            today = time.strftime("%Y-%m-%d")
            if time.strftime("%H:%M") < daily_time:
                continue
            if conf.get("daily_last_fired") != today:
                stop_forever_tasks()
            scan = adb_devices()
            if scan.get("error"):
                continue  # Leave today's queue intact until ADB can answer.
            conf = load_conf()
            devices = [d for d in (conf.get("daily_devices") or []) if d]
            # No five-minute wait or automatic connection for a paused endpoint.
            # Keep the queue and tried list intact so a corrected route can resume.
            paused = {k for k, row in routes().records(conf).items() if wireless.paused(row)
                      and not online_daily_address(conf, k, scan["devices"])}
            if not devices:
                if conf.get("daily_last_fired") == today:
                    run_daily_playback([k for k in conf.get("daily_tried", []) if k not in paused])
                    continue
                if daily_key(conf, conf.get("device") or "") in paused:
                    continue
                pids, _ = lingo_pids()
                if pids:
                    save_conf({"daily_last_fired": today})
                    log(f"⏰ 每日定时 {daily_time}：读课已在运行，跳过")
                    continue
                connection = connect_daily_device(conf.get("device") or "")
                r = start_lingo(device=connection["addr"]) if connection.get("ok") else connection
                if r.get("retry_adb") or r.get("paused") or r.get("retry_in"):
                    continue
                save_conf({"daily_last_fired": today})
                log(f"⏰ 每日定时读课已自动启动: {r.get('device') or r.get('error')}"
                    if r.get("ok") else f"⚠️ 每日定时读课启动失败: {r.get('error')}")
                if r.get("ok") and wait_lingo_done():
                    key = daily_key(load_conf(), connection["addr"])
                    save_conf({"daily_tried": [key], "daily_playback_started": [], "daily_playback_results": {}})
                    run_daily_playback([key])
                continue
            devices = [d for d in devices if d not in paused]
            if not devices:
                reclaim_playback_results()
                continue
            tried = [d for d in (conf.get("daily_tried") or []) if d]
            if conf.get("daily_last_fired") == today and all(d in tried for d in devices):
                run_daily_playback(devices)
                continue
            if conf.get("daily_last_fired") != today:
                save_conf({"daily_last_fired": today, "daily_tried": [], "daily_deltas": {}, "daily_retried": [], "daily_playback_started": [], "daily_playback_results": {}})
            retried = set(load_conf().get("daily_retried") or [])
            skipped = set()
            idx = 0
            while idx < len(devices):
                if not load_conf().get("daily_enabled"):
                    break
                addr = devices[idx]
                tried = [d for d in (load_conf().get("daily_tried") or []) if d]
                if addr in tried or addr in skipped:
                    idx += 1
                    continue
                pids, _ = lingo_pids()
                if pids:
                    log(f"⏰ 每日定时：读课运行中，等其结束后再刷 {addr}")
                    wait_lingo_done()
                    continue
                connection = connect_daily_device(addr)
                if not connection.get("ok"):
                    if connection.get("paused"):
                        log(f"每日定时：{addr} {connection['error']}")
                        paused.add(addr)
                        idx += 1
                        continue
                    log(f"⚠️ 每日定时：{addr} 连接失败，暂记跳过，稳定设备跑完后再等待重试")
                    skipped.add(addr)
                    idx += 1
                    continue
                r = start_lingo(device=connection["addr"], daily_key=addr)
                if r.get("retry_adb"):
                    skipped.add(addr)
                elif r.get("ok"):
                    log(f"⏰ 每日定时读课已自动启动: {addr}")
                    wait_lingo_done()
                    delta = record_daily_delta(addr, r.get("started_ts") or int(time.time()))
                    if delta and delta.get("stop_reason") in ("device_gone", "process_died"):
                        skipped.add(addr)  # 掉线中止：不进 tried，留给末尾等待重试
                    else:
                        save_conf({"daily_tried": tried + [addr]})
                else:
                    log(f"⚠️ 每日定时读课启动失败({addr}): {r.get('error')}")
                    save_conf({"daily_tried": tried + [addr]})
                idx += 1
            # 稳定在线设备已跑完；掉线设备进入等待重试：每台等 5 分钟再试一次
            while load_conf().get("daily_enabled"):
                tried = [d for d in (load_conf().get("daily_tried") or []) if d]
                pend = [d for d in devices if d not in tried and d not in retried and d not in paused]
                if not pend:
                    break
                addr = pend[0]
                if wireless.paused(routes().saved().get(addr, {})):
                    paused.add(addr)
                    continue
                log(f"⏳ 等待重试掉线设备 {addr}（5 分钟后检查）...")
                time.sleep(300)
                if not load_conf().get("daily_enabled"):
                    break
                connection = connect_daily_device(addr)
                r = (start_lingo(device=connection["addr"], device_wait=300, daily_key=addr)
                     if connection.get("ok") else connection)
                if r.get("paused"):
                    paused.add(addr)
                    continue
                if r.get("retry_adb"):
                    break
                if r.get("retry_in"):
                    # Let the ordinary scheduler revisit this device after backoff.
                    retried.add(addr)
                    continue
                retried.add(addr)
                save_conf({"daily_retried": sorted(retried)})
                if not r.get("ok"):
                    log(f"⚠️ 等待重试启动失败({addr}): {r.get('error')}")
                    save_conf({"daily_tried": tried + [addr]})
                    continue
                log(f"⏰ 等待重试已启动: {addr}")
                wait_lingo_done()
                record_daily_delta(addr, r.get("started_ts") or int(time.time()))
                save_conf({"daily_tried": [d for d in (load_conf().get("daily_tried") or []) if d != addr] + [addr]})
            devices = [key for key in devices if key not in paused]
            if devices and set(devices).issubset(load_conf().get("daily_tried", [])):
                run_daily_playback(devices)
        except Exception as e:
            log(f"⚠️ 每日调度异常: {e}")
        finally:
            SCHEDULE_LOCK.release()


# ---------------- scrcpy 投屏 ----------------
CAST_LOCK = threading.Lock()


def cast_sessions():
    return scrcpy_windows.sessions(load_conf().get("device_identities", {}), run_cmd)


def arrange_casts(active):
    scrcpy_windows.arrange(active)
    if os.name == "nt":
        labels = {k: _safe_tag(v) for k, v in load_conf().get("device_identity_remarks", {}).items()}
        scrcpy_windows.label_windows(active, labels)


def scrcpy_status():
    try:
        active = cast_sessions()
        return {"running": bool(active), "pids": [str(w["pid"]) for w in active],
                "windows": [{k: w[k] for k in ("serial", "identity", "pid")} for w in active]}
    except (OSError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc)}


def scrcpy_control(action, body):
    if not isinstance(body, dict):
        return {"ok": False, "error": "投屏参数无效"}
    with CAST_LOCK:
        try:
            active = cast_sessions()
            if action == "arrange":
                arrange_casts(active)
                return {"ok": True, "message": f"已排列 {len(active)} 个窗口"}
            conf = load_conf()
            serial = body.get("device", conf.get("device"))
            if not isinstance(serial, str) or not serial:
                return {"ok": False, "error": "未选定设备"}
            expected = body.get("identity") or conf.get("device_identities", {}).get(serial, serial)
            if action == "stop":
                selected = [w for w in active if w["identity"] == expected]
                for window in selected:
                    scrcpy_windows.close(window)
                return {"ok": True, "message": "已关闭投屏" if selected else "投屏已关闭"}
            if action != "start":
                return {"ok": False, "error": "未知投屏操作"}
            scan = adb_devices()
            if scan.get("error"):
                return {"ok": False, "error": scan["error"]}
            devices = scan["devices"]
            device = next((d for d in devices if d["serial"] == serial and d["state"] == "device"), None)
            if not device:
                return {"ok": False, "error": "设备已离线，请刷新设备"}
            identity = read_device_identity(serial)
            if not identity or identity != device["identity"] or (body.get("identity") and identity != expected):
                return {"ok": False, "error": "无法确认设备身份，请刷新设备"}
            if any(w["identity"] == identity for w in active):
                return {"ok": True, "message": "此设备已在投屏"}
            label = _safe_tag(conf.get("device_remarks", {}).get(serial) or device["model"]) or identity
            scrcpy_windows.start(serial, identity, label, BASE_DIR)
            active = cast_sessions()
            if not any(w["identity"] == identity for w in active):
                return {"ok": False, "error": f"投屏窗口已退出，请查看 logs/scrcpy.{identity}.out.log"}
            if len(active) > 1:
                arrange_casts(active)
            return {"ok": True, "device": serial, "message": "已启动投屏"}
        except (OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}


# ---------------- 日志 ----------------
GPU_CACHE = {"ts": 0, "data": None}


def gpu_status(refresh=False):
    """跑 gpu_probe.py 子进程检测 ORT DML 可用性与 OCR 真实 GPU 推理（10 分钟缓存）。"""
    import time as _t
    if GPU_CACHE["data"] is not None and not refresh and _t.time() - GPU_CACHE["ts"] < 600:
        return GPU_CACHE["data"]
    out = run_cmd([WORKER, "-B", "-X", "utf8", APP_DIR / "gpu_probe.py"], 120)
    try:
        data = json.loads(out.splitlines()[-1])
    except Exception:
        data = {"error": out[:300]}
    prov = data.get("providers") or []
    probe = data.get("probe") or {}
    attached = probe.get("attached") or []
    gpu_ep = probe.get("gpu_ep") or ("DmlExecutionProvider"
                                     if "DmlExecutionProvider" in prov
                                     else None)
    data["gpu_ok"] = (bool(gpu_ep) and gpu_ep in attached
                      and probe.get("infer") is True)
    data["gpu_ep_name"] = ("DirectML" if gpu_ep == "DmlExecutionProvider"
                           else "CUDA" if gpu_ep == "CUDAExecutionProvider"
                           else None)
    GPU_CACHE.update(ts=_t.time(), data=data)
    return data


def list_logs(limit=6):
    files = sorted(glob.glob(str(LOGS_DIR / "run_*.log")),
                   key=os.path.getmtime, reverse=True)[:limit]
    return [Path(f).name for f in files]


def tail_log(name=None, n=150):
    names = list_logs()
    if not names:
        return {"name": None, "lines": []}
    if name not in names:
        name = names[0]
    path = LOGS_DIR / name
    if not path.exists():
        path = BASE_DIR / name
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - n * 400))
            data = f.read().decode("utf-8", errors="replace")
        lines = data.splitlines()
        return {"name": name, "dev": log_dev_info(name), "lines": lines[-n:]}
    except Exception as e:
        return {"name": name, "lines": [], "error": str(e)}


# ---------------- HTTP ----------------
def build_page():
    """Serve the local assets together, including through the existing reverse proxy."""
    web = APP_DIR / "web"
    page = (web / "console.html").read_text(encoding="utf-8")
    for name in ("console.css", "sky.svg", "console.js"):
        page = page.replace(f"<!-- {name} -->", (web / name).read_text(encoding="utf-8"))
    return page


PAGE = build_page()


class Handler(BaseHTTPRequestHandler):
    proxy_settings = None  # Only the desktop server manages HTTPS origins.

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            data = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/api/devices":
            self._json({**DEVICE_DISPLAY.get(), "wireless": wireless_records(load_conf())})
        elif u.path == "/api/status":
            adb = DEVICE_DISPLAY.get()
            online = adb.get("devices", [])
            rows = lingo_processes()
            pids = [r["pid"] for r in rows]
            cmdline = "\n".join(r["command"] for r in rows)
            conf = load_conf()
            schedule = daily_view(conf, online)
            tasks = active_tasks(rows, conf)
            device = conf.get("device")
            if device and not any(d["state"] == "device" and d["serial"] == device for d in online):
                device = online_daily_address(conf, daily_key(conf, device), online) or device
            mode = conf.get("run_mode", "reading")
            if rows:
                mode = "playback_forever" if "--forever" in cmdline else "reading"
            if tasks:
                mode = tasks[0]["mode"]
            self._json({"running": bool(pids), "pids": pids, "tasks": tasks,
                        "chapter_sync": CHAPTER_RESULT,
                        "updates": UPDATE_STATE,
                        "proxy": self.proxy_settings,
                        "preferences": console_preferences(conf),
                        "devices": online, "remarks": conf.get("device_remarks", adb.get("remarks", {})),
                        "adb_error": adb.get("error"), "adb_pending": adb["adb_pending"],
                        "adb_checked_at": adb["adb_checked_at"],
                        "wireless": wireless_records(conf),
                        "device": device, "log": conf.get("log"),
                        "force_landscape": conf.get("force_landscape", True),
                        "farm_mode": bool(conf.get("farm_mode", False)),
                        "daily_playback": conf.get("daily_playback", True),
                        "playback_ms": playback_timing(conf),
                        "run_mode": mode,
                        "daily_playback_results": schedule["daily_playback_results"],
                        "daily_enabled": bool(conf.get("daily_enabled", False)),
                        "daily_time": conf.get("daily_time", DAILY_DEFAULT_TIME),
                        "daily_last_fired": conf.get("daily_last_fired"),
                        "daily_devices": schedule["daily_devices"],
                        "daily_tried": schedule["daily_tried"],
                        "daily_deltas": schedule["daily_deltas"],
                        "today": time.strftime("%Y-%m-%d"),
                        "device_names": conf.get("device_models", {}),
                        "cmdline": cmdline[:160]})
        elif u.path == "/api/statistics":
            report = read_report(BASE_DIR)
            for user in report['users'].values():
                for run in user['runs']:
                    run.pop('observations', None)
            self._json(report)
        elif u.path == "/api/gpu":
            self._json(gpu_status(refresh=(q.get("refresh") or ["0"])[0] == "1"))
        elif u.path == "/api/scrcpy":
            self._json(scrcpy_status())
        elif u.path == "/api/logs":
            names = list_logs()
            self._json({"names": names,
                        "devs": {n: log_dev_info(n) for n in names}})
        elif u.path == "/api/log":
            n = max(1, min(2000, int((q.get("n") or ["150"])[0])))
            self._json(tail_log((q.get("name") or [None])[0], n))
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        body = self._read_body()
        if u.path == "/api/chapters/sync":
            self._json(sync_chapters(body.get("device") if isinstance(body, dict) else None))
        elif u.path == "/api/preferences":
            self._json(save_preferences(body))
        elif u.path == "/api/connect":
            r = adb_connect(body.get("addr"), key=body.get("key"), previous=body.get("previous"))
            if r.get("ok") and body.get("remember", True):
                save_conf({"device": r["addr"]})
                # 连上即视为选定设备：若任务在跑，提示需重启才换机
            self._json(r)
        elif u.path == "/api/pair":
            self._json(adb_pair(body.get("addr"), body.get("code")))
        elif u.path == "/api/disconnect":
            self._json(adb_disconnect(body.get("addr")))
        elif u.path == "/api/start":
            devices = body.get('devices')
            if devices is not None:
                if body.get('mode') != 'playback_forever' or not isinstance(devices, list) or not devices or len(devices) > 16 or not all(isinstance(d, str) and d for d in devices):
                    self._json({'ok': False, 'error': '请选择1到16台设备'})
                    return
                results = [{"device": d, **start_lingo(d, mode='playback_forever', target_xp=body.get('target_xp'))} for d in dict.fromkeys(devices)]
                self._json({'ok': all(r['ok'] for r in results), 'results': results})
            else:
                self._json(start_lingo(body.get("device"), bool(body.get("reset")), mode=body.get("mode", "reading"), target_xp=body.get("target_xp")))
        elif u.path == "/api/stop":
            self._json(stop_lingo(body.get("device")))
        elif u.path in ("/api/scrcpy/start", "/api/scrcpy/stop", "/api/scrcpy/arrange"):
            self._json(scrcpy_control(u.path.rsplit("/", 1)[1], body))
        elif u.path == "/api/force_landscape":
            conf = save_conf({"force_landscape": bool(body.get("on"))})
            self._json({"ok": True, "force_landscape":
                        conf.get("force_landscape", True)})
        elif u.path == "/api/daily":
            self._json(set_daily(body.get("on"), body.get("time")))
        elif u.path == "/api/daily_playback":
            conf = save_conf({"daily_playback": bool(body.get("on"))})
            self._json({"ok": True, "daily_playback": conf["daily_playback"]})
        elif u.path == "/api/playback_timing":
            if not valid_timing(body):
                self._json({"ok": False, "error": "三项间隔须为 0–3000 毫秒的整数"})
                return
            with CONF_LOCK:
                save_conf({"playback_ms": body})
                saved = load_conf().get("playback_ms")
            self._json({"ok": saved == body, "playback_ms": saved})
        elif u.path == "/api/daily_devices":
            self._json(set_daily_devices(body.get("devices")))
        elif u.path == "/api/remark":
            self._json(set_remark(body.get("addr"), body.get("name")))
        elif u.path == "/api/farm":
            conf = save_conf({"farm_mode": bool(body.get("on"))})
            farm = bool(conf.get("farm_mode", False))
            for target in (BASE_DIR / "mode_config.json", os.environ.get("LINGO_SHARED_MODE")):
                if target:
                    try:
                        Path(target).write_text(
                            json.dumps({"farm_mode": farm}), encoding="utf-8")
                    except OSError:
                        pass
            self._json({"ok": True, "farm_mode": farm})
        else:
            self._json({"error": "not found"}, 404)


def warm_device_models():
    """启动时缓存一次在线设备的市售名，使旧格式日志也能反查出设备名。"""
    try:
        for d in DEVICE_DISPLAY.get()["devices"]:
            if d.get("state") == "device":
                device_tag(d["serial"])
    except Exception as e:
        log(f"预热设备名失败: {e}")


if __name__ == "__main__":
    from desktop import main
    main()
