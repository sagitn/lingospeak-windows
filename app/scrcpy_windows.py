"""Manage only visible LingoSpeak scrcpy windows in this Windows desktop session."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import subprocess
import time

PREFIX = "LingoSpeak投屏"
# Some older launches via the Scoop shim decoded the UTF-8 title using the Windows code page.
LEGACY_TITLES = {PREFIX, PREFIX.encode("utf-8").decode("gbk")}


def process_serials(output):
    # Both a Scoop shim and its child may be listed. Only the child owns a window.
    serials = {}
    command = ""
    for line in output.splitlines():
        if line.startswith("CommandLine="):
            command = line[12:]
        elif line.startswith("ProcessId=") and line[10:].isdigit():
            match = re.search(r'(?:^|\s)-s\s+(?:"([^"]+)"|(\S+))', command)
            if match and "--window-title=LingoSpeak" in command:
                serials[int(line[10:])] = match[1] or match[2]
            command = ""
    return serials


def visible_windows():
    user = ctypes.windll.user32
    windows = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(handle, _):
        hwnd = wintypes.HWND(handle)
        if user.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            user.GetWindowTextW(hwnd, title, len(title))
            if title.value in LEGACY_TITLES or title.value.startswith((PREFIX + " · ", "LingoSpeak - ")):
                window_class = ctypes.create_unicode_buffer(64)
                user.GetClassNameW(hwnd, window_class, len(window_class))
                if not window_class.value.startswith("SDL"):
                    return True
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                windows[pid.value] = (handle, title.value)
        return True

    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError()
    return windows


def sessions(aliases, run_cmd):
    if os.name != "nt":
        return []
    windows = visible_windows()
    if not windows:
        return []
    if os.environ.get("LINGO_SCRCPY"):
        from desktop import mirrors
        serials = mirrors(windows)
    else:
        out = run_cmd(["wmic", "process", "where", "name='scrcpy.exe'",
                       "get", "ProcessId,CommandLine", "/format:list"], 10)
        serials = process_serials(out)
    result = []
    for pid, (handle, title) in sorted(windows.items()):
        serial = serials.get(pid)
        if not serial:
            raise RuntimeError("未能确认投屏窗口对应的设备，请刷新后重试")
        tag = re.search(r" \[([A-Za-z0-9_-]+)\]$", title)
        identity = tag[1] if tag else aliases.get(serial, serial)
        result.append(dict(handle=handle, pid=pid, serial=serial, identity=identity))
    return result


def start(serial, identity, label, folder):
    scoop = Path.home() / "scoop"
    exe = Path(os.environ.get("LINGO_SCRCPY", scoop / "apps/scrcpy/current/scrcpy.exe"))
    if not exe.is_file():
        raise RuntimeError("未找到 scrcpy，请检查程序文件")
    title = f"LingoSpeak - [{identity}]"
    # The login task may hold an exclusive redirect on the old shared output file.
    log_path = folder / "logs" / f"scrcpy.{identity}.out.log"
    with log_path.open("ab") as log:
        proc = subprocess.Popen(
            [str(exe), "-s", serial, "--turn-screen-off", "--keep-active",
             "--max-size=1280", "--window-title=" + title],
            cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        window = visible_windows().get(proc.pid)
        if window and window[1] == title:
            ctypes.windll.user32.SetWindowTextW(wintypes.HWND(window[0]), f"{PREFIX} · {label} [{identity}]")
            return
        try:
            proc.wait(timeout=.2)
            break
        except subprocess.TimeoutExpired:
            continue
    if proc.poll() is None:
        proc.terminate()
    raise RuntimeError(f"未能打开投屏窗口，请查看 logs/{log_path.name}")


def close(session):
    # WM_CLOSE leaves other mirrors, audio capture processes and the ADB server alone.
    pid, hwnd = session["pid"], session["handle"]
    if visible_windows().get(pid, (None,))[0] != hwnd:
        return
    user = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    if not user.PostMessageW(handle, 0x0010, 0, 0):
        raise ctypes.WinError()
    # Wait for this particular window, not the launcher or a different device.
    deadline = time.monotonic() + 3
    while user.IsWindow(handle) and time.monotonic() < deadline:
        time.sleep(.05)
    if user.IsWindow(handle):
        raise RuntimeError("窗口未响应关闭请求，请重试")


def layout(work, sizes):
    """Fit client aspect ratios plus each window's borders inside the work area."""
    left, top, right, bottom = work
    gap = 8
    rows = (len(sizes) + 3) // 4
    for line in range(rows):
        items = sizes[line * 4:line * 4 + 4]
        width = right - left - gap * (len(items) + 1)
        height = (bottom - top - gap * (rows + 1)) // rows
        room = width - sum(dw for _, dw, _ in items)
        h = int(min(height - max(dh for _, _, dh in items),
                    room / sum(ratio for ratio, _, _ in items)))
        if h < 1:
            raise RuntimeError("桌面空间不足")
        x = left + gap + (room - sum(int(h * ratio) for ratio, _, _ in items)) // 2
        y = top + gap + (height + gap) * line
        for ratio, dw, dh in items:
            w = int(h * ratio) + dw
            yield x, y, w, h + dh
            x += w + gap


def arrange(active):
    user = ctypes.windll.user32
    work = wintypes.RECT()
    if not user.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
        raise ctypes.WinError()
    handles, sizes = [], []
    for session in active:
        handle = wintypes.HWND(session["handle"])
        if user.IsIconic(handle) or user.IsZoomed(handle):
            user.ShowWindow(handle, 9)  # SW_RESTORE
        frame, client = wintypes.RECT(), wintypes.RECT()
        if not (user.GetWindowRect(handle, ctypes.byref(frame)) and
                user.GetClientRect(handle, ctypes.byref(client)) and client.right and client.bottom):
            raise RuntimeError("投屏窗口已变化，请刷新后重试")
        sizes.append((client.right / client.bottom, frame.right - frame.left - client.right,
                      frame.bottom - frame.top - client.bottom))
        handles.append(handle)
    positions = layout((work.left, work.top, work.right, work.bottom), sizes)
    for handle, rect in zip(handles, positions):
        # HWND_TOP alone can leave the older mirror behind the browser. Raise it
        # briefly, then restore the normal band without taking keyboard focus.
        pinned = user.GetWindowLongW(handle, -20) & 8  # WS_EX_TOPMOST
        if not user.SetWindowPos(handle, wintypes.HWND(-1), *rect, 0x0050):
            raise ctypes.WinError()
        if not pinned and not user.SetWindowPos(handle, wintypes.HWND(-2), 0, 0, 0, 0, 0x0013):
            raise ctypes.WinError()


def label_windows(active, remarks):
    user = ctypes.windll.user32
    live = visible_windows()
    for w in active:
        handle, title = live.get(w["pid"], (None, ""))
        identity = w["identity"]
        if handle != w["handle"] or not re.fullmatch(r"[A-Za-z0-9_-]+", identity):
            continue
        name = remarks.get(identity)
        if not name and title not in LEGACY_TITLES:
            continue
        label = f"{PREFIX} · {name or identity} [{identity}]"
        if title != label:
            user.SetWindowTextW(wintypes.HWND(handle), label)
