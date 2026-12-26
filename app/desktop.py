"""Entry point for the Windows bundle. All mutable state belongs to the data directory."""
import contextlib
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import subprocess
import sys
import tempfile
import threading
import webbrowser

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
HOST = {}
HOST_FILE = APP.parent.parent / "host.json"


def proxy_origin(value):
    """Accept a DNS name with optional HTTPS scheme, external port and root slash."""
    text = value.strip() if isinstance(value, str) else ""
    match = re.fullmatch(r"(?:https://)?([a-z0-9.-]+)(?::([0-9]{1,5}))?/?", text, re.I | re.ASCII)
    if not match:
        raise ValueError("请填写域名或 HTTPS 地址，不含路径、账号或参数")
    name = match[1].lower()
    labels = name.split(".")
    if (len(name) > 253 or len(labels) < 2 or labels[-1] == "localhost"
            or not re.match("[a-z]", labels[-1])
            or not all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in labels)):
        raise ValueError("请输入完整域名，例如 reader.example.com")
    port = int(match[2] or 443)
    if not 1 <= port <= 65535:
        raise ValueError("端口范围为 1–65535")
    return "https://" + name + (f":{port}" if port != 443 else "")


def change_proxy(body, caller):
    """Called under CONF_LOCK. Publish a new list only after durable replacement."""
    if not isinstance(body, dict) or body.get("action") not in ("add", "edit", "remove"):
        raise ValueError("请选择添加、修改或移除")
    action, old = body["action"], body.get("old")
    origins = list(HOST.get("origins", []))
    if caller.startswith("https://") and caller not in origins:
        raise ValueError("当前域名已移除，请从本机打开工作台")
    if action != "add":
        if old not in origins:
            raise ValueError("域名列表已变化，请刷新后重试")
        if old == caller:
            raise ValueError("请先从新域名或内网打开工作台，再修改当前域名")
    if action == "remove":
        origins.remove(old)
    else:
        new = proxy_origin(body.get("domain"))
        if action == "edit" and new == old:
            return
        if new in origins:
            raise ValueError("该域名和端口已添加")
        if action == "add":
            origins.append(new)
        else:
            origins[origins.index(old)] = new

    # Never overwrite a profile edited outside this process, or accept other
    # host settings (e.g. executable paths) from a browser.
    saved = json.loads(HOST_FILE.read_bytes()) if HOST_FILE.exists() else {}
    if saved != HOST:
        raise ValueError("本机配置文件已变化，请重启工作台再修改")
    saved["origins"] = origins
    tmp = tempfile.NamedTemporaryFile(dir=HOST_FILE.parent, delete=False, suffix=".tmp")
    try:
        with tmp:
            tmp.write(json.dumps(saved, ensure_ascii=True, indent=2).encode("utf-8"))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, HOST_FILE)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    HOST["origins"] = origins


def workers():
    """Use the script path and run token to exclude other Python installations."""
    import psutil
    versions = APP.parent
    rows = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() != "python.exe":
            continue
        try:
            args = proc.cmdline()
            if len(args) < 7 or args[1:4] != ["-B", "-X", "utf8"] or "--run-token" not in args:
                continue
            rel = Path(args[4]).resolve().relative_to(versions)
            if rel.parts[1:] not in (("test.py",), ("playback", "playback_runner.py")):
                continue
            binary = Path(proc.exe())
            custom = os.environ.get("LINGO_WORKER_PYTHON")
            if not binary.is_relative_to(versions.parent / "runtime") and not (
                    custom and binary.resolve() == Path(custom).resolve()):
                continue
            rows.append({"pid": str(proc.pid), "command": subprocess.list2cmdline(args[4:])})
        except (psutil.Error, OSError, ValueError):
            continue
    return rows


def mirrors(windows):
    import psutil
    runtime = APP.parent.parent / "runtime"
    found = {}
    for pid in windows:
        try:
            proc = psutil.Process(pid)
            exe = Path(proc.exe())
            if exe.name.lower() != "scrcpy.exe" or not (exe.is_relative_to(runtime) or
                    exe.resolve() == Path(os.environ["LINGO_SCRCPY"]).resolve()):
                continue
            args = proc.cmdline()
            if any(a.startswith("--window-title=LingoSpeak") for a in args):
                found[pid] = args[args.index("-s") + 1]
        except (psutil.Error, ValueError, IndexError):
            continue
    return found


def configure(folder, host=None):
    host = host or {}
    folder = Path(host.get("data", folder)).resolve(strict=True)
    os.environ["LINGO_DATA_DIR"] = str(folder)
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    tools = Path(sys.executable).parent.parent / "tools"
    adb = Path(host.get("adb", tools / "adb.exe"))
    mirror = Path(host.get("scrcpy", tools / "scrcpy.exe"))
    for path in (adb, mirror, Path(host.get("worker", sys.executable))):
        if not path.is_absolute() or not path.is_file():
            raise RuntimeError("本机运行环境路径无效：" + path.name)
    os.environ["PATH"] = os.pathsep.join([str(adb.parent), str(tools), os.environ["PATH"]])
    os.environ["ADBUTILS_ADB_PATH"] = os.environ["ADB"] = str(adb)
    os.environ["LINGO_SCRCPY"] = str(mirror)
    os.environ["LINGO_WORKER_PYTHON"] = host.get("worker", sys.executable)
    # Only explicitly configured, pre-existing managed installations use these settings.
    os.environ["LINGO_RESTORE_ROTATION"] = "1" if host.get("restore_rotation") is True else "0"
    os.environ["LINGO_LEGACY_PERMISSIONS"] = "1" if host.get("legacy_permissions") is True else "0"
    if host.get("shared_mode"):
        os.environ["LINGO_SHARED_MODE"] = host["shared_mode"]
    os.chdir(folder)


def self_test():
    """Run before switching releases. Never connect to a device or the production database."""
    import runpy
    import sqlite3
    import importlib.resources as resources
    with tempfile.TemporaryDirectory() as name, contextlib.chdir(name):
        configure(Path(name))
        import web_admin as web
        import psutil
        import numpy as np
        import onnxruntime as ort
        import rapidocr_onnxruntime as rapid
        import pygame
        import edge_tts
        import uiautomator2
        runpy.run_path(str(APP / "test.py"), run_name="reader_check")
        runpy.run_path(str(APP / "playback/playback_runner.py"), run_name="player_check")
        if not resources.files(uiautomator2).joinpath("assets/u2.jar").is_file():
            raise RuntimeError("缺少设备服务文件")
        if "累计变化" not in web.PAGE or web.BASE_DIR != Path.cwd() or not pygame.mixer:
            raise RuntimeError("应用文件或数据路径异常")
        if not psutil.Process().is_running() or not sqlite3.sqlite_version:
            raise RuntimeError("进程管理或 SQLite 不可用")
        model = next((Path(rapid.__file__).parent / "models").glob("*det*.onnx"))
        sess = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        sess.run(None, {sess.get_inputs()[0].name: np.zeros((1, 3, 64, 64), dtype=np.float32)})
        for variable, option in (("ADB", "version"), ("LINGO_SCRCPY", "--version")):
            subprocess.run([os.environ[variable], option], check=True, capture_output=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        print("自检通过：网页、读课、播放、语音模块、SQLite、OCR 推理、ADB 和 scrcpy。")


def begin_shutdown(web, wait=False):
    """Only acknowledge a switch when the scheduler and all workers are idle."""
    with contextlib.ExitStack() as stack:
        for lock in (web.SCHEDULE_LOCK, web.START_LOCK, web.CAST_LOCK, web.CONF_LOCK):
            if not lock.acquire(blocking=wait):
                return False
            stack.callback(lock.release)
        if web.lingo_processes():
            return False
        web.DRAINING.set()
        return True


def wait_for_idle(web, server):
    """Wait on the actual worker process handles or scheduler locks between attempts."""
    import psutil
    try:
        while not begin_shutdown(web, wait=True):
            jobs = []
            for row in web.lingo_processes():
                try:
                    jobs.append(psutil.Process(int(row["pid"])))
                except psutil.NoSuchProcess:
                    pass
            if jobs:
                psutil.wait_procs(jobs)
        server.shutdown()
    except Exception as exc:
        web.log("未能确认任务状态：" + type(exc).__name__)
        print("@ls:deferred", flush=True)


def update_message(state):
    """Keep the tray's full timestamps in the API, but shorten the visible status."""
    text = state["message"]
    if state.get("busy"):
        return text
    # The first 12-hour launcher already appends a policy and timestamp.
    stamp = state.get("next_check")
    if stamp and text.endswith(stamp):
        text = text.partition(" · ")[0]
    if text == "后台已就绪" and state.get("latest") and state.get("available") is False:
        text = "已是最新版本"
    if not state.get("automatic") or not stamp:
        return text
    text = {
        "上次检查未完成，继续使用当前版本": "检查未完成",
        "检查更新失败，继续使用当前版本": "检查失败",
        "更新未完成，保留当前版本": "更新未完成",
    }.get(text, text)
    return f"{text} · 下次更新 {stamp[11:16]}"


def control(web, server):
    """The launcher owns the private pipes. No shutdown endpoint is exposed on HTTP."""
    print("@ls:ready", flush=True)
    for line in sys.stdin:
        if line.startswith("state "):
            state = json.loads(base64.b64decode(line[6:]))
            state["message"] = update_message(state)
            web.UPDATE_STATE = state
        elif line.strip() in ("stop", "switch"):
            switching = line.strip() == "switch"
            try:
                idle = begin_shutdown(web)
            except Exception:
                print("@ls:deferred" if switching else "@ls:busy", flush=True)
                continue
            if idle:
                server.shutdown()
                return
            print("@ls:busy", flush=True)
            if switching:
                threading.Thread(target=wait_for_idle, args=(web, server), daemon=True).start()
    # Parent gone. Leave any detached reader and all mirrors alone.
    server.shutdown()


def protected_handler(web, lan):
    class Handler(web.Handler):
        @property
        def proxy_settings(self):
            return {"lan": lan, "origins": HOST.get("origins", [])}

        def end_headers(self):
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        def origin(self, requested=None):
            host = self.headers.get("Host", "").lower()
            port = self.server.server_port
            peer = ipaddress.ip_address(self.client_address[0])
            if peer.is_loopback and host in (f"localhost:{port}", f"127.0.0.1:{port}"):
                return "http://" + host
            if lan and peer.is_private:
                # Some HTTPS proxies forward $host (without the external port).
                # When ports share a name, match writes to the exact browser origin.
                for origin in HOST.get("origins", []):
                    parts = urlsplit(origin)
                    if parts.scheme != "https" or not parts.hostname or (requested and origin != requested):
                        continue
                    if host in (parts.hostname, parts.netloc.lower()) or (
                            ":" not in parts.netloc and host == parts.hostname + ":443"):
                        return origin
                try:
                    addr, _, value = host.partition(":")
                    if value == str(port) and ipaddress.IPv4Address(addr).is_private:
                        return "http://" + host
                except ValueError:
                    pass
            return None

        def do_GET(self):
            if not self.origin():
                return self.send_error(403)
            super().do_GET()

        def do_POST(self):
            origin = self.origin(self.headers.get("Origin"))
            if (not origin or self.headers.get("Origin") != origin
                    or self.headers.get_content_type() != "application/json"):
                return self.send_error(403)
            size = self.headers.get("Content-Length", "")
            if not size.isdecimal() or len(size) > 5 or not 0 < int(size) <= 65536:
                return self.send_error(413)
            if web.DRAINING.is_set():
                return self._json({"ok": False, "error": "正在切换版本"})
            if self.path == "/api/proxy":
                body = self._read_body()
                try:
                    with web.CONF_LOCK:
                        if web.DRAINING.is_set():
                            raise ValueError("正在切换版本，请稍后重试")
                        change_proxy(body, origin)
                        result = {"ok": True, "proxy": self.proxy_settings}
                except (OSError, json.JSONDecodeError, UnicodeError):
                    result = {"ok": False, "error": "保存失败，请检查本机 host.json 格式和写入权限"}
                except ValueError as exc:
                    result = {"ok": False, "error": str(exc)}
                return self._json(result)
            if self.path == "/api/updates":
                body = self._read_body()
                action = body.get("action") if isinstance(body, dict) else None
                if not web.UPDATE_STATE or action not in ("check", "apply", "rollback"):
                    return self._json({"ok": False, "error": "此操作需要新版托盘程序"})
                if web.UPDATE_STATE["busy"]:
                    return self._json({"ok": False, "error": "更新任务正在进行中"})
                if action == "rollback" and not ipaddress.ip_address(self.client_address[0]).is_loopback:
                    return self._json({"ok": False, "error": "请在本机回退版本"})
                print("@ls:" + action, flush=True)
                return self._json({"ok": True})
            super().do_POST()
    return Handler


def main():
    if "--self-test" in sys.argv:
        self_test()
        return
    if HOST_FILE.is_file():
        HOST.update(json.loads(HOST_FILE.read_bytes()))
    configure(Path.cwd(), HOST)
    import web_admin as web
    lan = "--lan" in sys.argv or HOST.get("lan") is True
    bind = "0.0.0.0" if lan else "127.0.0.1"
    try:
        server = web.ThreadingHTTPServer((bind, web.PORT), protected_handler(web, lan))
    except OSError:
        raise SystemExit(f"无法监听端口 {web.PORT}。请关闭已有后台或设置 LINGO_WEB_PORT。")
    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"工作台：{url}", flush=True)
        if lan:
            print("已开放局域网控制，限可信网络使用。", flush=True)
        for target in (web.daily_scheduler_loop, web.warm_device_models):
            threading.Thread(target=target, daemon=True).start()
        if "--tray" in sys.argv:
            threading.Thread(target=control, args=(web, server), daemon=True).start()
        elif "--no-browser" not in sys.argv:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    if web.DRAINING.is_set():
        raise SystemExit(42)


if __name__ == "__main__":
    main()
