import argparse
import os
import sys
import json
import http.client
import re
import time
import itertools
import datetime
import traceback
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import uiautomator2 as u2

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from course_intro import recover_intro
import course_ui
import wireless
from course_ui import workbench_entry
from run_ledger import RunLedger

WEWORK = 'com.tencent.wework'
_OCR = {'engine': None, 'unavailable': False}
CHECK = .1
NAV_IDS = ('nae', 'nbf')


def _ensure_nvidia_path():
    # onnxruntime-gpu: pip CUDA DLL dirs must be on PATH before first import.
    try:
        import glob
        import site
        for sp in site.getsitepackages():
            for path in glob.glob(str(Path(sp) / 'nvidia' / '*' / 'bin')):
                if path not in os.environ.get('PATH', '').split(os.pathsep):
                    os.environ['PATH'] = path + os.pathsep + os.environ['PATH']
    except Exception:
        pass


def ocr_engine():
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR(det_use_dml=True, cls_use_dml=True, rec_use_dml=True)
    except ImportError:
        pass
    _ensure_nvidia_path()
    from rapidocr import RapidOCR
    eng = RapidOCR(params={"Det.use_cuda": True, "Cls.use_cuda": True, "Rec.use_cuda": True})

    def _call(img, _e=eng):
        result = _e(img)
        if hasattr(result, 'txts'):
            boxes = result.boxes if result.boxes is not None else []
            txts = result.txts if result.txts is not None else []
            scores = result.scores if result.scores is not None else []
            return [(list(b), text, float(s)) for b, text, s in zip(boxes, txts, scores)], None
        return result

    return _call


def screen_wh(d):
    # input tap uses each page's own coordinate space; window_size() lies here.
    wh = None
    try:
        values = re.findall(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', d.dump_hierarchy())
        if values:
            w = max(int(b[2]) for b in values)
            h = max(int(b[3]) for b in values)
            if w > 0 and h > 0:
                wh = (w, h)
    except Exception:
        pass
    if wh is None:
        raise RuntimeError("无法读取当前屏幕尺寸")
    return wh


def png_size(path):
    try:
        with open(path, 'rb') as f:
            head = f.read(24)
        if head[:8] == b'\x89PNG\r\n\x1a\n':
            from struct import unpack
            return unpack('>II', head[16:24])
    except Exception:
        pass
    return None


def bounds(node):
    values = [int(x) for x in re.findall(r'-?\d+', node.get('bounds', ''))]
    if len(values) != 4 or values[2] <= values[0] or values[3] <= values[1]:
        raise RuntimeError('Invalid current node bounds')
    return values


def by_id(root, name):
    return next((n for n in root.iter('node') if n.get('resource-id') == name), None)


def text(root, name):
    node = by_id(root, name)
    return (node.get('text') or node.get('content-desc') or '').strip() if node is not None else ''


def visible_nodes(root):
    return (n for n in root.iter('node') if n.get('package') == WEWORK
            and n.get('visible-to-user') != 'false')


def nav_bar(root):
    return next((n for n in visible_nodes(root)
                 if n.get('resource-id', '').split('/')[-1] in NAV_IDS), None)


def workbench_tab(root):
    nav = nav_bar(root)
    if nav is not None:
        tabs = [n for n in nav if n.get('clickable') == 'true' and n.get('visible-to-user') != 'false']
        for tab in tabs:
            if any('工作台' in (n.get('content-desc'), n.get('text')) for n in tab.iter('node')):
                return tab
        # HyperOS omits the labels from u2. Only use the verified four-tab layouts.
        if len(tabs) == 4 and (nav.get('resource-id') == WEWORK + ':id/nae' or
                              all(by_id(t, WEWORK + ':id/lx5') is not None for t in tabs)):
            return tabs[2]
    for attr in ('content-desc', 'text'):
        labels = [n for n in visible_nodes(root) if n.get(attr) == '工作台']
        if labels:
            return max(labels, key=lambda n: bounds(n)[1])
    return None


def mini_visible(root):
    if any(by_id(root, name) is not None for name in
           ('headerXp', 'appRoot', 'courseList', 'courseTitle', 'profileWecomUserid')):
        return True
    return any(n.get('resource-id', '').endswith(('/n5i', '/o7y')) and
               (n.get('text') or n.get('content-desc') or '').lower().startswith('lingospeak!')
               and (n.get('clickable') == 'true' or nav_bar(root) is None)
               for n in visible_nodes(root))


def web_visible(root):
    return mini_visible(root) or any(n.get('resource-id', '').endswith(('/oe9', '/qa8'))
                                     for n in visible_nodes(root))


def read_xp(root):
    return course_ui.header_xp(root)


def profile_sample(root, previous):
    uid, points = course_ui.user_id(root), read_xp(root)
    if not uid or points is None or (not points and previous):
        return None
    return uid, points


def usable(node):
    if node is None or node.get('enabled') == 'false' or node.get('visible-to-user') == 'false':
        return False
    try:
        bounds(node)
    except RuntimeError:
        return False
    return True


def course_intro_button(page):
    def visible(node):
        return (node.get('package') == WEWORK and node.get('visible-to-user') != 'false'
                and node.get('enabled') != 'false')

    for container in page.iter():
        apps = [n for n in container if n.get('resource-id') == 'appRoot' and visible(n)]
        if not apps:
            continue
        panels = [n for n in container if n not in apps and visible(n)]
        if not panels:
            return None
        if len(apps) == len(panels) == 1:
            panel = panels[0]
            button = course_ui.dismiss_button(panel, {n for n in panel.iter('node') if visible(n)})
            if button is not None:
                left, top, right, bottom = bounds(panel)
                x1, y1, x2, y2 = bounds(button)
                if left <= x1 < x2 <= right and top <= y1 < y2 <= bottom:
                    return button
        raise RuntimeError('发现未知课程弹窗，不自动确认')
    return None


def compact_course(card):
    row = course_ui.course(card) if not len(card) else None
    return row[:3] if row else None


def courses(root):
    listing = by_id(root, 'courseList')
    found = []
    if listing is None:
        return found
    for card in listing:
        row = course_ui.course(card)
        if row:
            found.append(row[:3])
    return found


def course_view(root):
    parents = {child: parent for parent in root.iter() for child in parent}
    listings = [n for n in root.iter('node') if n.get('resource-id') == 'courseList']
    if len(listings) != 1:
        return None, []
    listing = listings[0]
    region = bounds(listing)
    ancestor = listing
    while ancestor is not None:
        if ancestor.get('visible-to-user') == 'false' or ancestor.get('enabled') == 'false':
            return None, []
        if ancestor.tag == 'node':
            box = bounds(ancestor)
            region = [max(region[0], box[0]), max(region[1], box[1]),
                      min(region[2], box[2]), min(region[3], box[3])]
        ancestor = parents.get(ancestor)
    header = by_id(root, 'headerXp')
    if header is not None:
        region[1] = max(region[1], bounds(header)[3])
    for n in root.iter('node'):
        if '练习' in (n.get('content-desc'), n.get('text')) and n.get('visible-to-user') != 'false':
            region[3] = min(region[3], bounds(n)[1])
    rows = []
    for title, count, button in courses(root):
        if button.get('visible-to-user') == 'false':
            continue
        node = button
        valid = True
        try:
            box = bounds(button)
        except RuntimeError:
            continue  # Some WebViews keep zero-height offscreen buttons in the tree.
        while node is not None:
            if node.get('visible-to-user') == 'false' or node.get('enabled') == 'false':
                valid = False
            if node.tag == 'node':
                outer = bounds(node)
                valid &= outer[0] <= box[0] < box[2] <= outer[2] and outer[1] <= box[1] < box[3] <= outer[3]
            node = parents.get(node)
        if (valid and region[0] <= box[0] < box[2] <= region[2]
                and region[1] <= box[1] < box[3] <= region[3]):
            rows.append((title, count, button))
    return region, rows


def entry_target(root, title):
    matches = [button for name, _, button in course_view(root)[1] if name == title]
    return matches[0] if len(matches) == 1 else None


def format_event(e):
    kind = e['kind']
    if kind in ('start', 'resume'):
        message = f"🚀 {'继续' if kind == 'resume' else '开始'}刷分 | 账号 {e['userid']} | 设备 {e['serial']} | 经验 {e['xp']}"
        if 'timing_ms' in e:
            play, next_delay, entry = e['timing_ms']
            message += f" | 播放后 {play} ms，翻题后 {next_delay} ms，入章 {entry} ms"
    elif kind == 'stop':
        message = f"🏁 刷分停止 | {e['reason']}"
    elif kind == 'inventory':
        message = f"📚 课程清单：{len(e['chapters'])} 章，共 {e['questions']} 句"
    elif kind == 'chapter_start':
        message = f"📖 第 {e['round']} 轮 · 章节 {e['index']}/{e['chapters']} | {e['chapter']} | {e['count']} 句"
    elif kind == 'chapter_enter':
        message = f"➡️ 进入章节（第 {e['attempt']} 次，点击{e['target']}）| {e['chapter']}"
    elif kind == 'navigation_retry':
        message = f"⚠️ 导航重试 | {e.get('chapter', '')} | {e.get('reason', str(e.get('current', '')) + ' → ' + str(e.get('target', '')))}"
    elif kind == 'play':
        change = f"+{e['gained']}" if e['gained'] > 0 else ('暂未增加' if e['gained'] == 0 else str(e['gained']))
        message = (f"🔊 第 {e['round']} 轮 · {e['question']}/{e['count']} | {e['sentence']}"
                   f" | 经验 {e.get('last_observed', e['xp_before'])} → {e['xp_after']} | {change} | {e['elapsed']:.1f}s")
    elif kind == 'chapter_done':
        message = f"✅ 第 {e['round']} 轮 · 章节完成 | {e['chapter']}"
    elif kind == 'round_done':
        message = f"🏁 第 {e['round']} 轮完成 | 播放 {e['plays']} 句 | 经验 {e['xp_before']} → {e['xp_after']}（{e['xp_after']-e['xp_before']:+d}）"
    elif kind == 'complete':
        message = f"🏅 刷分完成 | 共 {e['rounds']} 轮 | 最终经验 {e['xp']}"
    elif kind == 'recovery':
        message = f"♻️ 恢复小程序 | {e['reason']}"
    elif kind == 'error':
        message = f"🛑 刷分中止 | {e['error']}"
    else:
        message = kind + ' | ' + str({k: v for k, v in e.items() if k not in ('time', 'kind')})
    return f"[{e['time']}] {message}"


class PlaybackStopped(Exception):
    pass


def schedule_due(conf, started, now):
    if not conf.get('daily_enabled'):
        return False
    hour, minute = map(int, (conf.get('daily_time') or '07:30').split(':'))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due < started:
        due += datetime.timedelta(days=1)
    return now >= due - datetime.timedelta(seconds=30)


class StartupError(RuntimeError):
    pass


def parse_keyguard_state(policy):
    section = policy.split("KeyguardServiceDelegate", 1)[-1]
    showing = re.search(r"(?m)^\s*(?:showing|mIsShowing)=(true|false)\b", section)
    secure = re.search(r"(?m)^\s*secure=(true|false)\b", section)
    return (showing.group(1) == "true" if showing else None,
            secure.group(1) == "true" if secure else None)


def lockscreen_swipe(xml):
    root = ET.fromstring(xml)
    nodes = [n for n in root.iter("node")
             if n.get("package") == "com.android.systemui"]
    for resource in ("keyguard_slider_layout", "notification_panel",
                     "keyguard_bottom_area", "legacy_window_root"):
        for node in nodes:
            if not node.get("resource-id", "").endswith("/" + resource):
                continue
            match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            if not match:
                continue
            left, top, right, bottom = map(int, match.groups())
            if right <= left or bottom <= top:
                continue
            x = (left + right) // 2
            return x, int(top + (bottom - top) * .8), x, int(top + (bottom - top) * .25)
    return None


def ensure_unlocked(d, log=print):
    d.shell("input keyevent KEYCODE_WAKEUP")
    def state():
        return parse_keyguard_state(d.shell("dumpsys window policy").output or "")
    def wait_unlocked(seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            showing, secure = state()
            if showing is False:
                return True
            if secure is True:
                raise StartupError("设备存在密码锁，请手动解锁；停止自动导航")
        return False
    showing, secure = state()
    if showing is False:
        return
    if secure is True:
        raise StartupError("设备存在密码锁，请手动解锁；停止自动导航")
    if showing is not True or secure is not False:
        raise StartupError("无法确认无密码锁屏状态，停止自动导航")
    log("🔓 检测到无密码锁屏，尝试解锁")
    try:
        d.shell("wm dismiss-keyguard")
    except Exception as e:
        log(f"⚠️ 系统解锁命令失败，尝试界面上滑: {e}")
    if wait_unlocked(3):
        log("✅ 锁屏已解除（系统状态验证）")
        return
    for _ in range(2):
        showing, secure = state()
        if showing is False:
            return
        if showing is not True or secure is not False:
            raise StartupError("锁屏状态变化，请手动解锁")
        points = lockscreen_swipe(d.dump_hierarchy())
        if points is None:
            raise StartupError("当前锁屏没有可确认的滑动区域，请手动上滑")
        d.shell("input swipe " + " ".join(map(str, points)) + " 500")
        if wait_unlocked(3):
            log("✅ 锁屏已解除（实时界面上滑并验证）")
            return
    raise StartupError("上滑后仍处于锁屏，请手动解锁；停止重启循环")



class ChapterEntryTimeout(RuntimeError):
    pass


class NavigationError(RuntimeError):
    """The verified lesson is unavailable. Reopen and seek the next unplayed position."""


class Runner:
    def __init__(self, args):
        self.args = args
        self.ledger = None
        self.initial_xp = None
        self.stop_reason = None
        self.last_ledger_xp = None
        self.userid = None
        self.pending_plays = self.failures = 0
        self.reopened_at_end = False
        output_base = Path(os.environ["LINGO_DATA_DIR"]) / "playback" if os.environ.get("LINGO_DATA_DIR") else BASE
        self.output = output_base / args.output
        self.output.mkdir(exist_ok=True)
        self.events = self.output / 'events.jsonl'
        self.d = self.connect()

    def connect(self):
        def delay(seconds, reason):
            self.emit('recovery', reason=f'{reason}，{seconds} 秒后重试')
            for _ in range(seconds):
                if (self.output / 'STOP').exists():
                    self.stop_reason = '用户停止（设备未连接）'
                    raise PlaybackStopped()
                if hasattr(self, 'started_at'):
                    self.check_stop()
                time.sleep(1)

        return wireless.recover(lambda: wireless.worker_device(u2, self.args.serial), delay)

    def dump(self):
        if hasattr(self, "started_at"):
            self.check_stop()
        if (self.output / 'STOP').exists():
            self.stop_reason = '用户停止（结束经验未确认）'
            raise PlaybackStopped()
        for attempt in range(3):
            try:
                xml = self.d.dump_hierarchy()
                break
            except (http.client.RemoteDisconnected, ConnectionError, OSError):
                if attempt == 2:
                    raise
                time.sleep(1)
                self.d = self.connect()
        (self.output / 'latest.xml').write_text(xml, encoding='utf-8')
        return ET.fromstring(xml)

    def emit(self, kind, **fields):
        event = {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'kind': kind, **fields}
        line = json.dumps(event, ensure_ascii=False)
        with self.events.open('a', encoding='utf-8') as f:
            f.write(line + '\n')
        print(format_event(event), flush=True)

    def click_node(self, node):
        x1, y1, x2, y2 = bounds(node)
        # Match the reading runner: instrumentation taps can be ignored by this WebView.
        result = self.d.shell(f"input tap {(x1+x2)//2} {(y1+y2)//2}")
        if result.exit_code != 0:
            raise RuntimeError('ADB 点击失败：' + result.output)

    def entry_popup(self, title, fallback=False):
        root = self.dump()
        button = course_intro_button(root)
        if button is not None:
            if text(root, 'courseTitle') != title:
                raise RuntimeError('课程介绍与目标章节不符，停止播放')
            for attempt in range(2):
                if attempt:
                    self.emit('recovery', reason=f'同章课程介绍仍在，重新定位后补点一次：{title}')
                self.click_node(button)
                for _ in range(5):
                    time.sleep(.3)
                    root = self.dump()
                    button = None
                    if text(root, 'courseTitle') != title or by_id(root, 'appRoot') is None:
                        continue
                    button = course_intro_button(root)
                    if button is None:
                        self.emit('recovery', reason=f'已确认课程介绍关闭：{title}')
                        return True
                if button is None:
                    break
            raise RuntimeError('未确认课程介绍关闭，停止播放')
        if fallback:
            def engine():
                if _OCR['engine'] is None:
                    _OCR['engine'] = ocr_engine()
                return _OCR['engine']
            return recover_intro(self.d, root, title, engine,
                                 lambda msg: self.emit('recovery', reason=msg))
        return False

    def click_id(self, name, wait=4.0, chapter=''):
        end = time.monotonic() + wait
        while True:
            root = self.dump()
            node = by_id(root, name)
            if node is not None and node.get('enabled') != 'false':
                break
            if time.monotonic() >= end:
                if node is None:
                    raise RuntimeError('Missing control: ' + name)
                # WebView lags in re-enabling nav buttons after playback; a tap
                # still fires the JS handler, so force it instead of aborting.
                self.emit('navigation_retry', chapter=chapter,
                          reason=f'{name} 仍禁用，超时后强制点击')
                break
            time.sleep(CHECK)
        self.click_node(node)

    def tab(self, label):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            root = self.dump()
            app = by_id(root, 'appRoot')
            if app is None:
                app = root
            for attr in ('content-desc', 'text'):
                node = next((n for n in app.iter('node') if n.get(attr) == label and usable(n)), None)
                if node is not None:
                    self.click_node(node)
                    time.sleep(.3)
                    return
            time.sleep(CHECK)
        raise NavigationError('找不到小程序标签：' + label)

    def wait(self, predicate, timeout=12):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            root = self.dump()
            if predicate(root):
                return root
            time.sleep(CHECK)
        raise NavigationError('UI transition timed out')

    def list_page(self):
        if by_id(root := self.dump(), 'courseList') is not None:
            return root
        for attempt in range(3):
            self.tab('练习')
            try:
                return self.wait(lambda r: by_id(r, 'courseList') is not None, timeout=5)
            except NavigationError:
                if attempt == 2:
                    raise

    def scroll(self, direction):
        root = self.dump()
        node = by_id(root, 'courseList')
        if node is None:
            raise NavigationError('课程列表已消失')
        region, _ = course_view(root)
        if region is None:
            raise NavigationError('无法确定课程列表可见区域')
        x1, y1, x2, y2 = region
        height = y2-y1
        start, end = y1+height*.72, y1+height*.30
        if direction == 'down':
            start, end = end, start
        self.d.swipe((x1+x2)//2, int(start), (x1+x2)//2, int(end), duration=.4)
        time.sleep(.6)

    def inventory(self):
        self.list_page()
        seen, previous, stable = {}, None, 0
        scan = course_ui.RatingScan(getattr(self, 'userid', None))
        for _ in range(30):
            root = self.dump()
            visible = course_view(root)[1]
            scan.add(root)
            for title, count, _ in visible:
                seen[title] = count
            signature = [(t, c, n.get('bounds')) for t, c, n in visible]
            stable = stable+1 if signature == previous else 0
            if visible and stable >= 2:
                scan.save(getattr(self, 'ledger', None), print)
                break
            previous = signature
            self.scroll('up')
        else:
            raise RuntimeError('课程列表滚动 30 次仍未确认到底' if seen else '未识别到可点击的课程，请检查练习页布局')
        if not seen:
            raise RuntimeError('Empty course inventory')
        return list(seen.items())

    def reopen_mini_program(self, reason, title='', target=None):
        if self.failures >= 3:
            raise StartupError('连续重进 3 次经验仍无进展，停止刷分：' + reason)
        self.failures += 1
        self.pending_plays = 0
        where = f'，待续 {title} 第{target}句' if target else '，继续下一章'
        self.emit('recovery', reason=f'{reason}，重进 {self.failures}/3{where}')
        self.prepare_device()
        self.verify_profile()

    def find_chapter(self, title):
        root = self.list_page()
        if entry_target(root, title) is not None:
            return self.enter_visible(title)
        # Inventory leaves the list at the bottom; a newly opened session starts at the top.
        order = self.chapter_order
        visible = [order[name] for name, _, _ in course_view(root)[1] if name in order]
        backwards = visible and order[title] < min(visible)
        for direction in (('down', 'up') if backwards else ('up', 'down')):
            previous = None
            for _ in range(30):
                root = self.dump()
                rows = course_view(root)[1]
                if any(name == title for name, _, _ in rows):
                    return self.enter_visible(title)
                signature = [(t, n.get('bounds')) for t, _, n in rows]
                if signature == previous:
                    break
                previous = signature
                self.scroll(direction)
        raise ChapterEntryTimeout('找不到章节：' + title)

    def enter_visible(self, title):
        for attempt in range(1, 4):
            root = self.dump()
            if by_id(root, 'session') is not None and text(root, 'courseTitle') == title:
                return
            button = entry_target(root, title)
            time.sleep(.2)
            fresh = self.dump()
            current = entry_target(fresh, title)
            if button is None or current is None or bounds(button) != bounds(current):
                self.emit('navigation_retry', chapter=title, reason='章节位置尚未稳定，重新定位')
                continue
            root, button = fresh, current
            target = button
            compact = compact_course(button)
            if attempt > 1 and not compact:
                parents = {child: parent for parent in root.iter() for child in parent}
                titles = [n for n in parents[button].iter('node') if n.get('text') == title]
                if len(titles) != 1:
                    raise RuntimeError('章节标题不唯一，停止点击：' + title)
                target = titles[0]
            self.emit('chapter_enter', chapter=title, attempt=attempt,
                      target='课程卡片' if compact else ('开始按钮' if attempt == 1 else '课程标题'))
            self.click_node(target)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                root = self.dump()
                actual = text(root, 'courseTitle')
                if by_id(root, 'session') is not None and actual:
                    if actual != title:
                        self.emit('navigation_retry', chapter=title, reason=f'错入 {actual}，返回列表重新定位')
                        self.entry_popup(actual)
                        self.list_page()
                        break
                    return
                time.sleep(CHECK)
            self.emit('navigation_retry', chapter=title, reason='点击后仍未进入，重新读取界面定位')
        raise ChapterEntryTimeout('三次点击后仍未进入章节：' + title)

    def xp(self, root):
        if self.userid and course_ui.field(root, 'headerUserId') is not None:
            uid = course_ui.user_id(root)
            if not uid:
                raise NavigationError('账号尚未就绪')
            if self.userid != uid:
                raise StartupError('页面账号发生变化，停止刷分')
        points = read_xp(root)
        if points is None or (self.last_ledger_xp is not None and points < self.last_ledger_xp):
            raise NavigationError('经验值未就绪')
        # Never feed raw frames from a new session into the previous account's ledger.
        if self.ledger is not None and points != self.last_ledger_xp:
            self.ledger.observe(points)
            self.last_ledger_xp = points
            self.pending_plays = self.failures = 0
        return points

    def question(self, root):
        match = re.fullmatch(r'(\d+)/(\d+)', text(root, 'counter'))
        if not match or not 1 <= int(match[1]) <= int(match[2]):
            raise NavigationError('题号尚未就绪')
        return int(match[1]), int(match[2])

    def ready_lesson(self, title, count, target, entering):
        """Return only a fresh, verified play frame. Correct one position at a time."""
        if entering:
            self.find_chapter(title)
            self.entry_pending = not self.entry_popup(title)
        deadline = time.monotonic() + 38.5
        best, prior, attempts, retry_at = count + 1, None, 0, 0
        ready_since = missing_since = None
        while time.monotonic() < deadline:
            root = self.dump()
            now = time.monotonic()
            if by_id(root, 'headerXp') is None:
                if missing_since is None:
                    missing_since = now
                if now - missing_since >= 1.8:
                    raise NavigationError('播放中丢失小程序页面')
                ready_since = None
                time.sleep(CHECK)
                continue
            missing_since = None
            if course_intro_button(root) is not None:
                self.entry_popup(title)
                self.entry_pending = False
                ready_since = None
                continue
            if text(root, 'courseTitle') != title:
                raise NavigationError('章节变化，重新定位')
            try:
                q, total = self.question(root)
                self.check_stop(self.xp(root))
            except NavigationError:
                ready_since = None
                time.sleep(CHECK)
                continue
            if total != count:
                raise StartupError(f'章节题数变化：{title}，清单 {count}，实际 {total}')
            if q == target:
                play = by_id(root, 'btnPlayInline')
                if not usable(play):
                    ready_since = None
                    time.sleep(CHECK)
                    continue
                if ready_since is None:
                    ready_since = now
                remaining = ready_since + (self.args.entry_delay if entering else 0) - now
                if remaining > 0:
                    time.sleep(remaining)
                    continue
                return root
            ready_since = None
            if abs(target-q) < best:
                best = abs(target-q)
                deadline = now + 38.5
            if prior == q and now < retry_at:
                time.sleep(CHECK)
                continue
            if prior != q:
                attempts = 0
            elif attempts >= 3:
                raise NavigationError(f'翻题 3 次仍在第{q}句，目标第{target}句')
            else:
                self.emit('navigation_retry', chapter=title, current=q, target=target)
                if self.entry_pending:
                    self.entry_pending = False
                    self.entry_popup(title, fallback=True)
                    continue
            control = by_id(root, 'btnNext' if target > q else 'btnPrev')
            if not usable(control):
                time.sleep(CHECK)
                continue
            self.click_node(control)
            attempts += 1
            prior, retry_at = q, time.monotonic() + 1.5
            time.sleep(.6 if entering or attempts > 1 or abs(target-q) > 1 else self.next_delay)
        raise NavigationError(f'无法定位第{target}句')

    def refresh_timing(self, conf):
        timing = conf.get('playback_ms')
        if not isinstance(timing, dict):
            return
        values = [timing.get(name) for name in ('play', 'next', 'entry')]
        if not all(type(v) is int and 0 <= v <= 3000 for v in values):
            return
        self.args.play_delay, self.args.next_delay, self.args.entry_delay = (v / 1000 for v in values)

    def check_stop(self, xp=None):
        target = getattr(self.args, 'target_xp', None)
        if target is not None and xp is not None and self.initial_xp is not None and xp - self.initial_xp >= target:
            self.stop_reason = '目标经验已达标'
            self.emit('stop', gained=xp - self.initial_xp,
                      reason=f'本次新增 {xp - self.initial_xp} / {target}，当前经验 {xp}')
            raise PlaybackStopped()
        forever = getattr(self.args, 'forever', False)
        live = getattr(self.args, 'live_timing', False)
        if forever or live:
            try:
                conf = json.loads(Path(self.args.schedule_config).read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                if not forever:
                    return
                raise StartupError('无法读取定时配置，停止无限刷分以免占用读课设备') from exc
            if live:
                self.refresh_timing(conf)
            if forever and schedule_due(conf, self.started_at, datetime.datetime.now()):
                self.stop_reason = '定时读课让路（结束经验未确认）'
                self.emit('stop', reason='定时读课即将开始，提前30秒让出设备')
                raise PlaybackStopped()

    def restart_round(self):
        self.check_stop()
        self.pending_plays = 0
        # A fifth miss on the very last sentence already started a clean session.
        if not self.reopened_at_end:
            self.prepare_device()
            self.verify_profile()
        self.reopened_at_end = False
        self.emit('recovery', reason='新一轮：已退出重开并核对账号')

    def verify_profile(self):
        deadline = time.monotonic() + 38.5
        fallback_at = time.monotonic() + 2
        opened_profile = False
        sample = since = None
        while time.monotonic() < deadline:
            root = self.dump()
            if (not opened_profile and time.monotonic() >= fallback_at
                    and course_ui.field(root, 'headerUserId') is None
                    and course_ui.field(root, 'profileWecomUserid') is None):
                self.tab('我的')
                opened_profile = True
                continue
            value = profile_sample(root, self.last_ledger_xp)
            now = time.monotonic()
            if value != sample:
                sample, since = value, now
            if value is not None:
                uid, points = value
                changed = self.userid is not None and uid != self.userid
                settle = 4 if points == 0 else (2 if changed else .7)
                if now - since >= settle:
                    if changed:
                        raise StartupError('重开后账号发生变化，停止刷分')
                    if self.last_ledger_xp is None or points >= self.last_ledger_xp:
                        self.userid = uid
                        self.check_stop(self.xp(root))
                        self.emit('recovery', reason=f'账号校验通过，经验 {points}')
                        return points
            time.sleep(.2)
        raise StartupError('未读到稳定的账号和经验值，停止刷分')

    def wework_foreground(self):
        focus = self.d.shell('dumpsys window | grep mCurrentFocus').output
        return WEWORK in focus and 'wechatwork' not in focus.lower()

    def ocr_tap_bottom_tab(self, label):
        # HyperOS WeCom hides bottom-tab labels from the accessibility tree
        # OCR the screenshot and tap the label.
        if _OCR['unavailable']:
            return False
        try:
            if _OCR['engine'] is None:
                _OCR['engine'] = ocr_engine()
            png = str(self.output / 'nav_ocr.png')
            if not self.d.screenshot(png):
                return False
            result, _ = _OCR['engine'](png)
            size = png_size(png) or (0, 0)
            tw, th = screen_wh(self.d)
            sx = tw / size[0] if size[0] else 1.0
            sy = th / size[1] if size[1] else 1.0
            for box, found, conf in (result or []):
                if (found or '').strip() != label or conf < 0.5:
                    continue
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cy = (min(ys) + max(ys)) / 2
                if size[1] and cy < size[1] * 0.8:
                    continue
                x = (min(xs) + max(xs)) / 2 * sx
                if self.d.shell(f'input tap {int(x)} {int(cy * sy)}').exit_code != 0:
                    return False
                time.sleep(1)
                self.emit('recovery', reason=f'OCR 定位并点击底部「{label}」')
                return True
        except ImportError:
            _OCR['unavailable'] = True
            self.emit('recovery', reason='OCR 库不可用，跳过截图定位兜底')
        except Exception as exc:
            self.emit('recovery', reason=f'底部标签 OCR 失败: {exc}')
        return False

    def open_workbench(self):
        root = self.dump()
        if web_visible(root):
            return False
        if workbench_entry(root) is not None:
            return True
        tab = workbench_tab(root)
        if tab is not None:
            self.click_node(tab)
            time.sleep(.6)
            return True
        return self.ocr_tap_bottom_tab('工作台')

    def tap_mini_entry(self):
        deadline = time.monotonic() + 5
        expanded = False
        while time.monotonic() < deadline:
            root = self.dump()
            if web_visible(root):
                return False
            entry = workbench_entry(root)
            if entry is not None:
                self.click_node(entry)
                try:
                    self.wait(lambda r: by_id(r, 'headerXp') is not None, timeout=15)
                    return True
                except NavigationError:
                    return False
            more = [n for n in visible_nodes(root) if '更多' in (n.get('text'), n.get('content-desc'))]
            if not expanded and len(more) == 1 and any(
                    n.get('text') == '工作台' or n.get('resource-id', '').endswith('/mid1Txt')
                    for n in visible_nodes(root)):
                self.click_node(more[0])
                expanded = True
            time.sleep(CHECK)
        return False

    def exit_mini_program(self):
        deadline = time.monotonic() + 38.5
        outside = None
        attempts, retry_at = 0, 0
        while time.monotonic() < deadline:
            root = self.dump()
            now = time.monotonic()
            # A loading WebView can temporarily expose only the main window underneath.
            web = web_visible(root) or 'jswebactivity' in self.d.shell(
                'dumpsys window | grep mCurrentFocus').output.lower()
            if not web and (nav_bar(root) is not None or workbench_tab(root) is not None
                            or workbench_entry(root) is not None):
                if outside is None:
                    outside = now
                elif now - outside >= .7:
                    self.emit('recovery', reason=f'系统返回 {attempts} 次，已确认退出小程序')
                    return
            else:
                outside = None
            if web and now >= retry_at and self.wework_foreground():
                if attempts >= 6:
                    raise StartupError('系统返回 6 次仍未退出小程序，停止刷分')
                if attempts:
                    self.emit('navigation_retry', reason=f'返回键第 {attempts} 次未退出，再试')
                self.d.press('back')
                attempts += 1
                retry_at = now + 3
                time.sleep(.5)
            else:
                time.sleep(CHECK)
        raise StartupError('无法确认已退出小程序，停止刷分')

    def prepare_device(self):
        ensure_unlocked(self.d, lambda message: self.emit('recovery', reason=message))
        self.emit('recovery', reason='检查企业微信登录状态并进入工作台')
        for attempt in range(1, 6):
            if not self.wework_foreground():
                self.d.app_start(WEWORK, stop=False)
                time.sleep(1)
                if not self.wework_foreground():
                    continue
            root = self.dump()
            focus = self.d.shell('dumpsys window | grep mCurrentFocus').output.lower()
            if ('login' in focus and WEWORK in focus) or any(
                    n.get('text') in ('手机号登录', '微信登录', '重新登录') for n in root.iter('node')):
                raise StartupError('企业微信未登录或登录已过期，请手动登录后重试')
            # A newly launched WeCom may restore a session that has already earned XP.
            if 'jswebactivity' in focus or web_visible(root):
                self.exit_mini_program()
            if self.open_workbench() and self.tap_mini_entry():
                return
            self.emit('recovery', reason=f'入口尚未就绪，重新检查工作台（{attempt}/5）')
            time.sleep(1)
        raise StartupError('无法进入 Lingo Speak，请检查企微工作台入口或网络')

    def play(self, root, round_no, title, q, count):
        before = self.xp(root)
        self.check_stop(before)
        # Keep the two delays from one preset together, even if the web settings change mid-play.
        play_delay, self.next_delay = self.args.play_delay, self.args.next_delay
        self.click_node(by_id(root, 'btnPlayInline'))
        started = time.monotonic()
        self.pending_plays += 1
        time.sleep(play_delay)
        after = before
        # XP often arrives on the next page. Only hold the fifth, final or target play.
        while True:
            current = self.dump()
            if text(current, 'courseTitle') != title or text(current, 'counter') != f'{q}/{count}':
                if self.pending_plays >= 5 and time.monotonic() - started < 2:
                    time.sleep(CHECK)
                    continue
                break
            points = read_xp(current)
            if points is not None and points >= before:
                after = self.xp(current)
            if self.entry_pending:
                self.entry_pending = False
                if after == before and self.entry_popup(title, fallback=True):
                    self.pending_plays -= 1
                    return False
            target = self.args.target_xp
            near_target = target is not None and after - self.initial_xp >= target - 1
            if after > before or (self.pending_plays < 5 and q < count and not near_target):
                break
            if time.monotonic() - started >= 2:
                break
            time.sleep(CHECK)
        self.emit('play', round=round_no, chapter=title, question=q, count=count,
                  sentence=text(root, 'fcEn'), xp_before=before, xp_after=after,
                  last_observed=self.last_event_xp, gained=after-self.last_event_xp,
                  play_delay=play_delay, next_delay=self.next_delay,
                  elapsed=round(time.monotonic()-started, 3))
        self.last_event_xp = after
        self.check_stop(after)
        return True

    def play_chapter(self, round_no, title, count, played):
        q, plays, entering = 1, 0, True
        self.reopened_at_end = False
        self.next_delay = self.args.next_delay
        while q <= count:
            try:
                root = self.ready_lesson(title, count, q, entering)
                entering = False
                if text(root, 'fcEn') not in played:
                    if not self.play(root, round_no, title, q, count):
                        continue
                    plays += 1
                q += 1
                if self.pending_plays >= 5:
                    self.reopen_mini_program('连续 5 句经验未增加', title, q if q <= count else None)
                    self.reopened_at_end = q > count
                    entering = True
            except (ChapterEntryTimeout, NavigationError) as exc:
                self.reopen_mini_program(str(exc), title, q)
                entering = True
        return plays

    def run(self):
        self.started_at = datetime.datetime.now()
        self.check_stop()
        history = []
        if self.events.exists():
            if not self.args.resume:
                raise RuntimeError('Existing run requires --resume')
            history = [json.loads(line) for line in self.events.read_text(encoding='utf-8').splitlines()]
        finished = {(e['round'], e['chapter']) for e in history if e['kind'] == 'chapter_done'}
        self.prepare_device()
        self.initial_xp = self.verify_profile()
        uid = self.userid
        previous_uid = next((e['userid'] for e in history if e['kind'] == 'start'), None)
        if previous_uid is not None and previous_uid != uid:
            raise RuntimeError('Account changed; refusing resume')
        ledger = RunLedger(os.environ.get("LINGO_DATA_DIR", BASE.parent))
        ledger.begin(uid, self.args.serial, 'playback_forever' if self.args.forever else 'playback')
        self.ledger = ledger
        ledger.observe(self.initial_xp)
        self.last_event_xp = self.last_ledger_xp = self.initial_xp
        self.check_stop(self.initial_xp)
        self.emit('resume' if previous_uid else 'start', serial=self.args.serial, userid=uid, xp=self.initial_xp,
                  timing_ms=[round(d * 1000) for d in (self.args.play_delay, self.args.next_delay, self.args.entry_delay)])
        inventory = next((e['chapters'] for e in history if e['kind'] == 'inventory'), None)
        if not inventory:
            inventory = self.inventory()
        self.chapter_order = {title: i for i, (title, _) in enumerate(inventory)}
        self.emit('inventory', chapters=inventory, questions=sum(c for _, c in inventory))
        rounds = itertools.count(1) if self.args.forever else range(1, self.args.rounds+1)
        for round_no in rounds:
            if round_no > 1:
                self.restart_round()
            self.check_stop(self.last_ledger_xp)
            prior = [e for e in history if e['kind'] == 'play' and e['round'] == round_no]
            round_before = prior[0]['xp_before'] if prior else self.last_ledger_xp
            total = len(prior)
            chapters = [inventory[-1]] if self.args.quick_test else inventory
            for chapter_index, (title, expected) in enumerate(chapters, 1):
                if (round_no, title) in finished:
                    continue
                played = {e['sentence'] for e in prior if e['chapter'] == title}
                ensure_unlocked(self.d, lambda message: self.emit('recovery', reason=message))
                self.emit('chapter_start', round=round_no, index=chapter_index,
                          chapters=len(inventory), chapter=title, count=expected)
                self.check_stop()
                total += self.play_chapter(round_no, title, expected, played)
                self.emit('chapter_done', round=round_no, chapter=title)
            self.emit('round_done', round=round_no, plays=total,
                      xp_before=round_before, xp_after=self.last_ledger_xp)
            if self.args.quick_test:
                self.restart_round()
                break
        self.emit('complete', rounds=round_no, xp=self.last_ledger_xp)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--serial', required=True)
    parser.add_argument('--run-token')
    parser.add_argument('--forever', action='store_true')
    parser.add_argument('--target-xp', type=int)
    parser.add_argument('--schedule-config', default='lingo_web.json')
    parser.add_argument('--live-timing', action='store_true', help='跟随网页保存的播放、翻题和入章等待时间')
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--output', default='playback_run')
    parser.add_argument('--restore-daily', action='store_true')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--quick-test', action='store_true')
    parser.add_argument('--play-delay', type=float, default=.3)
    parser.add_argument('--next-delay', type=float, default=.3)
    parser.add_argument('--entry-delay', type=float, default=.8)
    args = parser.parse_args()
    if args.rounds < 1 or not all(0 <= delay <= 3 for delay in (args.play_delay, args.next_delay, args.entry_delay)):
        parser.error('轮数至少 1，播放、翻题和入章等待范围为 0–3 秒')
    try:
        runner = Runner(args)
    except (PlaybackStopped, wireless.Unavailable) as exc:
        raise SystemExit(str(exc) or '已停止播放') from None
    try:
        runner.run()
    except PlaybackStopped:
        pass
    except Exception as exc:
        runner.stop_reason = '异常: ' + str(exc)
        runner.emit('error', error=str(exc), error_type=type(exc).__name__)
        (runner.output / 'error_details.txt').write_text(traceback.format_exc(), encoding='utf-8')
        try:
            runner.d.screenshot(str(runner.output / 'error.png'))
        except Exception:
            pass
        raise SystemExit(1)
    finally:
        try:
            runner.d.stop_uiautomator()
        except Exception:
            pass
        if runner.ledger is not None:
            reason = runner.stop_reason or '正常完成'
            runner.ledger.finish(reason, confirmed=reason in ('正常完成', '目标经验已达标'))
        if args.restore_daily and not args.quick_test:
            request = urllib.request.Request(
                'http://127.0.0.1:19292/api/daily',
                data=json.dumps({'on': True}).encode(),
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request, timeout=20) as response:
                runner.emit('daily_restored', result=json.load(response))


if __name__ == '__main__':
    main()
