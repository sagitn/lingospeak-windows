"""Entry point for the Windows bundle. All mutable state belongs to the data directory."""
import contextlib
import ipaddress
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import webbrowser

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))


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
            if not Path(proc.exe()).is_relative_to(versions.parent / "runtime"):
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
            if exe.name.lower() != "scrcpy.exe" or not exe.is_relative_to(runtime):
                continue
            args = proc.cmdline()
            if any(a.startswith("--window-title=LingoSpeak - [") for a in args):
                found[pid] = args[args.index("-s") + 1]
        except (psutil.Error, ValueError, IndexError):
            continue
    return found


def configure(folder):
    os.environ["LINGO_DATA_DIR"] = str(folder)
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    tools = Path(sys.executable).parent.parent / "tools"
    os.environ["PATH"] = os.pathsep.join([str(tools), str(Path(sys.executable).parent), os.environ["PATH"]])
    os.environ["ADBUTILS_ADB_PATH"] = os.environ["ADB"] = str(tools / "adb.exe")
    os.environ["LINGO_SCRCPY"] = str(tools / "scrcpy.exe")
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
            subprocess.run([os.environ[variable], option], check=True, capture_output=True, timeout=15)
        print("自检通过：网页、读课、播放、语音模块、SQLite、OCR 推理、ADB 和 scrcpy。")


def protected_handler(web, lan):
    class Handler(web.Handler):
        def end_headers(self):
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        def allowed(self):
            host = self.headers.get("Host", "")
            port = self.server.server_port
            if host in (f"localhost:{port}", f"127.0.0.1:{port}"):
                return True
            if lan:
                try:
                    addr, _, value = host.partition(":")
                    return (value == str(port) and ipaddress.IPv4Address(addr).is_private
                            and ipaddress.ip_address(self.client_address[0]).is_private)
                except ValueError:
                    pass
            return False

        def do_GET(self):
            if not self.allowed():
                return self.send_error(403)
            super().do_GET()

        def do_POST(self):
            if (not self.allowed() or self.headers.get("Origin") != "http://" + self.headers.get("Host", "")
                    or self.headers.get_content_type() != "application/json"):
                return self.send_error(403)
            if not 0 < int(self.headers.get("Content-Length", 0)) <= 65536:
                return self.send_error(413)
            super().do_POST()
    return Handler


def main():
    if "--self-test" in sys.argv:
        self_test()
        return
    configure(Path.cwd())
    import web_admin as web
    lan = "--lan" in sys.argv
    bind = "0.0.0.0" if lan else "127.0.0.1"
    try:
        server = web.ThreadingHTTPServer((bind, web.PORT), protected_handler(web, lan))
    except OSError:
        raise SystemExit(f"无法监听端口 {web.PORT}。请关闭已有后台或设置 LINGO_WEB_PORT。")
    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"工作台：{url}  请保持此窗口开启。", flush=True)
        if lan:
            print("已开放局域网控制，限可信网络使用。", flush=True)
        for target in (web.daily_scheduler_loop, web.warm_device_models):
            threading.Thread(target=target, daemon=True).start()
        if "--no-browser" not in sys.argv:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
