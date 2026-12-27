import os
import re
import sys
import time

if os.name == "nt" and __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
import asyncio
import hashlib
import json
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from typing import Optional, Tuple, List, Dict

if os.environ.get("LINGO_DATA_DIR"):
    # The embedded Windows interpreter ignores the script directory by default.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import uiautomator2 as u2
import edge_tts
import pygame
from course_intro import recover_intro
import course_ui
import speech_tempo
import wireless
from run_ledger import RunLedger

RUN_LEDGER = None
LAST_LEDGER_XP = None
RUN_USER = None


# ==============================
# 配置区
# ==============================
DEVICE_ADDR = os.environ.get("LINGO_DEVICE", "")   # 手机IP[:端口]（adb 无线调试端口）或 USB 序列号；web_admin 可注入
# adb -s 用的序列号：Android 11+ 无线调试端口随机、mDNS 序列号也带点，
# 不能靠"裸 IP 补 :5555"猜。以 `adb devices` 在线列表为准解析：
#   1) 列表里有与 DEVICE_ADDR 完全一致的条目 → 原样用；
#   2) DEVICE_ADDR 是裸 IPv4 且列表有同 IP 的 ip:port 条目 → 用该条目；
#   3) 都不在 → 原样返回 DEVICE_ADDR（由后续 adb connect / 报错暴露）。
import re as _re
_BARE_IPV4 = _re.compile(r"\d+\.\d+\.\d+\.\d+")


def _adb_online_serials() -> list:
    try:
        r = subprocess.run(["adb", "devices"], capture_output=True,
                           text=True, timeout=15)
        out = (r.stdout or "").replace("\r", "")
        return [ln.split("\t")[0] for ln in out.splitlines()[1:]
                if ln.split("\t")[-1].strip() == "device"]
    except Exception as e:
        log(f"⚠️ adb devices 失败: {e}")
        return []


_ADB_SERIAL_CACHE = None


def current_adb_serial() -> str:
    """解析（并缓存）DEVICE_ADDR 对应的在线 adb -s 序列号。"""
    global _ADB_SERIAL_CACHE
    if _ADB_SERIAL_CACHE:
        return _ADB_SERIAL_CACHE
    serials = _adb_online_serials()
    if DEVICE_ADDR in serials:
        _ADB_SERIAL_CACHE = DEVICE_ADDR
    elif _BARE_IPV4.fullmatch(DEVICE_ADDR):
        match = [x for x in serials if x.startswith(DEVICE_ADDR + ":")]
        _ADB_SERIAL_CACHE = match[0] if match else DEVICE_ADDR
    else:
        _ADB_SERIAL_CACHE = DEVICE_ADDR
    if _ADB_SERIAL_CACHE != DEVICE_ADDR:
        log(f"🔌 adb serial 解析: {DEVICE_ADDR} → {_ADB_SERIAL_CACHE}")
    return _ADB_SERIAL_CACHE


def invalidate_adb_serial():
    global _ADB_SERIAL_CACHE
    _ADB_SERIAL_CACHE = None


ADB_SERIAL = None  # 兼容旧引用；一律用 current_adb_serial()
APP_PACKAGE = "com.tencent.wework"

# 强制横屏开关（网页后台可配；优先读 web_admin 的 conf，其次 env，默认开）
def _force_landscape_init() -> bool:
    try:
        import json as _j
        p = os.path.join(os.environ.get("LINGO_DATA_DIR", os.path.dirname(os.path.abspath(__file__))),
                         "lingo_web.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                v = _j.load(f).get("force_landscape")
            if v is not None:
                return bool(v)
    except Exception:
        pass
    return os.environ.get("LINGO_FORCE_LANDSCAPE", "1") != "0"


FORCE_LANDSCAPE = _force_landscape_init()

TTS_VOICE = "en-US-GuyNeural"
TTS_RATE = "+0%"
TTS_VOLUME = "+0%"

CACHE_DIR = Path("./tts_cache")
DEBUG_DIR = Path("./debug")
SCORE_STATE_PATH = Path("./daily_ai_score_state.json")
CACHE_DIR.mkdir(exist_ok=True)
DEBUG_DIR.mkdir(exist_ok=True)

# 小程序内控件（WebView resource-id）
RID_SESSION = "session"             # 练习会话区
RID_COURSE_LIST = "courseList"      # 课程列表
RID_SUMMARY = "summary"             # 章节练习总结
RID_COUNTER = "counter"             # 题号 n/total
RID_QUESTION = "fcEn"               # 题目英文
RID_BTN_NEXT = "btnNext"            # 下一题
RID_BTN_PREV = "btnPrev"            # 上一题
RID_RECORD = "btnRecord"
RID_SCORE = "btnScore"

# 页面文本
TEXT_MINI_ENTRY = "Lingo Speak"     # 企业微信工作台里的小程序入口
TEXT_PRACTICE_TAB = "练习"          # 小程序底部「练习」标签
TEXT_CHAPTER_START = "开始"         # 课程列表每行的「开始 →」

# 时序参数
TAP_SETTLE = 1.5                    # 普通点击后等待
CHAPTER_ENTER_WAIT = 5.0            # 进入章节后等待卡片出现
MINI_PROGRAM_LAUNCH_WAIT = 8.0      # 打开小程序后等待
AFTER_PLAY_DELAY = 0.5
FAST_AFTER_PLAY_DELAY = 0.25
RECORD_FIRST_CHECK = .4
PHRASE_FIRST_CHECK = .04
PHRASE_AFTER_PLAY_DELAY = .12
RECORD_START_TIMEOUT = 5.0         # 等待本题按钮从准备中变成录音中
RECORD_FINISH_TIMEOUT = 6.0        # 等待录音结束、回放和评分都可用
RECORD_CHECK_INTERVAL = .2
SCORE_TOAST_POLL_INTERVAL = 0.1

# 页面文本
TEXT_RECORDING = "录音中"

# 每日 AI 评分上限（每天最多 100 次，达到即停止脚本）
MAX_DAILY_AI_SCORES = 100
# 连续 N 次评分 0 分 → 判定扬声器设备离线（AI 听不到播放），停止脚本
CONSECUTIVE_ZERO_LIMIT = int(os.environ.get("OC_ZERO_LIMIT", "4"))
ZERO_STREAK = {"n": 0}
# 低于此分不算进度：重读重评，最多 MAX_LOW_SCORE_RETRIES 次，仍不达标则标记跳过
PASS_SCORE = int(os.environ.get("OC_PASS_SCORE", "70"))
MAX_LOW_SCORE_RETRIES = int(os.environ.get("OC_LOW_RETRIES", "2"))
AI_SCORE_CAP_PATTERNS = (
    r".*每日.*使用次数上限.*100\s*次.*",
    r".*A\.?I\.?.*评分.*上限.*",
    r".*评分.*A\.?I\.?.*上限.*",
)

# 无响应恢复：同一点击连续 N 次页面无变化 → 重开小程序
NO_RESPONSE_LIMIT = 3
# 章节间切换最多重试轮数
MAX_CHAPTER_ROUNDS = 200
# 无效轮次熔断：连续 N 轮 0 评分（页面起不来/卡启动页）即中止，放行定时队列下一台
IDLE_ROUNDS_LIMIT = int(os.environ.get("LINGO_IDLE_ROUNDS", "20"))


# ==============================
# 日志工具
# ==============================
def log(msg: str):
    now = time.strftime("%H:%M:%S")
    print(f"[{now}] {msg}")


def save_debug_screenshot(d, prefix="debug"):
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = DEBUG_DIR / f"{prefix}_{ts}.png"
    try:
        d.screenshot(str(path))
        log(f"🖼️ 已保存调试截图: {path}")
    except Exception as e:
        log(f"⚠️ 保存截图失败: {e}")


# ==============================
# ADB / 连接管理
# ==============================
def connect_u2(serial: str):
    global _ADB_SERIAL_CACHE
    if _BARE_IPV4.fullmatch(serial):
        serial = current_adb_serial()
        if _BARE_IPV4.fullmatch(serial):
            serial += ":5555"
    device = wireless.worker_device(u2, serial)
    _ADB_SERIAL_CACHE = device.serial
    return device


def reconnect_u2():
    while True:
        try:
            log("🔄 正在尝试重连设备...")
            d = reconnect_u2_once()
            log(f"✅ 已连接设备: {d.device_info.get('brand','')} {d.device_info.get('model','')}")
            return d
        except wireless.Unavailable as e:
            if e.paused:
                raise SystemExit(str(e))
            log(f"⚠️ {e}，{e.retry_in} 秒后重试")
            time.sleep(e.retry_in)
        except Exception as e:
            log(f"⚠️ 重连失败: {e}")
            time.sleep(3)


def device_reachable() -> bool:
    try:
        return current_adb_serial() in _adb_online_serials()
    except Exception:
        return False


def reconnect_u2_once():
    """只使用一次受限的重连机会，已在线时直接复用。"""
    invalidate_adb_serial()
    d = connect_u2(DEVICE_ADDR)
    d.device_info
    return d


DEVICE_RECOVERY_WAIT = int(os.environ.get("LINGO_DEVICE_WAIT", "300"))


def wait_device_back(wait=None):
    """无线按设备的剩余次数重连；其他临时故障保留原来的等待恢复流程。"""
    wait = DEVICE_RECOVERY_WAIT if wait is None else wait

    def delay(seconds, reason):
        log(f"⏳ {reason}，{seconds} 秒后重试")
        time.sleep(seconds)

    try:
        d = wireless.recover(reconnect_u2_once, delay, wait)
        log(f"✅ 设备已恢复: {d.device_info.get('brand','')} {d.device_info.get('model','')}")
        return d
    except wireless.Unavailable as e:
        log(f"⚠️ {e}")
        return None
    except Exception:
        pass
    log(f"⏳ 设备 {DEVICE_ADDR} 暂不可见，{wait} 秒后再试一轮...")
    time.sleep(wait)
    try:
        d = reconnect_u2_once()
        log(f"✅ 设备已恢复（等待后）: {d.device_info.get('brand','')} {d.device_info.get('model','')}")
        return d
    except Exception as e:
        log(f"❌ 等待后设备 {DEVICE_ADDR} 仍不可见: {e}")
        return None


# ==============================
# TTS 缓存
# ==============================
def sanitize_text(text: str) -> str:
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    return text


def make_cache_path(text: str) -> Path:
    key = hashlib.md5(text.encode("utf-8")).hexdigest()
    return CACHE_DIR / f"{key}.mp3"


async def _tts_generate_async(text: str, output_path: Path):
    communicate = edge_tts.Communicate(
        text=text, voice=TTS_VOICE, rate=TTS_RATE, volume=TTS_VOLUME,
    )
    await communicate.save(str(output_path))


def get_or_create_tts(text: str) -> Path:
    text = sanitize_text(text)
    output_path = make_cache_path(text)
    if output_path.exists() and output_path.stat().st_size > 0:
        log(f"🎵 命中缓存: {output_path.name}")
        return output_path
    log("🌐 正在生成 TTS 音频...")
    asyncio.run(_tts_generate_async(text, output_path))
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError("TTS 音频生成失败或文件为空")
    log(f"✅ TTS 生成完成: {output_path.name}")
    return output_path


# ==============================
# 播放器
# ==============================
def _scoring_audio(path, failed_recordings=0):
    """准备整句音频。首次朗读与无法截取短语的补读均按解码时长判断。"""
    try:
        original = pygame.mixer.Sound(str(path))
        duration = original.get_length()
        if duration < speech_tempo.MIN_SECONDS:
            log(f"🔊 评分音频 {duration:.3f} 秒，原速")
            return path, AFTER_PLAY_DELAY
        if pygame.mixer.find_channel() is None:
            raise RuntimeError("没有可用的变速播放声道")
        hz, _, _ = pygame.mixer.get_init()
        pcm = pygame.sndarray.array(original)
        clip, speed, removed = speech_tempo.scoring_clip(pcm, hz, failed_recordings)
        faster = pygame.sndarray.make_sound(clip)
        intro = speech_tempo.RETAKE_INTRO_SECONDS
        split = speech_tempo.retake_bounds(pcm, hz)[1] if speed == speech_tempo.RETAKE_SPEED else 0
        expected = (split + round((len(pcm) - split) / speed) - removed) / hz
        if abs(len(pcm) / hz - duration) > .01 or abs(faster.get_length() - expected) > .01:
            raise ValueError("变速后的音频时长异常")
        delay = .08 if removed else FAST_AFTER_PLAY_DELAY
        note = (f"重录，前 {intro:g} 秒原速，后段 {speed:.2f} 倍速，缩短首尾静音 {removed / hz:.3f} 秒"
                if split else f"{speed:.2f} 倍速")
        log(f"🔊 评分音频 {duration:.3f} → {faster.get_length():.3f} 秒，"
            f"{note}，播完等待 {delay:.2f} 秒")
        return faster, delay
    except Exception as exc:
        log(f"⚠️ 无法准备变速音频，本句原速播放：{exc}")
        return path, AFTER_PLAY_DELAY


class PhraseMemory:
    """跨任务只保存切点成绩。同一轮补读排除已失败的片段，重进章节仍有效。"""
    path = Path("phrase_cues.sqlite3")
    XP_BY_TENS = {6: 1, 7: 10, 8: 15, 9: 20, 10: 20}

    def __init__(self):
        self.tried = {}
        self.pending_xp = 0

    @staticmethod
    def fingerprint(key, pcm, hz):
        h = hashlib.sha256(json.dumps([key, hz, pcm.shape]).encode())
        h.update(pcm.tobytes())
        return h.hexdigest()

    def history(self, audio):
        try:
            if self.path.is_file():
                with closing(sqlite3.connect(self.path, timeout=.25)) as db:
                    return {k: n for k, n in db.execute(
                        "SELECT cut, streak FROM cues WHERE audio=?", (audio,))
                        if type(k) is int and type(n) is int and -2 <= n <= 2}
        except (OSError, sqlite3.Error) as exc:
            log(f"⚠️ 读取短语记录失败，按音频选段：{exc}")
        return {}

    def save(self, phrase, success):
        # 连续两次独立加经验才优先；连续两次失败则降到最后。文件与经验账本分开。
        try:
            with closing(sqlite3.connect(self.path, timeout=.25)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS cues (audio TEXT, cut INTEGER,"
                           " streak INTEGER, PRIMARY KEY(audio, cut))")
                db.execute("""
                    INSERT INTO cues VALUES (?, ?, ?)
                    ON CONFLICT(audio,cut) DO UPDATE SET streak =
                    CASE WHEN streak * excluded.streak > 0 THEN 2 * excluded.streak
                         ELSE excluded.streak END
                """, (*phrase, 1 if success else -1))
        except (OSError, sqlite3.Error) as exc:
            log(f"⚠️ 短语记录保存失败，继续读课：{exc}")

    def choose(self, feedback, pcm, hz, cuts):
        if not cuts:
            return None, None, False
        if not feedback or not feedback.audio_key[0]:
            return cuts[0], None, False
        audio = self.fingerprint(feedback.audio_key, pcm, hz)
        history = self.history(audio)
        tried = [k for src, k in self.tried.get(feedback.audio_key, []) if src == audio]
        choices = [c for c in cuts if c.key not in tried]
        if not choices:
            return None, None, False

        def priority(cut):
            n = history.get(cut.key, 0)
            same_side = bool(tried) and (tried[-1] < 0) == cut.suffix
            return (0 if n == 2 else 2 if n == -2 else 1, same_side)

        cut = min(choices, key=priority)
        return cut, (audio, cut.key), history.get(cut.key) == 2

    def reject(self, feedback):
        self.tried.setdefault(feedback.audio_key, []).append(feedback.phrase)
        self.save(feedback.phrase, False)
        log("🔁 本段补读未成功，下次重录换段，无其他合适短语时读整句")

    def scored(self, feedback, previous, current):
        score = feedback.score
        # 经验档位只用来排除异常及合并到账，账本仍只记录实测值。
        expected = self.XP_BY_TENS.get(score // 10, 0)
        clean = not self.pending_xp
        # 如果上题延迟、之后连续几题都只到账一笔，仍然无法单独归因。
        observed = max(0, current - previous) if previous is not None and current is not None else 0
        self.pending_xp = max(0, self.pending_xp + expected - observed)

        if feedback.phrase and score < 60:
            self.reject(feedback)
            return
        self.tried.pop(feedback.audio_key, None)
        if not feedback.phrase:
            return
        if (clean and previous is not None and current is not None
                and feedback.xp_before == previous and feedback.xp_after == current
                and observed == expected):
            self.save(feedback.phrase, True)
            log(f"📈 本段短语已核实经验 +{observed}")
        else:
            log("📊 无法单独核实本段经验，跳过本次切点学习")


PHRASES = PhraseMemory()


def _prepare_recording(path, failed_recordings, text, feedback=None):
    """返回播放源、播完等待和首次检查录音的延迟。所有音频处理都在开录前完成。"""
    if feedback is not None:
        feedback.phrase = None
    if failed_recordings:
        try:
            original = pygame.mixer.Sound(str(path))
            duration = original.get_length()
            if duration < speech_tempo.MIN_SECONDS:
                log(f"🔊 评分音频 {duration:.3f} 秒，原速")
                return path, AFTER_PLAY_DELAY, RECORD_FIRST_CHECK
            if pygame.mixer.find_channel() is None:
                raise RuntimeError("没有可用的播放声道")
            hz, _, _ = pygame.mixer.get_init()
            pcm = pygame.sndarray.array(original)
            if abs(len(pcm) / hz - duration) > .01:
                raise ValueError("解码时长异常")
            cuts = speech_tempo.phrase_cuts(pcm, hz, text)
            cut, phrase, learned = PHRASES.choose(feedback, pcm, hz, cuts)
            if cut is not None:
                clip = speech_tempo.render_phrase(pcm, hz, cut)
                sound = pygame.sndarray.make_sound(clip)
                if abs(sound.get_length() - len(clip) / hz) > .002:
                    raise ValueError("短语播放时长异常")
                part = "后半句" if cut.suffix else "开头短语"
                cue = {"calibrated": "已校准", "pause": "自然停顿", "estimate": "估算"}[cut.kind]
                reuse = "复用已加分切点，" if learned else ""
                log(f"🔊 原速补读，仅播放{part}（{cue}切点），"
                    f"{reuse}切点 {abs(cut.key) / hz:.3f} 秒，{duration:.3f} → "
                    f"{sound.get_length():.3f} 秒，播完等待 {PHRASE_AFTER_PLAY_DELAY:.2f} 秒")
                if feedback is not None:
                    feedback.phrase = phrase
                return sound, PHRASE_AFTER_PLAY_DELAY, PHRASE_FIRST_CHECK
            log("🔊 未找到合适的短语切点，使用整句补读")
        except Exception as exc:
            log(f"⚠️ 短语准备失败，使用整句补读：{exc}")
    source, delay = _scoring_audio(path, failed_recordings)
    return source, delay, RECORD_FIRST_CHECK


class AudioPlayer:
    def __init__(self):
        self.inited = False

    def init(self):
        if not self.inited:
            pygame.mixer.init()
            pygame.mixer.music.set_volume(1.0)
            self.inited = True
            log("🔊 pygame mixer 初始化完成")

    def play_blocking(self, source):
        self.init()
        if isinstance(source, pygame.mixer.Sound):
            channel = source.play()
            if channel is None:
                raise RuntimeError("没有可用的播放声道")
            while channel.get_busy():
                time.sleep(.02)
            return
        pygame.mixer.music.load(str(source))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.1)
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass

    def shutdown(self):
        if self.inited:
            for fn in (pygame.mixer.music.stop, pygame.mixer.quit):
                try:
                    fn()
                except Exception:
                    pass
            self.inited = False


# ==============================
# 页面判断
# ==============================
def exists(d, timeout=0.0, **kwargs) -> bool:
    try:
        sel = d(**kwargs)
        if timeout > 0:
            return bool(sel.wait(timeout=timeout))
        return bool(sel.exists)
    except Exception:
        return False


def get_text(d, **kwargs) -> Optional[str]:
    try:
        el = d(**kwargs)
        if el.exists:
            return (el.info.get("text") or "").strip()
    except Exception:
        pass
    return None


def current_page_type(d) -> str:
    """SESSION/COURSELIST/MINI_HOME/WORKBENCH/APP_FRONT/UNKNOWN"""
    try:
        if exists(d, resourceIdMatches=RID_SESSION):
            return "SESSION"
        if exists(d, resourceIdMatches=RID_COURSE_LIST):
            return "COURSELIST"
        # 小程序内（顶部经验值 / 底部导航存在即认为在小程序主页等其他页）
        if exists(d, resourceIdMatches="headerXp") or exists(
            d, text=TEXT_PRACTICE_TAB
        ):
            return "MINI_HOME"
        if exists(d, textContains=TEXT_MINI_ENTRY):
            return "WORKBENCH"
        try:
            if foreground_pkg(d) == APP_PACKAGE:
                return "APP_FRONT"
        except Exception:
            pass
        return "UNKNOWN"
    except Exception:
        return "UNKNOWN"


# ==============================
# 启动 / 恢复小程序
# ==============================
def click_at_bounds(el_info: Dict) -> Tuple[float, float]:
    b = el_info["bounds"]
    return ((b["left"] + b["right"]) / 2, (b["top"] + b["bottom"]) / 2)


def tap(d, x: float, y: float):
    # uiautomator2 的 instrumentation 手势点击在本机 WebView 上不生效，
    # 必须走 adb input tap。
    d.shell(f"input tap {int(x)} {int(y)}")


def debug_shot_tap(d, x: float, y: float):
    """点击前截图并在 (x, y) 画红圈，存 tap_dbg.png（供人工核对点击位置）。"""
    try:
        im = d.screenshot()
        try:
            from PIL import ImageDraw
            sx = im.width / screen_wh(d)[0]
            sy = im.height / screen_wh(d)[1]
            px, py = int(x * sx), int(y * sy)
            r = 40
            ImageDraw.Draw(im).ellipse([px - r, py - r, px + r, py + r],
                                       outline=(255, 0, 0), width=6)
        except Exception:
            pass
        im.save("tap_dbg.png")
    except Exception:
        pass


def screen_wh(d) -> Tuple[int, int]:
    """当前页面 input tap/swipe 实际使用的坐标系尺寸（与元素 bounds 一致）。
    按当前 UI 层级读取页面尺寸。"""
    wh = None
    try:
        xml = d.dump_hierarchy()
        bounds = re.findall(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
        if bounds:
            w = max(int(b[2]) for b in bounds)
            h = max(int(b[3]) for b in bounds)
            if w > 0 and h > 0:
                wh = (w, h)
    except Exception as e:
        log(f"⚠️ 读取屏幕坐标系失败: {e}")
    if wh is None:
        raise RuntimeError("无法读取当前屏幕尺寸")
    return wh


def scrollable_region(d):
    try:
        region, _ = chapter_snapshot(d.dump_hierarchy())
        if region is not None:
            left, top, right, bottom = region
            return (left + right) // 2, top, bottom
    except Exception as exc:
        log(f"⚠️ 课程滚动区域不可用: {exc}")
    return None


def swipe_up(d):
    region = scrollable_region(d)
    if region is None:
        return False
    x, top, bottom = region
    height = bottom - top
    d.shell(f"input swipe {x} {int(top + height * .8)} {x} {int(top + height * .25)} 600")
    return True


def click_element(d, wait=TAP_SETTLE, **kwargs) -> bool:
    """优先按元素 bounds 中心点 adb 点击（WebView 更可靠）。"""
    try:
        el = d(**kwargs)
        if not el.wait(timeout=3):
            return False
        x, y = click_at_bounds(el.info)
        tap(d, x, y)
        time.sleep(wait)
        return True
    except Exception:
        return False


class DeviceLocked(RuntimeError):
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


def ensure_unlocked(d):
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
                raise DeviceLocked("设备存在密码锁，请手动解锁；停止自动导航")
        return False
    showing, secure = state()
    if showing is False:
        return
    if secure is True:
        raise DeviceLocked("设备存在密码锁，请手动解锁；停止自动导航")
    if showing is not True or secure is not False:
        raise DeviceLocked("无法确认无密码锁屏状态，停止自动导航")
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
            raise DeviceLocked("锁屏状态变化，请手动解锁")
        points = lockscreen_swipe(d.dump_hierarchy())
        if points is None:
            raise DeviceLocked("当前锁屏没有可确认的滑动区域，请手动上滑")
        d.shell("input swipe " + " ".join(map(str, points)) + " 500")
        if wait_unlocked(3):
            log("✅ 锁屏已解除（实时界面上滑并验证）")
            return
    raise DeviceLocked("上滑后仍处于锁屏，请手动解锁；停止重启循环")


def foreground_pkg(d) -> str:
    """当前前台包名。优先 dumpsys mCurrentFocus（实测可靠）；
    d.app_current() 在本机会被僵死的 SubSettings 卡住永远返回 settings，仅作兜底。"""
    try:
        out = d.shell("dumpsys window | grep mCurrentFocus").output or ""
        m = re.search(r"u\d+\s+([A-Za-z0-9_.]+)/", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        return d.app_current().get("package") or ""
    except Exception:
        return ""


def on_wework(d) -> bool:
    return foreground_pkg(d) == APP_PACKAGE


def on_login_page(d) -> bool:
    """企业微信停在登录页（账号已登出，如被其他设备顶下线）。
    主判据：前台 Activity 含 login；兜底：登录页特有的「手机号登录」文字。"""
    if not on_wework(d):
        return False
    try:
        act = (d.current_activity() or "").lower()
    except Exception:
        act = ""
    if "login" in act:
        return True
    return exists(d, text="手机号登录") or exists(d, text="微信登录")


def open_workbench(d) -> bool:
    """点底部「工作台」标签。企业微信启动默认在消息页，消息页有同名聊天
    窗口"Lingo Speak"，不先切工作台会误点聊天窗口。"""
    try:
        _, h = screen_wh(d)
        els = d(text="工作台")
        n = els.count
        best = None
        for i in range(n):
            info = els[i].info
            cy = (info["bounds"]["top"] + info["bounds"]["bottom"]) / 2
            if cy > h * 0.85:  # 底部导航栏
                best = (info, cy)
        if best:
            info, cy = best
            cx = (info["bounds"]["left"] + info["bounds"]["right"]) / 2
            tap(d, cx, cy)
            time.sleep(2.5)
            return True
    except Exception:
        pass
    # 兜底：HyperOS 新版企微底部导航标签不在无障碍层级里（text=工作台 数=0），
    # 用 OCR 在截图底部 15% 区域找「工作台」再点。
    try:
        png = _adb_screenshot_png()
        if not png:
            return False
        result, _ = _ocr_engine()(png)
        sw, sh = _png_size(png) or (0, 0)
        if not sw:
            return False
        cand = []
        for box, text, conf in (result or []):
            if (text or "").strip() != "工作台" or conf < 0.5:
                continue
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            cy = (min(ys) + max(ys)) / 2
            if cy > sh * 0.85:  # 底部导航区域
                cand.append(((min(xs) + max(xs)) / 2, cy))
        if cand:
            cx, cy = cand[0]
            # input tap 坐标系可能与截图不同，按页面层级坐标系比例换算
            w, h = screen_wh(d)
            tap(d, cx * w / sw, cy * h / sh)
            time.sleep(2.5)
            return True
    except Exception as e:
        log(f"⚠️ OCR 找底部工作台失败: {e}")
    return False


def click_mini_entry(d, wait=MINI_PROGRAM_LAUNCH_WAIT) -> bool:
    """先切到工作台再点小程序入口，避免误点消息页同名聊天窗口。"""
    if not on_wework(d):
        return False
    if not open_workbench(d):
        return False
    return _launch_from_workbench(d, wait=wait)


def _launch_from_workbench(d, wait=MINI_PROGRAM_LAUNCH_WAIT):
    """A successful tap command is not evidence of a successful launch."""
    deadline = time.monotonic() + 38.5
    attempts = 0
    next_attempt = 0
    stable_since = None
    while time.monotonic() < deadline:
        before = time.monotonic()
        try:
            root = ET.fromstring(d.dump_hierarchy())
            focus = d.shell("dumpsys window | grep mCurrentFocus").output or ""
        except (OSError, ET.ParseError):
            stable_since = None
            time.sleep(.5)
            continue
        now = time.monotonic()
        entry = course_ui.workbench_entry(root)
        if APP_PACKAGE + "/" not in focus or now - before > 2:
            stable_since = None
        elif any(course_ui.field(root, rid) is not None for rid in
                 ("appRoot", "headerUserId", "headerXp", "courseList", "session")):
            if entry is None or "JsWebActivity" in focus:
                log("✅ 已确认进入小程序，等待账号和经验稳定")
                return True
        elif "JsWebActivity" in focus or entry is None:
            # While a WebView is loading, never tap a workbench node underneath.
            stable_since = None
        else:
            parents = {c: p for p in root.iter() for c in p}
            if (entry.get("enabled") == "false" or not _node_bounds(entry)
                    or not _node_within_ancestors(entry, parents)):
                stable_since = None
            elif stable_since is None:
                stable_since = now
            elif now >= next_attempt and now - stable_since >= .7:
                if attempts == 3:
                    break
                attempts += 1
                log(f"📲 仍在工作台，重新定位并点击小程序入口（{attempts}/3）")
                try:
                    tap(d, *_node_center(entry))
                except OSError:
                    log("⚠️ 入口点击响应丢失，先确认页面")
                stable_since = None
                next_attempt = time.monotonic() + max(3, wait)
        time.sleep(.3)
    log("⚠️ 未确认进入小程序，保留进度")
    return False


def lock_landscape(d):
    """企业微信启动时会把自动旋转打开（实测 app_start 后 acc 0→1），
    设备微倾即转屏导致 input tap 坐标错位。统一用 settings 硬锁（关自动旋转）：
    FORCE_LANDSCAPE=1（默认，平板）锁横屏 user_rotation=1；
    FORCE_LANDSCAPE=0（手机）锁竖屏 user_rotation=0。
    （UiAutomation set_orientation 在部分 HyperOS 设备上无效，弃用。）"""
    rot = "1" if FORCE_LANDSCAPE else "0"
    try:
        def _put():
            return ((d.shell("settings put system accelerometer_rotation 0").output or "")
                    + (d.shell(f"settings put system user_rotation {rot}").output or ""))
        out = _put()
        if "SecurityException" in out:
            if os.environ.get("LINGO_RESTORE_ROTATION") == "1":
                d.shell('su -c "appops set com.android.shell android:write_settings allow"')
                out = _put()
            else:
                log("请手动设置屏幕方向")
        ok = (d.shell("settings get system accelerometer_rotation").output
              or "").strip() == "0"
        log("🔒 已硬锁" + ("横屏" if FORCE_LANDSCAPE else "竖屏")
            + ("（关自动旋转）" if ok else "（⚠️ 可能未锁住：自动旋转仍为开）"))
        return ok
    except Exception as e:
        log(f"⚠️ 锁定方向失败: {e}")
        return False


def restart_mini_program(d, wait=MINI_PROGRAM_LAUNCH_WAIT):
    """杀掉企业微信再拉起，并从工作台重新进入小程序。"""
    ensure_unlocked(d)
    log("♻️ 重新拉起企业微信并进入小程序...")
    MIC_PERMISSION_OK["confirmed"] = False   # 重启后可能重新弹授权，下题重新探测
    try:
        d.app_stop(APP_PACKAGE)
    except Exception:
        pass
    time.sleep(1)
    try:
        d.app_start(APP_PACKAGE, stop=True)
    except Exception as e:
        log(f"❌ 拉起应用失败: {e}")
    lock_landscape(d)
    time.sleep(5)

    for attempt in range(5):
        ensure_unlocked(d)
        page = current_page_type(d)
        if page in ("MINI_HOME", "COURSELIST", "SESSION"):
            return True
        if not on_wework(d):
            # 焦点跑到微信/桌面等其他应用：重新拉起企业微信
            log(f"⚠️ 前台不是企业微信（{page}），重新拉起 ({attempt+1}/5)")
            try:
                d.press("back")
            except Exception:
                pass
            try:
                d.app_start(APP_PACKAGE)
                lock_landscape(d)
            except Exception:
                pass
            time.sleep(5)
            continue
        if click_mini_entry(d, wait=wait):
            continue
        if exists(d, text="工作台"):
            log("🧭 切到工作台标签")
            click_element(d, wait=3, text="工作台")
            continue
        log(f"⚠️ 企业微信前台但找不到小程序入口（{page}），等待重试 ({attempt+1}/5)")
        time.sleep(3)
    if current_page_type(d) == "UNKNOWN" and _ocr_nav_row_tap(d):
        log("♻️ dump 读不到页面（WebView 未注册），已按 OCR 导航排点回练习页")
        return True
    return current_page_type(d) in ("MINI_HOME", "COURSELIST", "SESSION")


def reopen_scoring_session(d, previous=None):
    """评分服务反复报错时只退出小程序。确认已回到企微工作台后再进。"""
    ensure_unlocked(d)
    deadline = time.monotonic() + 38.5
    backs = 0
    retry_at = 0
    outside = None
    opened_tab = False
    while time.monotonic() < deadline:
        before = time.monotonic()
        try:
            xml = d.dump_hierarchy()
            root = ET.fromstring(xml)
            focus = d.shell("dumpsys window | grep mCurrentFocus").output or ""
        except (OSError, ET.ParseError) as exc:
            # 系统返回销毁 JsWebActivity 时，读取界面的连接可能被关闭。
            outside = None
            log(f"⚠️ 切换页面时读取中断（{type(exc).__name__}），重新确认当前窗口")
            time.sleep(.5)
            continue
        verify_header(root)
        now = time.monotonic()
        if now - before > 2 or APP_PACKAGE + "/" not in focus:
            outside = None
        elif "JsWebActivity" in focus or course_ui.field(root, "appRoot") is not None:
            outside = None
            if any('上限' in text and any(re.search(p, text) for p in AI_SCORE_CAP_PATTERNS)
                   for text in _score_messages(root)):
                raise ScoreCapReached("小程序提示今日评分次数已达上限")
            score = _parse_score_dump(xml)
            # 仅在尚未提交录音或明确失败后，允许同账号、同一句保留上次已结算的反馈。
            if "评分中" in xml or (score is not None and (
                    previous is None or not previous.can_leave(root, xml, score))):
                raise ScorePending("重开前评分状态已变化，保留现场，不重复提交")
            if now >= retry_at and course_ui.field(root, "appRoot") is not None:
                if course_popup_snapshot(xml)[0] != 'clear':
                    raise CoursePopupBlocked("重开前发现未确认的弹窗")
                if backs >= 6:
                    break
                backs += 1
                try:
                    d.press("back")
                except OSError:
                    # 按键可能已送达，下一步先重新读取页面，不能直接补按。
                    log("⚠️ 系统返回未收到响应，重新确认是否已退出小程序")
                retry_at = time.monotonic() + 3
        else:
            entry = course_ui.workbench_entry(root)
            if entry is None and not any(
                    n.get('resource-id', '').endswith(('/nae', '/nbf')) or course_ui.label(n) == "工作台"
                    for n in root.iter("node") if n.get('package') == APP_PACKAGE):
                outside = None
            elif outside is None:
                outside = now
            elif now - outside >= .7:
                if entry is not None:
                    parents = {c: p for p in root.iter() for c in p}
                    if (entry.get("enabled") == "false" or not _node_bounds(entry)
                            or not _node_within_ancestors(entry, parents)):
                        break
                    log(f"♻️ 系统返回 {backs} 次，已确认退出小程序，从工作台重新进入")
                    MIC_PERMISSION_OK["confirmed"] = False
                    return _launch_from_workbench(d)
                if not opened_tab:
                    opened_tab = True
                    open_workbench(d)
                    outside = None
        time.sleep(.25)
    return False


def ensure_mini_program(d) -> str:
    """确保处于小程序内，返回当前页面类型。失败返回 UNKNOWN。"""
    for _ in range(3):
        ensure_unlocked(d)
        page = current_page_type(d)
        if page in ("SESSION", "COURSELIST", "MINI_HOME"):
            return page
        if on_wework(d):
            log("🧭 企业微信前台，切工作台并点击小程序入口")
            if click_mini_entry(d):
                page = current_page_type(d)
                if page in ("SESSION", "COURSELIST", "MINI_HOME"):
                    return page
        else:
            # 不在企业微信（或页面异常）：直接走完整重启流程
            if restart_mini_program(d):
                page = current_page_type(d)
                if page in ("SESSION", "COURSELIST", "MINI_HOME"):
                    return page
    return "UNKNOWN"


def _ocr_tap_bottom_tab(d, label: str) -> bool:
    """WebView 无障碍树未热（整棵树只有标题栏、无任何 H5 节点）时，
    节点/几何推算都失效；用 OCR 在屏幕底部找标签文字直接点。"""
    png = _adb_screenshot_png()
    if not png:
        return False
    try:
        result, _ = _ocr_engine()(png)
    except Exception as e:
        log(f"⚠️ 底部标签 OCR 失败: {e}")
        return False
    try:
        from PIL import Image
        im = Image.open(png)
        pw, ph = im.width, im.height
    except Exception:
        pw = ph = 0
    tw, th = screen_wh(d)   # input tap 坐标系（与截图可能不同尺度）
    sx = tw / pw if pw else 1.0
    sy = th / ph if ph else 1.0
    for box, text, conf in (result or []):
        t = (text or "").strip()
        if t != label or conf < 0.5:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if ph and cy < ph * 0.8:   # 底部标签应在屏幕下方 20%
            continue
        tap(d, cx * sx, cy * sy)
        time.sleep(TAP_SETTLE)
        log(f"🔍 OCR 定位并点击底部标签「{label}」")
        return True
    return False


NAV_TABS_ALL = ["主页", "闯关", "练习", "我的"]


def _ocr_nav_row_tap(d, label: str = "练习") -> bool:
    """dump 读不到 WebView 节点时的导航兜底：OCR 截图中同时看到
    主页/闯关/练习/我的 标签且大致同一行（屏幕下方 25%），
    即认为小程序在任意 H5 页（我的/主页/练习…），直接点 OCR 给出的「练习」坐标。"""
    png = _adb_screenshot_png()
    if not png:
        return False
    try:
        result, _ = _ocr_engine()(png)
    except Exception as e:
        log(f"⚠️ 导航栏 OCR 失败: {e}")
        return False
    try:
        from PIL import Image
        im = Image.open(png)
        pw, ph = im.width, im.height
    except Exception:
        return False
    try:
        tw, th = screen_wh(d)
    except Exception:
        tw, th = pw, ph
    found = {}
    for box, text, conf in (result or []):
        t = (text or "").strip()
        if t not in NAV_TABS_ALL or conf < 0.5:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if cy < ph * 0.75:
            continue
        found.setdefault(t, []).append((cx, cy))
    if not all(t in found for t in NAV_TABS_ALL):
        return False
    y0 = found[NAV_TABS_ALL[0]][0][1]
    if any(abs(cy - y0) > ph * 0.04 for hits in found.values() for _, cy in hits):
        return False                      # 不在同一行
    if label not in found:
        return False
    cx, cy = found[label][0]
    tap(d, cx * tw / pw, cy * th / ph)
    time.sleep(TAP_SETTLE)
    log(f"🧭 OCR 认出底部导航整排，点「{label}」({int(cx)},{int(cy)})")
    return True


def click_bottom_tab(d, label: str = TEXT_PRACTICE_TAB) -> bool:
    try:
        point = navigation_tab_snapshot(d.dump_hierarchy(), label)
        if point is None:
            return False
        tap(d, *point)
        time.sleep(TAP_SETTLE)
        return True
    except Exception as exc:
        log(f"⚠️ 底部导航定位失败: {exc}")
        return False


def goto_course_list(d) -> bool:
    if ensure_mini_program(d) == "UNKNOWN":
        return False
    for attempt in range(3):
        region, _ = chapter_snapshot(d.dump_hierarchy())
        if region is not None:
            return True
        if not click_bottom_tab(d):
            return False
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            region, _ = chapter_snapshot(d.dump_hierarchy())
            if region is not None:
                return True
            time.sleep(0.5)
    return False


# ==============================
# 循环进度：跨天累计，直到全部章节完成才重置（然后从第 1 章再来一轮）
# ==============================
PROGRESS_PATH = Path("./daily_progress.json")


def _user_scoped(path: Path) -> Path:
    """按 UserID 分文件：daily_progress.<uid>.json（读不到 UserID 用 default）。
    每个账号独立进度/计数互不覆盖；只有全新 UserID（无自己文件）才从零开始。"""
    uid = globals().get("RUN_USER") or load_saved_userid() or "default"
    return path.with_name(f"{path.stem}.{uid}{path.suffix}")


def _new_progress() -> dict:
    return {"date": time.strftime("%Y-%m-%d"), "done_chapters": [],
            "questions": {}, "skipped_sentences": {}, "first_round": True,
            "deferred_chapters": [], "deferred_retries": 0, "last_review": None}


def _progress_path() -> Path:
    base = PROGRESS_PATH.with_name("daily_farm_progress.json") if FARM_MODE else PROGRESS_PATH
    return _user_scoped(base)


def load_progress() -> dict:
    """章节完成状态跨天保留；每题评分记录仅当天有效——
    未完成章节第二天从头做起，所有题重新录音评分，不跳过。"""
    try:
        path = _progress_path()
        if not FARM_MODE and not path.exists() and PROGRESS_PATH.exists():
            # 一次性迁移：本账号尚无专属文件，沿用旧共享文件（其 userid 字段
            # 与当前账号一致才认，避免把别的账号的进度错领过来）
            legacy = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
            uid = load_saved_userid()
            if uid and legacy.get("userid") in (None, uid):
                legacy.pop("userid", None)
                save_progress(legacy)
                return _roll_date(legacy)
            data = _new_progress()
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
        return _roll_date(data)
    except Exception:
        return _new_progress()


def _roll_date(data: dict) -> dict:
    data.setdefault("done_chapters", [])
    data.setdefault("questions", {})
    data.setdefault("skipped_sentences", {})
    if data.get("date") != time.strftime("%Y-%m-%d"):
        log(f"🌅 新的一天（{data.get('date')} → "
            f"{time.strftime('%Y-%m-%d')}），清空逐题记录，未完成章节从头做起")
        data["date"] = time.strftime("%Y-%m-%d")
        data["questions"] = {}
        data["skipped_sentences"] = {}
        data["scored_sentences"] = {}
        data["deferred_chapters"] = []
        data["deferred_retries"] = 0
        data["last_review"] = None
        save_progress(data)
    return data


def save_progress(p: dict):
    try:
        p = {**p, "userid": globals().get("RUN_USER") or load_saved_userid()}
        _progress_path().write_text(
            json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    except Exception as e:
        log(f"⚠️ 保存进度失败: {e}")


def is_question_done(p: dict, title: str, qno: int) -> bool:
    return not FARM_MODE and qno in p["questions"].get(title, [])


def mark_question_done(p: dict, title: str, qno: int):
    lst = p["questions"].setdefault(title, [])
    if qno not in lst:
        lst.append(qno)


def _norm_sentence(q: str) -> str:
    return re.sub(r"[\s!?.,;:。，！？]+", " ", (q or "").strip()).lower()


def is_sentence_skipped(p: dict, title: str, q: str) -> bool:
    """低分跳过的句子按文本记忆（题序每章随机乱序，题号不可靠）。"""
    return _norm_sentence(q) in p.setdefault("skipped_sentences", {}).get(title, [])


def mark_sentence_skipped(p: dict, title: str, q: str):
    lst = p.setdefault("skipped_sentences", {}).setdefault(title, [])
    nq = _norm_sentence(q)
    if nq not in lst:
        lst.append(nq)


def chapter_no(title: str) -> Optional[int]:
    m = re.search(r"Beginner\s*(\d+)", title, re.IGNORECASE)
    return int(m.group(1)) if m else None


def same_chapter(a: str, b: str) -> bool:
    """列表标题可能被小程序截断（如 ...），用前缀匹配判断是否同一章节。"""
    a = re.sub(r"[\s.．·]+$", "", a or "")
    b = re.sub(r"[\s.．·]+$", "", b or "")
    if not a or not b:
        return False
    return a == b or a.startswith(b) or b.startswith(a)


def in_done(p: dict, title: str) -> bool:
    return any(same_chapter(title, t) for t in p["done_chapters"])


# 环境变量开关：只跑非 Beginner 章节 / 本次不评分（纯朗读+下一题）
ONLY_NON_BEGINNER = os.environ.get("OC_ONLY_NON_BEGINNER") == "1"
NO_SCORE = os.environ.get("OC_NO_SCORE") == "1"
REVERSE_ORDER = os.environ.get("OC_REVERSE") == "1"

# 全局已读句子记录（跨章节、跨重启）：已读过的句子不再朗读，直接下一题
SEEN_PATH = Path("./seen_sentences.json")


def load_seen() -> set:
    try:
        return set(json.loads(SEEN_PATH.read_text(encoding="utf-8")))
    except Exception:
        return set()


SEEN_SENTENCES = load_seen()


def is_seen(q: str) -> bool:
    return q.strip().lower() in SEEN_SENTENCES


def mark_seen(q: str):
    key = q.strip().lower()
    if key not in SEEN_SENTENCES:
        SEEN_SENTENCES.add(key)
        try:
            SEEN_PATH.write_text(
                json.dumps(sorted(SEEN_SENTENCES), ensure_ascii=False),
                encoding="utf-8")
        except Exception as e:
            log(f"⚠️ 保存已读句子失败: {e}")


def chapter_eligible(p: dict, title: str) -> bool:
    if FARM_MODE:
        return chapter_no(title) == 1
    if in_done(p, title):
        return False
    if ONLY_NON_BEGINNER and re.search(r"Beginner", title, re.IGNORECASE):
        return False
    return True


ACCOUNT_STATE_PATH = Path("./account_state.json")


def load_saved_userid() -> Optional[str]:
    """读取 account_state.json 里记录的企业微信 UserID（读不到返回 None）。"""
    try:
        return json.loads(ACCOUNT_STATE_PATH.read_text(encoding="utf-8")).get("userid")
    except Exception:
        return None


def read_account(d):
    """Wait for one stable UI/XP pair. Only legacy pages need the profile tab."""
    start = time.monotonic()
    sample = since = None
    opened = False
    try:
        while time.monotonic() - start < 38.5:
            try:
                root = ET.fromstring(d.dump_hierarchy())
            except (OSError, ET.ParseError):
                sample = since = None
                time.sleep(.5)
                continue
            uid, xp = course_ui.user_id(root), course_ui.header_xp(root)
            header = course_ui.field(root, 'headerUserId') is not None
            now = time.monotonic()
            if sample != (uid, xp):
                sample, since = (uid, xp), now
            if uid and xp is not None and now - since >= (4 if xp == 0 else .7):
                log("👤 已核对账号及经验：" + ("右上角 UI" if header else "旧版个人页"))
                return sample
            if not header and not uid and not opened and now - start > 2:
                opened = click_bottom_tab(d, "我的")
            time.sleep(.2)
    except Exception as e:
        log(f"⚠️ 读取账号 UserID 失败: {e}")
    finally:
        if opened:
            click_bottom_tab(d, TEXT_PRACTICE_TAB)
    return None, None


def check_account_change(uid) -> bool:
    """启动时检测企业微信账号是否变更；变更则自动重置今日计数与进度。
    读不到 UserID 时不动作（保守）。返回是否发生了重置。"""
    try:
        saved = json.loads(ACCOUNT_STATE_PATH.read_text(encoding="utf-8")).get("userid")
    except Exception:
        saved = None
    if not uid:
        log("⚠️ 未能读到账号 UserID，跳过换账号自动检测")
        return False
    changed = saved is not None and uid != saved
    if changed:
        # 进度/计数已按 UserID 分文件，各账号独立；只有全新 UserID（无自己
        # 的文件）才从零开始，不再互相重置。
        log(f"👤 账号变更 {saved} → {uid}，加载该账号自己的进度与计数文件")
    else:
        log(f"👤 当前账号: {uid}" + ("（首次记录）" if saved is None else ""))
    try:
        ACCOUNT_STATE_PATH.write_text(
            json.dumps({"userid": uid}, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        log(f"⚠️ 保存账号状态失败: {e}")
    return changed


class AccountChanged(Exception):
    pass


class AccountUnconfirmed(Exception):
    pass


def verify_header(root):
    if RUN_USER and course_ui.field(root, 'headerUserId') is not None:
        uid = course_ui.user_id(root)
        if not uid:
            raise AccountUnconfirmed('右上角账号尚未就绪，保留进度')
        if uid != RUN_USER:
            raise AccountChanged('右上角 UI 与启动账号不符，停止读课')


def read_experience(d, feedback=None) -> Optional[int]:
    global LAST_LEDGER_XP
    try:
        xml = d.dump_hierarchy()
        root = ET.fromstring(xml)
        value = course_ui.header_xp(root)
    except Exception:
        return None
    verify_header(root)
    if value is None:
        return None
    if (feedback is not None and feedback.phrase and RUN_USER
            and course_ui.user_id(root) == RUN_USER and _same_card(root, feedback.expected)
            and "评分中" not in xml and _parse_score_dump(xml) == feedback.score):
        feedback.xp_after = value
    if RUN_LEDGER is not None and RUN_LEDGER.run_id is not None:
        if LAST_LEDGER_XP is None or value > LAST_LEDGER_XP:
            RUN_LEDGER.observe(value)
            LAST_LEDGER_XP = value
    return value


def append_score_history(entry: dict):
    """记录每次运行前后的分数（经验值）。"""
    path = Path("./score_history.json")
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(history, list):
            history = []
    except Exception:
        history = []
    history.append(entry)
    try:
        path.write_text(json.dumps(history, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    except Exception as e:
        log(f"⚠️ 保存分数历史失败: {e}")


# ==============================
# 每日 AI 评分计数
# ==============================
def load_daily_score_count() -> int:
    try:
        path = _user_scoped(SCORE_STATE_PATH)
        if not path.exists() and SCORE_STATE_PATH.exists():
            path = SCORE_STATE_PATH   # 一次性迁移：沿用旧共享计数
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("date") == time.strftime("%Y-%m-%d"):
            return max(0, int(data.get("count", 0)))
    except Exception:
        pass
    return 0


def save_daily_score_count(count: int):
    try:
        _user_scoped(SCORE_STATE_PATH).write_text(
            json.dumps(
                {"date": time.strftime("%Y-%m-%d"),
                 "count": max(0, min(int(count), MAX_DAILY_AI_SCORES))},
                ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as e:
        log(f"⚠️ 保存评分计数失败: {e}")


def get_ai_score_cap_message(d) -> Optional[str]:
    try:
        for pattern in AI_SCORE_CAP_PATTERNS:
            elems = d(textMatches=pattern)
            for i in range(elems.count):
                text = (elems[i].info.get("text") or "").strip()
                if text:
                    return text
    except Exception:
        pass
    return None


def _node_bounds(node):
    match = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", node.get("bounds", ""))
    if not match:
        return None
    left, top, right, bottom = map(int, match.groups())
    return (left, top, right, bottom) if right > left and bottom > top else None


def _node_center(node):
    left, top, right, bottom = _node_bounds(node)
    return (left + right) // 2, (top + bottom) // 2


def _navigation_tree(xml):
    root = ET.fromstring(xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    nodes = []
    for node in root.iter("node"):
        if node.get("package") != APP_PACKAGE or not _node_bounds(node):
            continue
        ancestor = node
        while ancestor is not None:
            if ancestor.get("visible-to-user") == "false" or ancestor.get("enabled") == "false":
                break
            ancestor = parents.get(ancestor)
        else:
            nodes.append(node)
    return nodes, parents


def _node_within_ancestors(node, parents):
    left, top, right, bottom = _node_bounds(node)
    if left < 0 or top < 0:
        return False
    ancestor = parents.get(node)
    while ancestor is not None:
        if ancestor.tag == "node":
            bounds = _node_bounds(ancestor)
            if bounds is None or not (bounds[0] <= left < right <= bounds[2]
                                      and bounds[1] <= top < bottom <= bounds[3]):
                return False
        ancestor = parents.get(ancestor)
    return True


def _navigation_match(nodes, resource_id=None, label=None, pattern=None):
    for attribute, value in (("resource-id", resource_id), ("content-desc", label), ("text", label)):
        matches = [n for n in nodes if
                   (value is not None and n.get(attribute, "").strip() == value)
                   or (attribute != "resource-id" and pattern is not None
                       and re.fullmatch(pattern, n.get(attribute, "").strip()))]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def _navigation_tab(nodes, label):
    return _navigation_match(nodes, label=label)


def navigation_tab_snapshot(xml, label):
    nodes, parents = _navigation_tree(xml)
    node = _navigation_tab(nodes, label)
    if node is None:
        return None
    return _node_center(node) if _node_within_ancestors(node, parents) else None


def chapter_snapshot(xml, details=False):
    nodes, parents = _navigation_tree(xml)
    listing = _navigation_match(nodes, resource_id=RID_COURSE_LIST)
    if listing is None:
        return None, []
    left, top, right, bottom = _node_bounds(listing)
    ancestor = parents.get(listing)
    while ancestor is not None:
        if ancestor.tag == "node":
            bounds = _node_bounds(ancestor)
            if bounds is None:
                return None, []
            l, t, r, b = bounds
            left, top, right, bottom = max(left, l), max(top, t), min(right, r), min(bottom, b)
        ancestor = parents.get(ancestor)
    tab = _navigation_tab(nodes, TEXT_PRACTICE_TAB)
    if tab is not None:
        tab_bounds = _node_bounds(tab)
        parent = parents.get(tab)
        if parent is not None and _node_bounds(parent):
            tab_bounds = _node_bounds(parent)
        if tab_bounds[1] > top:
            bottom = min(bottom, tab_bounds[1])
    if right <= left or bottom <= top:
        return None, []
    visible = set(nodes)
    rows = []
    for card in listing:
        row = course_ui.course(card, visible)
        if row is None or not _node_within_ancestors(row.button, parents):
            continue
        start = row.button
        x1, y1, x2, y2 = _node_bounds(start)
        if left <= x1 < x2 <= right and top <= y1 < y2 <= bottom:
            rows.append((row.title, _node_center(start), row.scored, row.total) if details
                        else (row.title, _node_center(start)))
    return (left, top, right, bottom), sorted(rows, key=lambda row: row[1][1])


class CoursePopupBlocked(RuntimeError):
    pass


def course_popup_snapshot(xml):
    nodes, parents = _navigation_tree(xml)
    roots = [n for n in nodes if n.get('resource-id') == 'appRoot']
    if len(roots) != 1 or roots[0] not in parents:
        return 'unknown', None
    app = roots[0]
    visible = set(nodes)
    panels = [n for n in parents[app] if n is not app and n in visible]
    if not panels:
        return 'clear', None
    if len(panels) == 1:
        button = course_ui.dismiss_button(panels[0], visible)
        if button is not None and _node_within_ancestors(button, parents):
            return 'intro', _node_center(button)
    return 'blocked', None


def handle_course_popup(d):
    state, point = course_popup_snapshot(d.dump_hierarchy())
    if state == 'intro':
        for _ in range(3):
            if state != 'intro':
                break
            log('📖 点击课程弹窗按钮')
            tap(d, *point)
            time.sleep(0.4)
            state, point = course_popup_snapshot(d.dump_hierarchy())
            if state == 'clear':
                log('📖 已确认课程介绍关闭')
                return True
        raise CoursePopupBlocked('点击后未确认课程介绍关闭')
    if state == 'blocked':
        raise CoursePopupBlocked('发现未识别的课程遮罩，不自动确认')


def chapter_entry_snapshot(xml, target):
    nodes, parents = _navigation_tree(xml)
    sessions = [n for n in nodes if n.get("resource-id") == RID_SESSION]
    if sessions:
        if len(sessions) != 1:
            return "unknown", None
        title_node = _navigation_match([n for n in sessions[0].iter("node") if n in nodes],
                                       resource_id="courseTitle")
        if (title_node is None or not title_node.get("text", "").strip()
                or not _node_within_ancestors(title_node, parents)):
            return "unknown", None
        title = title_node.get("text").strip()
        return ("entered" if _norm_title(title) == _norm_title(target) else "wrong"), title
    _, rows = chapter_snapshot(xml)
    matches = [point for title, point in rows if title == target]
    return ("ready", matches[0]) if len(matches) == 1 else ("unknown", None)


class ChapterNavigationError(RuntimeError):
    pass


def _enter_visible_chapter(d, target):
    for attempt in range(2):
        state, value = chapter_entry_snapshot(d.dump_hierarchy(), target)
        if state == "entered":
            return value
        if state != "ready":
            raise ChapterNavigationError(f"章节定位已变化（{state}），停止点击: {target}")
        log(f"🎬 进入章节（{attempt + 1}/2）: {target}")
        tap(d, *value)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            state, value = chapter_entry_snapshot(d.dump_hierarchy(), target)
            if state == "entered":
                return value
            if state == "wrong":
                raise ChapterNavigationError(f"实际进入 {value}，不是目标 {target}，停止本轮导航")
            time.sleep(0.5)
    raise ChapterNavigationError(f"两次点击后未确认进入章节: {target}")


def list_visible_chapters(d):
    try:
        return chapter_snapshot(d.dump_hierarchy())[1]
    except Exception as exc:
        log(f"⚠️ 枚举章节失败: {exc}")
        return []


# ============================================================
# OCR 章节定位（练习页）：截图找字取坐标，所见即所点
# WebView 的 a11y bounds 不可靠（屏外行有节点、贴边行坐标退化、点击时已漂移），
# OCR 只对真实在屏的文字给出坐标，从根上消除误点/漏点。
# ============================================================
import tempfile

OCR_CHAPTER_NAV = os.environ.get("OC_NO_OCR_NAV") != "1"

# 刷分模式：一旦某题得分 > FARM_MIN_SCORE，就锁定该题反复重读评分，直到用满每日评分额度
# 开关来源优先级：环境变量 LINGO_FARM（web 后台启动注入）> 同目录 mode_config.json
# 未指定环境变量时读取本地设置。
def _load_shared_farm():
    try:
        p = Path(os.environ.get("LINGO_DATA_DIR", Path(__file__).resolve().parent)) / "mode_config.json"
        return bool(json.load(open(p, encoding="utf-8")).get("farm_mode"))
    except Exception:
        return False

FARM_MODE = ((os.environ["LINGO_FARM"] == "1") if "LINGO_FARM" in os.environ
             else _load_shared_farm())
FARM_MIN_SCORE = int(os.environ.get("LINGO_FARM_MIN", "90"))
# 锁题后若连续这么多次评分都未超过阈值，视为该题已到能力上限，放弃进入下一句
FARM_MIN_STREAK = int(os.environ.get("LINGO_FARM_STREAK", "2"))
FARM_ACTIVE = False
_OCR_ENGINE = None
_OCR_PNG = os.path.join(tempfile.gettempdir(), "ls_screen.png")
DAILY_COMPENSATED = {"date": "", "done": False}


def _ocr_norm(t: str) -> str:
    t = (t or "").lower()
    t = t.replace("（", "(").replace("）", ")").replace("：", ":")
    return re.sub(r"[\s.．·]+", "", t)


def _chapter_match(a: str, b: str) -> bool:
    a, b = _ocr_norm(a), _ocr_norm(b)
    if not a or not b:
        return False
    if a == b or a.startswith(b) or b.startswith(a):
        return True
    # 大字体设备标题换行：OCR 只配到标题尾行「Roles(人员与岗位)」，
    # 它是完整标题的子串而非前缀，包含即视为同章
    if min(len(a), len(b)) >= 10 and (a in b or b in a):
        return True
    # OCR 可能错读标题尾部中文（如 問答→周答），前 24 字符相同即视为同章；
    # 实测任意两章前 24 字符互不相同（最相近的 Useful Vocabularies 系列在 20 字符内已分叉）
    n = 24
    return len(a) >= n and len(b) >= n and a[:n] == b[:n]


def _ensure_nvidia_path():
    """CUDA DLL（cublas/cudnn/cufft 等 pip 包）所在 nvidia\\*\\bin 注入 PATH，
    import onnxruntime 前执行才找得到（onnxruntime-gpu 机器需要）。"""
    try:
        import site
        import glob
        for sp in site.getsitepackages():
            for p in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
                if p not in os.environ.get("PATH", "").split(os.pathsep):
                    os.environ["PATH"] = p + os.pathsep + os.environ["PATH"]
    except Exception:
        pass


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _OCR_ENGINE = RapidOCR(det_use_dml=True, cls_use_dml=True,
                                   rec_use_dml=True)
        except ImportError:
            # rapidocr 3.x（GPU 机）：API 不同，包一层兼容旧返回格式
            _ensure_nvidia_path()
            from rapidocr import RapidOCR
            eng = RapidOCR(params={"Det.use_cuda": True,
                                   "Cls.use_cuda": True,
                                   "Rec.use_cuda": True})
            def _call(img, _e=eng):
                r = _e(img)
                if hasattr(r, "txts"):
                    boxes = r.boxes if r.boxes is not None else []
                    txts = r.txts if r.txts is not None else []
                    scores = r.scores if r.scores is not None else []
                    return ([(b, t, float(s))
                             for b, t, s in zip(boxes, txts, scores)], None)
                return r
            _OCR_ENGINE = _call
    return _OCR_ENGINE


def _png_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            from struct import unpack
            w, hgt = unpack(">II", head[16:24])
            return (w, hgt)
    except Exception:
        pass
    return None


def _adb_screenshot_png() -> Optional[str]:
    try:
        if os.path.exists(_OCR_PNG):
            os.remove(_OCR_PNG)   # 防止 pull 失败时误读上次的坏/旧文件
        serial = current_adb_serial()
        r1 = subprocess.run(["adb", "-s", serial, "shell",
                             "screencap", "-p", "/sdcard/ls_screen.png"],
                            capture_output=True, timeout=15)
        if r1.returncode != 0:
            invalidate_adb_serial()
            return None
        subprocess.run(["adb", "-s", current_adb_serial(), "pull",
                        "/sdcard/ls_screen.png", _OCR_PNG],
                       capture_output=True, timeout=20)
        if os.path.exists(_OCR_PNG) and os.path.getsize(_OCR_PNG) > 1000:
            return _OCR_PNG
        return None
    except Exception as e:
        log(f"⚠️ ADB 截图失败: {e}")
        return None


def ocr_visible_chapters(d) -> List[Dict]:
    """OCR 当前屏幕，返回 [{"title", "start":(cx,cy), "conf"}]，按 y 排序。

    行配对：章节标题下方 40~80px 内的「开始→」即该行按钮；「N 句·英/中」
    副标题与无按钮杂项文本跳过。"""
    png = _adb_screenshot_png()
    if not png:
        return []
    try:
        result, _ = _ocr_engine()(png)
    except Exception as e:
        log(f"⚠️ OCR 推理失败: {e}")
        return []
    items = []
    for box, text, conf in (result or []):
        text = (text or "").strip()
        if not text:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append((text, float(conf),
                      (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2))
    starts = [(cx, cy) for t, c, cx, cy in items if TEXT_CHAPTER_START in t]
    out = []
    for t, c, cx, cy in items:
        if TEXT_CHAPTER_START in t or re.match(r"^\d+\s*句", t):
            continue
        if len(_ocr_norm(t)) < 6:
            continue
        cand = [s for s in starts if -40 < s[1] - cy < 80]
        if cand:
            sx, sy = min(cand, key=lambda s: abs(s[1] - cy))
            out.append({"title": t, "start": (sx, sy), "conf": c})
    out.sort(key=lambda r: r["start"][1])
    return out


def swipe_one_row(d, distance_frac=0.24, direction="up"):
    """小步滑动约 2 个章节行的距离（OCR 导航专用，不需要每次划到底加载全部）。
    direction="up" 露出下方章节；"down" 露出上方章节。"""
    reg = scrollable_region(d)
    if reg:
        x, top, bo = reg
        hgt = bo - top
        cy = top + hgt * 0.62
        dy = -hgt * distance_frac if direction == "up" else hgt * distance_frac
        d.shell(f"input swipe {int(x)} {int(cy)} {int(x)} {int(cy + dy)} 400")
    else:
        swipe_down(d) if direction == "down" else swipe_up(d)
    time.sleep(1.0)


def _pick_eligible_row(d, rows, progress: dict):
    """在 OCR 行中按屏幕顺序选第一个可练习章节；无则返回 None。"""
    dump_titles = [t for t, _c in list_visible_chapters(d)]
    for r in rows:
        t = r["title"]
        if not ("(" in t or "（" in t):
            continue   # OCR 只认带括号的标准标题，避免杂项误匹配
        for dump_t in dump_titles:
            if _chapter_match(dump_t, t):
                t = dump_t   # 用 dump 的完整标题（OCR 可能截断/错字）
                break
        if chapter_eligible(progress, t):
            return r, t
    return None


def enter_chapter_from_ocr(d, progress: dict, max_moves=14):
    return False, None


def swipe_down(d):
    region = scrollable_region(d)
    if region is None:
        return False
    x, top, bottom = region
    height = bottom - top
    d.shell(f"input swipe {x} {int(top + height * .25)} {x} {int(top + height * .8)} 600")
    return True


def _scroll_course_edge(d, max_swipes=100, bottom=True):
    previous = None
    stable = 0
    scan = course_ui.RatingScan(RUN_USER) if bottom and RUN_LEDGER is not None else None
    for attempt in range(max_swipes + 1):
        xml = d.dump_hierarchy()
        root = ET.fromstring(xml)
        verify_header(root)
        region, rows = chapter_snapshot(xml)
        if region is None or not rows:
            raise ChapterNavigationError("无法确认课程列表，停止滑动")
        if scan is not None:
            scan.add(root)
        stable = stable + 1 if rows == previous else 0
        # Do not publish the first missed swipe as the end of the catalog.
        if stable >= (2 if scan and scan.continuous else 1):
            if scan and scan.save(RUN_LEDGER, log):
                return scan
            return None
        if attempt == max_swipes or not (swipe_up(d) if bottom else swipe_down(d)):
            break
        previous = rows
        time.sleep(1)
    raise ChapterNavigationError("到达列表边界的滑动次数已达上限")


def scroll_to_bottom(d, max_swipes=100):
    return _scroll_course_edge(d, max_swipes, bottom=True)


def _norm_title(t: str) -> str:
    return re.sub(r"[\s.．·]+$", "", t or "").lower()


RUN_ENTER_ATTEMPTS = {}
LAST_SCAN_SKIPPED = {"n": 0}
LAST_SCAN_SEEN = {"n": 0}          # 最近一轮扫描成功枚举到的不同章节数
MIN_ENUMERATE_FOR_RESET = 8        # 枚举不足此数不允许判定"全部完成"


def bring_row_into_view(d, key: str):
    """目标行若被顶部横幅遮挡（实测 y < 滚动容器上边界时点击无效），
    下滑小半页把它移入可视区，返回重新定位后的 (cx, cy)；找不到返回 None。"""
    reg = scrollable_region(d)
    if not reg:
        return None
    x, top, bot = reg
    hgt = bot - top
    d.shell(f"input swipe {int(x)} {int(top + hgt * 0.35)} {int(x)} {int(top + hgt * 0.62)} 400")
    time.sleep(1)
    for t2, (cx2, cy2) in list_visible_chapters(d):
        if _norm_title(t2) == key:
            return cx2, cy2
    return None


def wait_session_entered(d, timeout=8.0, poll=2.0) -> bool:
    """点击章节后轮询等待会话页出现。

    单次 exists 会误判"点击无反应"，故循环轮询；
    循环内只查 session（current_page_type 每轮 4 次 dump 太慢，会吃掉超时）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if exists(d, resourceIdMatches=RID_SESSION):
            return True
        time.sleep(poll)
    return False


def enter_chapter_reverse(d, progress: dict, max_scroll=100) -> Optional[str]:
    return _scan_chapters(d, progress, max_scroll, reverse=True)


def _scan_chapters(d, progress, max_scroll, reverse=False):
    LAST_SCAN_SKIPPED["n"] = 1
    LAST_SCAN_SEEN["n"] = 0
    if not goto_course_list(d):
        raise ChapterNavigationError("未确认课程列表，停止本轮导航")
    _scroll_course_edge(d, bottom=reverse)
    previous = None
    seen = set()
    for scan in range(max_scroll + 1):
        region, rows = chapter_snapshot(d.dump_hierarchy())
        if region is None or not rows:
            raise ChapterNavigationError("无法可靠枚举章节，不视为全部完成")
        seen.update(title for title, _ in rows)
        LAST_SCAN_SEEN["n"] = len(seen)
        ordered = list(reversed(rows)) if reverse else rows
        target = next((title for title, _ in ordered if chapter_eligible(progress, title)), None)
        if target is not None:
            return _enter_visible_chapter(d, target)
        if rows == previous:
            if len(seen) < MIN_ENUMERATE_FOR_RESET:
                raise ChapterNavigationError("枚举章节不足，不视为全部完成")
            LAST_SCAN_SKIPPED["n"] = 0
            return None
        if scan == max_scroll:
            break
        previous = rows
        if not (swipe_down(d) if reverse else swipe_up(d)):
            break
        time.sleep(1)
    raise ChapterNavigationError("章节扫描次数已达上限，不视为全部完成")


def _all_courses(d, *, from_top=False):
    xml = d.dump_hierarchy()
    verify_header(ET.fromstring(xml))
    nodes, parents = _navigation_tree(xml)
    filters = _navigation_match(nodes, resource_id="courseFilters")
    if from_top and filters is None:
        _scroll_course_edge(d, bottom=False)
        xml = d.dump_hierarchy()
        verify_header(ET.fromstring(xml))
        nodes, parents = _navigation_tree(xml)
        filters = _navigation_match(nodes, resource_id="courseFilters")
    if filters is not None:
        all_tab = _navigation_match([n for n in filters.iter('node') if n in nodes], label="全部")
        if all_tab is None or not _node_within_ancestors(all_tab, parents):
            raise ChapterNavigationError("不能确认全部课程筛选")
        tap(d, *_node_center(all_tab))
        for _ in range(4):
            time.sleep(.7)
            xml = d.dump_hierarchy()
            verify_header(ET.fromstring(xml))
            rows = chapter_snapshot(xml, details=True)[1]
            if rows and all(row[2] is not None for row in rows):
                return True
        raise ChapterNavigationError("课程或评分进度尚未就绪")
    rows = chapter_snapshot(xml, details=True)[1]
    if not rows:
        raise ChapterNavigationError("课程或评分进度尚未就绪")
    return any(row[2] is not None for row in rows)


def _rated_pages(d, max_scroll, from_bottom, refresh_title=None):
    previous = None
    for step in range(max_scroll + 1):
        xml = d.dump_hierarchy()
        root = ET.fromstring(xml)
        verify_header(root)
        _, rows = chapter_snapshot(xml, details=True)
        if not rows or any(row[2] is None for row in rows):
            raise ChapterNavigationError("评分进度不完整")
        if rows == previous:
            return
        if previous and not ({r[0] for r in rows} & {r[0] for r in previous}):
            raise ChapterNavigationError("滚动后章节不连续，重新定位")
        if refresh_title and any(_norm_title(r[0]) == _norm_title(refresh_title) for r in rows):
            # The return to the list can resume below the chapter just practised.
            page = course_ui.RatingScan(RUN_USER)
            page.add(root)
            page.continuous = False
            page.save(RUN_LEDGER, log)
        yield rows
        previous = rows
        if step == max_scroll or not (swipe_down(d) if from_bottom else swipe_up(d)):
            break
        time.sleep(.7)
    raise ChapterNavigationError("未确认课程列表边界")


def _defer_chapter(progress, title):
    """保留已评句子。补读仍失败时把该章移到队尾，让其他待补章节先读。"""
    queue = progress.setdefault("deferred_chapters", [])
    if title in queue:
        queue.remove(title)
        progress["deferred_retries"] = progress.get("deferred_retries", 0) + 1
    else:
        progress["deferred_retries"] = 0
    queue.append(title)


def _retry_target(progress, pending, completed):
    """只在完整扫描后调用。整队补读仍失败时，穿插一章已完成的课，再回来。"""
    queue = progress.get("deferred_chapters", [])
    remaining = [title for title in queue if title in pending]
    if remaining != queue:
        progress["deferred_chapters"] = remaining
        progress["deferred_retries"] = 0
    if not remaining:
        return None
    if completed and progress.get("deferred_retries", 0) >= len(remaining):
        last = progress.get("last_review")
        index = completed.index(last) + 1 if last in completed else 0
        return completed[index % len(completed)]
    return remaining[0]


def _rated_target(d, progress, max_scroll):
    """从下往上优先找未开始、部分完成的章节，最后按暂缓顺序补读。"""
    _scroll_course_edge(d, max_scroll, bottom=True)
    deferred = set(progress.get("deferred_chapters", []))
    pending = set()
    completed = []
    target = None
    seen = {}
    for rows in _rated_pages(d, max_scroll, True):
        for title, _, scored, total in reversed(rows):
            if title in seen:
                if seen[title] != (scored, total):
                    raise ChapterNavigationError("扫描期间评分进度发生变化")
                continue
            seen[title] = scored, total
            if ONLY_NON_BEGINNER and re.search("Beginner", title, re.I):
                continue
            if scored == total:
                completed.append(title)
            elif title in deferred:
                pending.add(title)
            elif scored == 0:
                return title, scored, total
            elif target is None:
                target = title
    LAST_SCAN_SEEN["n"] = len(seen)
    if len(seen) < MIN_ENUMERATE_FOR_RESET:
        raise ChapterNavigationError("枚举章节不足，不视为全部完成")
    if not target and deferred:
        target = _retry_target(progress, pending, completed[::-1])
    if not target and progress.get("rating_phase") != "ordered":
        # Once the last missing score is in, start a fresh top-to-bottom pass.
        progress.update(_new_progress(), scored_sentences={}, rating_phase="ordered")
        save_progress(progress)
        log(f"📚 {len(seen)} 章均已评分，按列表顺序从头读课")
    for rows in _rated_pages(d, max_scroll, False):
        for title, _, scored, total in rows:
            if seen.get(title) != (scored, total):
                raise ChapterNavigationError("重新定位时评分进度发生变化")
            if (title == target if target else chapter_eligible(progress, title)):
                return title, scored, total
    if target:
        raise ChapterNavigationError("无法重新定位待补评分的章节")
    LAST_SCAN_SKIPPED["n"] = 0
    return None


def enter_chapter(d, progress: dict, max_scroll=100) -> Optional[str]:
    if not goto_course_list(d):
        raise ChapterNavigationError("未确认课程列表")
    rated = _all_courses(d, from_top=RUN_LEDGER is not None and not RUN_LEDGER.has_inventory)
    if FARM_MODE or NO_SCORE or not rated:
        progress.pop("rating_phase", None)
        return _scan_chapters(d, progress, max_scroll, reverse=REVERSE_ORDER and not FARM_MODE)
    LAST_SCAN_SKIPPED["n"] = 1
    result = _rated_target(d, progress, max_scroll)
    if not result:
        return None
    title, scored, total = result
    queue = progress.get("deferred_chapters", [])
    action = "顺序读课"
    if scored < total:
        action = "返回补读" if title in queue else ("尚未开始" if scored == 0 else "补评分")
        progress["rating_phase"] = "missing"
        progress["rating_before"] = scored
        progress["done_chapters"] = [t for t in progress["done_chapters"] if t != title]
    elif queue:
        action = "暂缓章节已补读一轮，穿插复习"
        progress["rating_phase"] = "review"
    if (scored == 0 and title not in queue) or progress.get("rating_phase") == "review":
        for key in ("questions", "scored_sentences", "skipped_sentences"):
            progress.get(key, {}).pop(title, None)
    if scored < total or queue:
        save_progress(progress)
    log(f"📚 {action} · 已评分 {scored}/{total} · {title}")
    _enter_visible_chapter(d, title)
    return title


# ==============================
# 录音 + AI 评分
# ==============================
def _dismiss_mic_permission(d) -> bool:
    """处理点录音后的麦克风授权弹窗。两种形态：
    1) 小程序 H5 网页层弹窗（「xxx 想要获取您的麦克风」）：焦点仍在企微
       窗口内，UI 层级里可直接看到「允许」按钮；
    2) HyperOS permissioncontroller 系统弹窗（约 1~2s 后才抢到焦点，
       u2 dump 里经常残缺）：用 mCurrentFocus 轮询判断，截图 OCR 找按钮。"""
    # H5 网页层弹窗：「不允许 | 允许」
    try:
        el = d(text="允许", packageName=APP_PACKAGE)
        if el.exists:
            el.click()
            time.sleep(1.5)
            if not d(text="允许", packageName=APP_PACKAGE).exists:
                log("🔑 H5 麦克风弹窗已自动点「允许」")
                return True
            el.click(timeout=3)   # 首次没点上，重试一次
            log("🔑 H5 麦克风弹窗已自动点「允许」(重试)")
            return True
    except Exception:
        pass
    try:
        for _ in range(4):
            focus = d.shell("dumpsys window | grep mCurrentFocus").output or ""
            if "permissioncontroller" in focus:
                break
            time.sleep(1)
        else:
            return False
        png, seen = None, []
        for attempt in range(3):
            png = _adb_screenshot_png()
            if not png:
                time.sleep(1)
                continue
            try:
                result, _ = _ocr_engine()(png)
            except Exception as e:
                log(f"⚠️ 权限弹窗 OCR 失败: {e}")
                time.sleep(1)
                continue
            cand = []
            for box, text, conf in (result or []):
                t = (text or "").strip()
                if not t or conf < 0.4:
                    continue
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                if any(k in t for k in ("仅在使用中允许", "本次使用允许",
                                        "始终允许")) or (t == "允许"):
                    cand.append((cx, cy, t))
                elif "允许" in t:
                    seen.append(t)   # 记录近似识别，便于排查
            if cand:
                cand.sort(key=lambda v: v[1])   # 最上方按钮=仅在使用中允许
                px, py, t = cand[0]
                tap(d, px, py)
                time.sleep(1.5)
                log(f"🔑 麦克风权限弹窗已自动点「{t}」")
                return True
            time.sleep(1)
        try:
            if png:
                import shutil
                shutil.copy(png, "debug/perm_dbg.png")
            log(f"⚠️ 权限弹窗未识别到授权按钮（近似文本: {seen}）")
        except Exception:
            log("⚠️ 权限弹窗已出现但未识别到授权按钮")
        return False
    except Exception:
        return False


# 会话级缓存：确认一次「无授权弹窗挡路」后，后续题目跳过探测（每题省 4~6s）。
# 重启小程序后重置，下次进程启动也会重新探测第一题。
MIC_PERMISSION_OK = {"confirmed": False}


def _same_card(root, expected):
    title, q, counter = expected
    return (_norm_title(course_ui.label(course_ui.field(root, 'courseTitle'))) == _norm_title(title)
            and course_ui.label(course_ui.field(root, RID_QUESTION)) == q.strip()
            and course_ui.label(course_ui.field(root, RID_COUNTER)).replace(' ', '') == f'{counter[0]}/{counter[1]}')


class CardFeedback:
    """只在本次答题中保留原题的旧分，不从跨题的 LAST_SCORE_VALUE 推断。"""
    def __init__(self, expected):
        self.expected = expected
        # 重进章节会打乱题号。仅同一账号、同章、同句可沿用重录档位。
        self.audio_key = (RUN_USER, expected[0], sanitize_text(expected[1]))
        self.score = None
        self.submitted = False
        self.phrase = None
        self.xp_before = self.xp_after = None

    def before_record(self, xml):
        # 续读时也可能直接停在有反馈的题目。只取按录音键之前核对过的同一帧。
        self.xp_before = course_ui.header_xp(ET.fromstring(xml)) if self.phrase else None
        self.xp_after = None
        shown = _parse_score_dump(xml)
        if shown is not None:
            if self.score is not None and self.score != shown:
                raise ScorePending("重录前本题分数已变化，保留现场")
            self.score = shown

    def before_submit(self, xml):
        # _score_retry_point 已核对原账号和原题。补点前经验有变化也不能单独归因。
        if self.xp_before is not None and course_ui.header_xp(ET.fromstring(xml)) != self.xp_before:
            self.xp_before = None

    def can_leave(self, root, xml, score):
        if not RUN_USER or course_ui.user_id(root) != RUN_USER or not _same_card(root, self.expected):
            return False
        # 已经提交过的重录，明确报错后还要复核按钮，防止错过迟到的同分结果。
        return score == self.score and (
            not self.submitted or _score_retry_point(xml, self.expected, self.score) is not None)


def _record_controls(xml, expected, previous_score=None):
    """一份页面快照返回本题的录音状态、录音键中心、可用的评分键中心。"""
    root = ET.fromstring(xml)
    verify_header(root)
    unknown = ('unknown', None, None)
    if ((RUN_USER and course_ui.user_id(root) != RUN_USER)
            or not _same_card(root, expected) or course_popup_snapshot(xml)[0] != 'clear'):
        return unknown
    if '评分中' in xml:
        raise ScorePending("当前题仍在评分，不能开始新录音")
    nodes, parents = _navigation_tree(xml)

    def button(rid):
        node = _navigation_match(nodes, resource_id=rid)
        if (node is not None and node.get('enabled') == 'true'
                and node.get('clickable') == 'true' and _node_within_ancestors(node, parents)):
            return node

    record = button(RID_RECORD)
    if record is None:
        return unknown
    label = re.sub(r'\s+', '', course_ui.label(record)).replace('錄', '录')
    if '准备中' in label or '準備中' in label:
        return 'preparing', None, None
    if label.startswith((TEXT_RECORDING, '停止录音', '结束录音')):
        remaining = re.search(r'(\d+)(?:s|秒)$', label, re.I)
        if remaining and int(remaining[1]) <= 2:
            # 倒计时将尽，等待自动停止，避免点击落到下一次录音。
            return 'finishing', None, None
        return 'recording', _node_center(record), None
    if not re.fullmatch(r'[●⏺🔴]?\ufe0f?(?:开始|重新)?录音', label):
        return unknown
    shown = _parse_score_dump(xml)
    if previous_score is not None and shown is not None and shown != previous_score:
        raise ScorePending("提交前本题分数已变化，保留现场，不重复提交")
    score = button(RID_SCORE)
    # 重录不会清除上轮的反馈。只有确认过本轮录音开始的调用方才传入旧分。
    if (score is not None and button('btnPlayback') is not None
            and (shown is None or shown == previous_score)):
        return 'ready', _node_center(record), _node_center(score)
    return 'idle', _node_center(record), None


def _wait_record(d, expected, wanted, timeout, previous_score=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        before = time.monotonic()
        try:
            xml = d.dump_hierarchy()
        except Exception:
            time.sleep(RECORD_CHECK_INTERVAL)
            continue
        # 无线 ADB 有时会卡十几秒，此时录音可能已自动结束，丢弃旧画面。
        if time.monotonic() - before <= 2:
            try:
                state, point, _ = _record_controls(xml, expected, previous_score)
            except ET.ParseError:
                state, point = 'unknown', None
            if state in wanted:
                return state, point, xml
        time.sleep(RECORD_CHECK_INTERVAL)
    return 'unknown', None, None


def start_record(d, expected, feedback=None, first_check=RECORD_FIRST_CHECK) -> bool:
    """每次只从确定的空闲态点录音，准备中不补点。"""
    requested = False
    for attempt in range(3):
        state, point, xml = _wait_record(d, expected, ('idle', 'ready', 'recording'), RECORD_START_TIMEOUT)
        if state == 'recording' and not requested:
            # 进题时已有一段意外开始的录音，不能拿来播放或交分。
            log("⚠️ 进题时已有录音，等待它自动结束")
            state, point, xml = _wait_record(d, expected, ('idle', 'ready'), 18)
        if state in ('idle', 'ready'):
            if feedback is not None:
                feedback.before_record(xml)
            tap(d, *point)
            requested = True
            log(f"🎙️ 已请求录音（{attempt+1}/3），等待确认")
            time.sleep(first_check)
            state, _, _ = _wait_record(d, expected, ('recording',), RECORD_START_TIMEOUT)
            if state != 'recording' and not MIC_PERMISSION_OK['confirmed']:
                # 允许麦克风后小程序可能已经开始录音，先复查再决定是否需要重按。
                if _dismiss_mic_permission(d):
                    state, _, _ = _wait_record(d, expected, ('recording',), RECORD_START_TIMEOUT)
        if state == 'recording':
            MIC_PERMISSION_OK['confirmed'] = True
            log("⏺️ 已确认本题录音中")
            return True
    return False


def stop_record(d, expected, previous_score=None) -> bool:
    """只有当前仍显示录音中才点停止。已自动停止时只检查回放和评分。"""
    state, point, _ = _wait_record(d, expected, ('recording', 'idle', 'ready'),
                                   RECORD_FINISH_TIMEOUT, previous_score)
    if state == 'recording':
        tap(d, *point)
    if state != 'ready':
        state, _, _ = _wait_record(d, expected, ('ready',), RECORD_FINISH_TIMEOUT, previous_score)
    if state == 'ready':
        log("⏹️ 已确认录音结束，回放和评分可用")
        return True
    return False


class ScorePending(Exception):
    """A submission is still pending. Do not click Next or submit a duplicate."""


class ChapterDeferred(Exception):
    """当前章暂时无进展，可以安全离开，保留未完成状态。"""


class ScoreRecoveryNeeded(Exception):
    """已确认连续评分失败，先重开小程序再继续本章。"""
    def __init__(self, last_card=False, previous=None):
        super().__init__("连续三次评分失败")
        self.last_card = last_card
        self.previous = previous


class RecordingFailed(Exception):
    """没有可确认的完整录音，不能播放下一句或提交现有录音。"""
    def __init__(self, message, previous=None):
        super().__init__(message)
        self.previous = previous


class ScoreFailureStreak:
    """进程内按提交计数。同章重开后仍没出分，就让原有的换题、暂缓逻辑接手。"""
    def __init__(self):
        self.failed_recordings = {}
        self.reset()

    def reset(self):
        self.count = 0
        self.reopened = None

    def note_failed_recording(self, key):
        # 原录音的三次提交都明确报错才算一段；其他题出分不影响这句的重录档位。
        self.failed_recordings[key] = min(2, self.failed_recordings.get(key, 0) + 1)

    def failed(self, title, counter, previous=None):
        if self.reopened == title:
            return
        self.reopened = None
        self.count += 1
        log(f"⚠️ 连续评分失败 {self.count}/3")
        if self.count >= 3:
            self.count = 0
            self.reopened = title
            raise ScoreRecoveryNeeded(last_card=counter[0] == counter[1], previous=previous)


SCORE_FAILURES = ScoreFailureStreak()


def _score_tap(d, point):
    # uiautomator2 的 last_toast 会跨题保留。清除失败时只信页面节点。
    try:
        native = d.toast.reset() is not False
    except Exception:
        native = False
    try:
        tap(d, *point)
    except Exception as exc:
        raise ScorePending("点击评分时设备通信异常，无法确认是否已提交") from exc
    return native


def _score_retry_point(xml, expected, previous_score=None):
    """只允许在原账号、原题、录音可回放且评分按钮已恢复的页面补点。"""
    return _record_controls(xml, expected, previous_score)[2]


def _score_messages(root):
    # 部分系统的短提示是 appRoot 的同级 TextView，不能只查 result 区。
    for n in root.iter('node'):
        if n.get('visible-to-user') == 'false' or n.get('package', APP_PACKAGE) != APP_PACKAGE:
            continue
        for text in (n.get('text'), n.get('content-desc')):
            if text and ('评' in text or '評' in text or '上限' in text):
                yield text


def _same_score_finished(root, xml, expected, button):
    """同分时额外核实评分键已禁用、录音已停止、回放仍可用。"""
    playback = course_ui.field(root, 'btnPlayback')
    return (button is not None and button.get('enabled') == 'false'
            and playback is not None and playback.get('enabled') == 'true'
            and _record_controls(xml, expected)[0] == 'idle')


def _wait_for_score(d, native, expected, previous_score):
    """一次提交只结算一次。先处理上限和分数，再等旧提示消失及按钮恢复。"""
    start = time.monotonic()
    next_probe = start + .5
    saw_analyzing = False
    same_result_probes = 0
    no_signal = 0
    failure = None
    while time.monotonic() < start + SCORE_RESULT_WAIT:
        cap = get_ai_score_cap_message(d)
        if cap:
            return None, cap, None, None
        if time.monotonic() < next_probe:
            time.sleep(SCORE_TOAST_POLL_INTERVAL)
            continue
        if native:
            try:
                toast = d.last_toast
            except Exception:
                native = False
                toast = None
            if isinstance(toast, str) and any(re.search(p, toast) for p in AI_SCORE_CAP_PATTERNS):
                return None, toast, None, None
            failure = course_ui.score_failure(toast) or failure
        try:
            xml = d.dump_hierarchy()
            root = ET.fromstring(xml)
        except Exception:
            same_result_probes = 0
            time.sleep(SCORE_TOAST_POLL_INTERVAL)
            continue
        verify_header(root)
        try:
            SCORE_PROBE_PATH.write_text(xml, encoding="utf-8")
        except OSError:
            pass
        next_probe = time.monotonic() + SCORE_PROBE_DELAY
        visible_failure = None
        for text in _score_messages(root):
            if '上限' in text and any(re.search(p, text) for p in AI_SCORE_CAP_PATTERNS):
                return None, text, None, None
            visible_failure = course_ui.score_failure(text) or visible_failure
        failure = visible_failure or failure
        if "评分中" in xml:
            if (not RUN_USER or course_ui.user_id(root) == RUN_USER) and _same_card(root, expected):
                saw_analyzing = True
            no_signal = same_result_probes = 0
            continue
        score = _parse_score_dump(xml)
        button = course_ui.field(root, RID_SCORE)
        if score is not None:
            if (RUN_USER and course_ui.user_id(root) != RUN_USER) or not _same_card(root, expected):
                no_signal = same_result_probes = 0
                continue
            if score != previous_score:
                return score, None, None, None
            # 提交前评分键可点，成功后禁用。旧分仍在且可点不能算成功，也
            # 不能仅凭旧分补点。快速同分可能看不到「评分中」，等禁用态稳定。
            if not failure:
                no_signal = 0
                if _same_score_finished(root, xml, expected, button):
                    same_result_probes += 1
                    if saw_analyzing or same_result_probes >= SCORE_SAME_RESULT_PROBES:
                        log("📊 本次与上次同分，已确认评分结束")
                        return score, None, None, None
                else:
                    same_result_probes = 0
                continue
        same_result_probes = 0
        if button is None or button.get('enabled') != 'true':
            no_signal = 0
            continue
        no_signal += 1
        if visible_failure or no_signal < SCORE_NO_SIGNAL_PROBES:
            continue
        # 已回到可再次提交的状态，稳定无新分数，按本次提交的提示处理。
        return None, None, failure or ('no_result' if saw_analyzing else None), xml
    raise ScorePending("等待评分超时，未确认提交结果，不重复录音或翻题")


def click_score(d, expected, feedback=None) -> Tuple[bool, Optional[str]]:
    """同一录音最多点击三次。只有明确的 WebSocket 失败可以触发第二次补点。"""
    LAST_SCORE_VALUE["v"] = None
    previous_score = feedback.score if feedback is not None else None
    xml = d.dump_hierarchy()
    point = _score_retry_point(xml, expected, previous_score)
    if point is None:
        return False, None
    if feedback is not None:
        feedback.before_submit(xml)
    native = _score_tap(d, point)
    if feedback is not None:
        feedback.submitted = True
    log("📊 已点击评分")
    websocket_errors = 0
    for attempt in range(3):
        score, cap, failure, xml = _wait_for_score(d, native, expected, previous_score)
        if cap:
            return True, cap
        if score is not None:
            LAST_SCORE_VALUE["v"] = score
            if feedback is not None and not (feedback.phrase and score < 60):
                SCORE_FAILURES.failed_recordings.pop(feedback.audio_key, None)
            SCORE_FAILURES.reset()
            return True, None
        point = _score_retry_point(xml, expected, previous_score)
        if point is None:
            log("⚠️ 无法确认原题录音或可用的评分按钮，不补点")
            break
        if failure == 'websocket':
            websocket_errors += 1
            if websocket_errors == 3 and feedback is not None:
                SCORE_FAILURES.note_failed_recording(feedback.audio_key)
                if feedback.phrase:
                    PHRASES.reject(feedback)
                else:
                    # 所有候选耗尽、整句兜底也失败后，下一轮可重新选段。
                    PHRASES.tried.pop(feedback.audio_key, None)
        elif failure == 'failed' and feedback is not None and feedback.phrase:
            PHRASES.reject(feedback)
        if failure:
            SCORE_FAILURES.failed(expected[0], expected[2], feedback)
        if failure == 'websocket' and attempt < 2:
            log(f"🔁 腾讯 WebSocket 评分未返回结果，沿用录音补点评分（{attempt+1}/2）")
        elif not failure and attempt == 0:
            log("🔁 连续 4 次探测无「评分中」无分数，重做一次评分")
        else:
            break
        if feedback is not None:
            feedback.before_submit(xml)
        native = _score_tap(d, point)
    return True, None


SCORE_LOG_PATH = Path("./score_log.json")
SCORE_PROBE_PATH = Path("./score_probe.xml")
LAST_SCORE_VALUE = {"v": None}
SCORE_PROBE_DELAY = 1.0
SCORE_RESULT_WAIT = 95.0
SCORE_NO_SIGNAL_PROBES = 4
SCORE_SAME_RESULT_PROBES = 3


def _parse_score_dump(x: str) -> Optional[int]:
    """从 UI dump 解析 AI 评分结果（反馈卡片：总分：95 / 发音：91 …）。"""
    m = re.search(r"总分[：:]\s*(\d{1,3})", x)
    if not m:
        m = re.search(r'text="(\d{1,3})%?"[^>]*resource-id="[^"]*(?:score|Score)[^"]*"', x)
    if m:
        v = int(m.group(1))
        if 0 <= v <= 100:
            return v
    return None


def append_score_log(chapter: str, q: str, score: Optional[int]):
    try:
        log_data = json.loads(SCORE_LOG_PATH.read_text(encoding="utf-8"))
        if not isinstance(log_data, list):
            log_data = []
    except Exception:
        log_data = []
    log_data.append({
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "chapter": chapter,
        "sentence": q,
        "score": score,
    })
    try:
        SCORE_LOG_PATH.write_text(
            json.dumps(log_data, ensure_ascii=False, indent=0), encoding="utf-8")
    except Exception as e:
        log(f"⚠️ 写 score_log 失败: {e}")


# ==============================
# 章节内：读题 + 下一题
# ==============================
def read_counter(d) -> Optional[Tuple[int, int]]:
    t = get_text(d, resourceIdMatches=RID_COUNTER)
    if not t:
        return None
    m = re.match(r"(\d+)\s*/\s*(\d+)", t)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def is_summary_visible(d) -> bool:
    # u2 的 resourceIdMatches 查询对该 WebView 的 summary 节点恒为 False，
    # 必须用 dump_hierarchy 字符串检测（实测 xpath/dump 可见、findObject 不可见）
    try:
        x = d.dump_hierarchy()
    except Exception:
        return False
    return ("练习总结" in x or "smCards" in x or "smAvg" in x
            or re.search(r'resource-id="[^"]*/summary"', x) is not None)


def is_summary_visible_u2(d) -> bool:
    return (exists(d, resourceIdMatches=RID_SUMMARY)
            or exists(d, resourceIdMatches="smAvg")
            or exists(d, resourceIdMatches="smCards"))


def dump_summary_candidates(d):
    """无响应时打印当前页所有非空 rid，便于确认总结页真实 resource-id。"""
    try:
        rids = set()
        for el in d.xpath('//*[@resource-id!=""]').all():
            rid = el.attrib.get("resource-id", "")
            if rid:
                rids.add(rid.split("/")[-1])
        log("🔍 当前页 resource-id: " + ", ".join(sorted(rids)))
    except Exception as e:
        log(f"🔍 dump 失败: {e}")


class ScoreCapReached(Exception):
    """今日 AI 评分达到每日上限。"""


class SpeakerOffline(Exception):
    """连续多题 0 分：大概率扬声器离线，AI 听不到播放的句子。"""


class NextDisabled(ChapterNavigationError):
    pass


def advance_card(d, title, q, counter):
    deadline = time.monotonic() + 5
    while True:
        xml = d.dump_hierarchy()
        root = ET.fromstring(xml)
        verify_header(root)
        if (not _same_card(root, (title, q, counter)) or TEXT_RECORDING in xml
                or '准备中' in xml or course_popup_snapshot(xml)[0] in ('blocked', 'intro') or "评分中" in xml):
            return False
        button = course_ui.field(root, RID_BTN_NEXT)
        if button is None:
            return False
        if button.get("enabled") != "false" or counter[0] == counter[1]:
            return click_element(d, wait=.5, resourceIdMatches=RID_BTN_NEXT)
        if time.monotonic() >= deadline:
            raise NextDisabled("下一题按钮持续禁用")
        time.sleep(.4)


def answer_one_question(d, player: AudioPlayer, counter, progress: dict) -> Optional[str]:
    """本题：TTS→录音→播放→停→评分，并记录进度。

    返回题目文本（None 表示没读到题目）。评分成功计入每日计数与逐题进度。
    今日已评分的题只朗读不评分。达到每日上限抛 ScoreCapReached。
    """
    q = get_text(d, resourceIdMatches=RID_QUESTION)
    if not q:
        return None
    if NO_SCORE and is_seen(q):
        log(f"⏩ 已读过，跳过: {q}")
        return q
    title = progress["_title"]
    rated = not FARM_MODE and not NO_SCORE and progress.get("rating_phase") in ("missing", "ordered", "review")
    if rated and q.strip() in progress.get("scored_sentences", {}).get(title, []):
        log(f"⏩ 本轮已评分，按句子跳过: {q}")
        return q
    try:
        audio_path = get_or_create_tts(q)
    except Exception as e:
        log(f"❌ TTS 生成失败: {e}")
        return q

    if NO_SCORE:
        log(f"🔊 朗读（本次不评分）: {q}")
        try:
            player.play_blocking(audio_path)
        except Exception as e:
            log(f"❌ 播放失败: {e}")
        mark_seen(q)
        return q

    # 跳过状态按句子文本判定（乱序下题号会变，文本才可靠）
    skipped = is_sentence_skipped(progress, progress["_title"], q)
    already = skipped or (not rated and is_question_done(progress, title, counter[0]))
    if already:
        log(f"⏩ 直接跳过（{'之前低分已跳过' if skipped else '今日已评分'}，"
            f"不朗读不录音）: {q}")
        return q

    global DAILY_SCORE_COUNT
    retries = 0
    farm_low = 0
    expected = (title, q, counter)
    feedback = CardFeedback(expected)
    prepared = None
    while True:
        if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
            raise ScoreCapReached(f"今日已达 {MAX_DAILY_AI_SCORES} 次上限")
        try:
            player.init()
        except Exception as e:
            raise SpeakerOffline(f"播放器初始化失败：{e}") from e
        if prepared is None:
            failed_recordings = SCORE_FAILURES.failed_recordings.get(feedback.audio_key, 0)
            prepared = _prepare_recording(audio_path, failed_recordings, q, feedback)
        source, tail_delay, first_check = prepared
        if not start_record(d, expected, feedback, first_check):
            raise RecordingFailed("未确认录音开始，未播放也未评分", feedback)
        log(f"🔊 录音中播放: {q}" + (f"（重读 {retries}/{MAX_LOW_SCORE_RETRIES}）" if retries else ""))
        try:
            player.play_blocking(source)
            time.sleep(tail_delay)
        except Exception as e:
            raise RecordingFailed(f"播放失败，不提交这段录音：{e}", feedback) from e
        finally:
            ready = stop_record(d, expected, feedback.score)
        if not ready:
            raise RecordingFailed("录音结束或回放状态未确认，未提交评分", feedback)

        clicked, cap = click_score(d, expected, feedback)
        if cap:
            log(f"🛑 捕获到 AI 评分上限提示: {cap}")
            raise ScoreCapReached(cap)
        if not clicked:
            log("❌ 未能点击评分按钮，本题不计分")
            return q

        q_score = LAST_SCORE_VALUE["v"]
        if q_score is None:
            # 重做后仍未拿到分数：不占额度，也不标记本题完成（下次可重做）
            log(f"⚠️ 评分未成功（无分数），本题不计额度，待下次重做："
                f"（{progress['_title']} 第 {counter[0]} 题）")
            return q
        feedback.score = q_score
        feedback.submitted = False
        if failed_recordings:
            # 补读低于 60 分换段，其他已出分的重录从原文件恢复首次语速。
            prepared = None
        previous_xp = LAST_LEDGER_XP
        current_xp = read_experience(d, feedback)
        DAILY_SCORE_COUNT += 1
        save_daily_score_count(DAILY_SCORE_COUNT)
        append_score_log(progress.get("_title", ""), q, q_score)
        log(f"💯 本题得分: {q_score}")
        PHRASES.scored(feedback, previous_xp, current_xp)
        # 连续 0 分 → 扬声器大概率离线（AI 听不到播放），停止运行等待排查
        if q_score == 0:
            ZERO_STREAK["n"] += 1
            if ZERO_STREAK["n"] >= CONSECUTIVE_ZERO_LIMIT:
                raise SpeakerOffline(
                    f"连续 {ZERO_STREAK['n']} 题评分 0 分，疑似扬声器离线")
        else:
            ZERO_STREAK["n"] = 0
        log(f"📊 评分完成 {DAILY_SCORE_COUNT}/{MAX_DAILY_AI_SCORES}"
            f"（{progress['_title']} 第 {counter[0]} 题）")

        if FARM_MODE:
            global FARM_ACTIVE
            if q_score > FARM_MIN_SCORE:
                farm_low = 0
                if not FARM_ACTIVE:
                    FARM_ACTIVE = True
                    log(f"🎯 刷分模式触发：本题 {q_score} 分 > {FARM_MIN_SCORE}，"
                        f"锁定本题重复刷（连续 {FARM_MIN_STREAK} 次不达标则放弃）")
            elif FARM_ACTIVE:
                farm_low += 1
            if FARM_ACTIVE:
                if q_score <= FARM_MIN_SCORE and farm_low >= FARM_MIN_STREAK:
                    log(f"🎯 刷分放弃：连续 {farm_low} 次未超过 {FARM_MIN_SCORE}"
                        f"（最近 {q_score} 分），下一句: {q}")
                    FARM_ACTIVE = False
                    farm_low = 0
                mark_question_done(progress, progress["_title"], counter[0])
                save_progress(progress)
                if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
                    raise ScoreCapReached(f"今日已达 {MAX_DAILY_AI_SCORES} 次上限")
                if FARM_ACTIVE:
                    continue
                break

        if q_score >= PASS_SCORE:
            if rated:
                progress.setdefault("scored_sentences", {}).setdefault(title, []).append(q.strip())
            mark_question_done(progress, progress["_title"], counter[0])
            save_progress(progress)
            break
        # 低于及格线不算进度：重读重评，超限则标记跳过（避免死循环）
        if retries >= MAX_LOW_SCORE_RETRIES:
            log(f"⏭️ 重读 {retries} 次仍低于 {PASS_SCORE} 分（{q_score} 分），"
                f"标记并跳过本句: {q}")
            mark_sentence_skipped(progress, progress["_title"], q)
            mark_question_done(progress, progress["_title"], counter[0])
            save_progress(progress)
            break
        retries += 1

        if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
            raise ScoreCapReached(f"今日已达 {MAX_DAILY_AI_SCORES} 次上限")
    return q


def _finish_chapter_with_summary_shot(d, title: str) -> bool:
    """末题后等待最后评分（总结区）渲染完成并截图，再返回完成。"""
    time.sleep(3)
    save_debug_screenshot(d, prefix="final_score")
    log(f"📋 已到章节末尾: {title}（已截图最后评分页）")
    return True


def _chapter_rating(d, title):
    """Re-read the actual row, since reaching the last card need not mean all scores arrived."""
    if not goto_course_list(d) or not _all_courses(d):
        raise ChapterNavigationError("返回列表后无法核对本章评分")
    _scroll_course_edge(d, bottom=True)
    for rows in _rated_pages(d, 100, True, refresh_title=title):
        matches = [(scored, total) for name, _, scored, total in rows if _norm_title(name) == _norm_title(title)]
        if len(matches) == 1:
            return matches[0]
    raise ChapterNavigationError("返回列表后无法找到本章")


def _sync_list(d, *, after_quota=False):
    """Only navigate inside the verified mini program. Never enter a lesson."""
    root = ET.fromstring(d.dump_hierarchy())
    verify_header(root)
    if not RUN_USER or course_ui.user_id(root) != RUN_USER:
        raise AccountUnconfirmed("未能确认账号，请打开小程序主页")
    if not after_quota and (course_ui.field(root, "session") is not None or (
            course_ui.field(root, "courseList") is None and course_ui.field(root, "home") is None)):
        raise ChapterNavigationError("请先回到 LingoSpeak 主页或练习列表")
    if course_ui.field(root, "courseList") is None:
        if not click_bottom_tab(d):
            raise ChapterNavigationError("未找到练习入口")
        for _ in range(8):
            root = ET.fromstring(d.dump_hierarchy())
            verify_header(root)
            if course_ui.field(root, "courseList") is not None:
                break
            time.sleep(.4)
        else:
            raise ChapterNavigationError("未进入练习列表")
    if not _all_courses(d, from_top=True):
        raise ChapterNavigationError("当前课表没有已评分句数，请刷新小程序")
    scan = _scroll_course_edge(d, max_swipes=40)
    if not scan:
        raise ChapterNavigationError("未能保存章节进度，请检查账号及课程列表")
    return scan


def sync_chapters(d):
    """List-only worker: no audio, permission changes, XP runs or daily resets."""
    global RUN_USER, RUN_LEDGER
    root = ET.fromstring(d.dump_hierarchy())
    home = course_ui.field(root, "home") is not None
    if ((not home and course_ui.field(root, "courseList") is None)
            or course_ui.field(root, "session") is not None
            or course_ui.field(root, "headerUserId") is None or not course_ui.user_id(root)):
        raise ChapterNavigationError("请先在设备上打开 LingoSpeak 主页或练习列表")
    uid, _ = read_account(d)
    if not uid or uid != course_ui.user_id(root):
        raise AccountUnconfirmed("未能确认同一账号，请稍后重试")
    RUN_USER = uid
    RUN_LEDGER = RunLedger(os.environ.get("LINGO_DATA_DIR", Path(__file__).resolve().parent))
    with RUN_LEDGER.chapter_sync(uid):
        try:
            for attempt in range(2):
                try:
                    scan = _sync_list(d)
                    if scan.continuous or attempt:
                        return {"ok": True, "userid": uid, "count": len(scan.ratings),
                                "full": scan.continuous,
                                "unrated": sum(n-s for s, n in scan.ratings.values())}
                except (ChapterNavigationError, OSError, ET.ParseError):
                    if attempt:
                        raise
                # A long-idle session can keep showing 进度暂不可用 after a tab change.
                frame = ET.fromstring(d.dump_hierarchy())
                verify_header(frame)
                if (course_ui.user_id(frame) != uid or course_ui.field(frame, "session") is not None
                        or (course_ui.field(frame, "courseList") is None and course_ui.field(frame, "home") is None)):
                    raise AccountUnconfirmed("无法确认原账号及页面，已保留当前进度")
                if any("进度暂不可用" in course_ui.label(n) for n in frame.iter('node')):
                    if not reopen_scoring_session(d) or read_account(d)[0] != uid:
                        raise AccountUnconfirmed("重新进入后未确认原账号，请手动刷新小程序")
        finally:
            if home:
                try:
                    frame = ET.fromstring(d.dump_hierarchy())
                    if course_ui.user_id(frame) == uid and course_ui.field(frame, "courseList") is not None:
                        click_bottom_tab(d, "主页")
                except (OSError, ET.ParseError):
                    log("未确认已回到主页")


def practice_one_chapter(d, player: AudioPlayer, title: str, progress: dict) -> bool:
    """以入章时的评分数为基准，连续三轮无进展就暂缓本章。"""
    best = progress.get("rating_before", 0)
    stalled = reopens = recording_reopens = 0
    missing = progress.get("rating_phase") == "missing"
    while True:
        score_restart = False
        try:
            at_end = _practice_pass(d, player, title, progress)
            if not at_end and not missing:
                return False
        except (ScoreRecoveryNeeded, RecordingFailed) as e:
            if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
                raise ScoreCapReached("当天额度已用尽")
            save_progress(progress)
            if isinstance(e, RecordingFailed):
                if recording_reopens >= 2:
                    if missing:
                        raise ChapterDeferred("两次重开后仍无法确认录音")
                    raise ScorePending("两次重开后仍无法确认录音，已保留本章进度")
                recording_reopens += 1
            log(f"♻️ {e}，重新进入小程序，保留本章进度：{title}")
            if not reopen_scoring_session(d, e.previous):
                raise AccountUnconfirmed("未确认小程序重新打开，已保留本章进度")
            score_restart = True
            at_end = isinstance(e, ScoreRecoveryNeeded) and e.last_card
        except NextDisabled:
            if not progress.get("rating_phase") or (not missing and reopens >= 2):
                raise
            at_end = False
        if not at_end and not score_restart:
            if reopens >= 2:
                raise ChapterDeferred("连续两次重开仍无法翻题")
            reopens += 1
            log(f"♻️ 翻题无响应，重新打开小程序并恢复本章（{reopens}/2）")
            if not restart_mini_program(d):
                if missing:
                    raise ScorePending("重开小程序失败，已保留本章进度")
                raise ChapterNavigationError("重开小程序失败")
        if not at_end or score_restart:
            uid, _ = read_account(d)
            if not uid:
                raise AccountUnconfirmed("重进后未读取到稳定的账号和经验，已保留本章进度")
            if uid != RUN_USER:
                raise AccountChanged("重进后账号与启动时不同，停止读课")
            if not progress.get("rating_phase"):
                # 旧课表和高分模式沿用各自的选章逻辑和进度文件。
                if enter_chapter(d, progress) != title:
                    raise ChapterNavigationError("重开后未定位到原章")
                continue
        elif not missing:
            return True
        scored, total = _chapter_rating(d, title)
        if not missing:
            _enter_visible_chapter(d, title)
            continue
        log(f"📋 列表确认已评分 {scored}/{total} · {title}")
        if scored == total:
            return True
        if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
            raise ScoreCapReached("当天额度已用尽")
        if scored > best:
            # 新增评分后重新计算连续故障。长章节可能每次补读都要重开。
            best, stalled, reopens, recording_reopens = scored, 0, 0, 0
        elif at_end:
            stalled += 1
            log(f"📋 本章连续 {stalled}/3 轮无新增评分")
        if stalled >= 3:
            raise ChapterDeferred("连续三轮无新增评分")
        log("↩️ 本章仍有未评分句子，重新进入，跳过已确认的句子")
        _enter_visible_chapter(d, title)


def _practice_pass(d, player: AudioPlayer, title: str, progress: dict) -> bool:
    """Walk the cards once. The caller checks the rating on the course list."""
    progress["_title"] = title
    entry_pending = not handle_course_popup(d)

    def recover_entry():
        nonlocal entry_pending
        if not entry_pending:
            return False
        entry_pending = False
        if handle_course_popup(d):
            return True
        try:
            return recover_intro(d, ET.fromstring(d.dump_hierarchy()), title, _ocr_engine, log)
        except Exception as exc:
            raise CoursePopupBlocked(f'入章弹窗识别失败：{exc}') from exc

    unresponsive = 0
    guard = 0
    while True:
        guard += 1
        if guard > 500:
            log("⚠️ 章节内循环超过 500 次，强制跳出")
            return False

        if is_summary_visible_u2(d):
            return _finish_chapter_with_summary_shot(d, title)

        counter = read_counter(d)
        if counter is None:
            if is_summary_visible_u2(d):
                return _finish_chapter_with_summary_shot(d, title)
            log("⚠️ 会话中读不到题号，页面可能失效")
            if unresponsive >= NO_RESPONSE_LIMIT:
                return False
            unresponsive += 1
            time.sleep(1.5)
            continue

        scores_before = DAILY_SCORE_COUNT
        q = answer_one_question(d, player, counter, progress)
        if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
            raise ScoreCapReached("当天额度已用尽")
        if DAILY_SCORE_COUNT != scores_before:
            entry_pending = False
        if q is None:
            if recover_entry():
                continue
            log("⚠️ 未读到题目")
            if unresponsive >= NO_RESPONSE_LIMIT:
                return False
            unresponsive += 1
            time.sleep(1.5)
            continue

        # 点击下一题，轮询等待页面变化（末题跳总结页可能超过 1 秒）
        if not advance_card(d, title, q, counter):
            log("⚠️ 未能点击下一题")
        last_question = counter[0] == counter[1]
        if last_question and counter[0] == len(set(progress["questions"].get(title, []))):
            # 全部题目都已评分过，视为完成（总结页检测失败时的兜底）
            log(f"✅ 章节全部 {counter[1]} 题均已评分，判定完成: {title}")
            return True
        changed = False
        extra_next = 0
        for _ in range(6):
            time.sleep(1)
            new = read_counter(d)
            if last_question:
                if new is None:
                    # 末题后题号消失 = 已进入总结页（rid 匹配不到时兜底）
                    log("✅ 末题点击后题号消失，判定进入总结页")
                    return _finish_chapter_with_summary_shot(d, title)
                if new == counter and extra_next < 2:
                    # 仍停在末题：多点一次下一题，逼出最后评分页
                    extra_next += 1
                    log(f"⏭️ 末题点击后仍在题目页，补点下一题 ({extra_next}/2)")
                    click_element(d, wait=0.5, resourceIdMatches=RID_BTN_NEXT)
                elif extra_next >= 2 and new == counter:
                    # 本小程序无独立总结页：末题反复点下一题后页面无变化即最后评分页
                    log("📋 末题多次点击下一题后无变化，判定到达最后评分页")
                    return _finish_chapter_with_summary_shot(d, title)
            elif new != counter or get_text(d, resourceIdMatches=RID_QUESTION) != q:
                changed = True
                log(f"⏭️ 已下一题: {new[0] if new else '?'}/{new[1] if new else '?'}")
                break
        if changed:
            entry_pending = False
            unresponsive = 0
        else:
            if recover_entry():
                continue
            unresponsive += 1
            log(f"😐 点击下一题后页面无变化 ({unresponsive}/{NO_RESPONSE_LIMIT})")
            if unresponsive >= NO_RESPONSE_LIMIT:
                dump_summary_candidates(d)
                return False


# ==============================
# 主循环：逐题录音评分，每日 100 次上限，进度跨页记忆
# ==============================
DAILY_SCORE_COUNT = 0


def main_loop(d):
    global DAILY_SCORE_COUNT, PHRASES
    SCORE_FAILURES.reset()
    SCORE_FAILURES.failed_recordings.clear()
    PHRASES = PhraseMemory()
    player = AudioPlayer()
    # 换账号继续刷：重置今日评分计数与今日章节进度（LINGO_RESET_DAILY=1）
    if os.environ.get("LINGO_RESET_DAILY") == "1" and not FARM_MODE:
        save_progress(_new_progress())
        save_daily_score_count(0)
        log("🔄 已重置今日进度与评分计数（换账号）")
    progress = load_progress()
    DAILY_SCORE_COUNT = load_daily_score_count()
    if FARM_MODE:
        log(f"🎯 高分模式已开启：仅 Beginner 1，独立账号进度；得分 > {FARM_MIN_SCORE} 后锁定该题重复刷"
            f"（连续 {FARM_MIN_STREAK} 次不达标则放弃换下一句），"
            f"直到 {MAX_DAILY_AI_SCORES} 次评分用尽")
    log(f"📊 今日已评分: {DAILY_SCORE_COUNT}/{MAX_DAILY_AI_SCORES}，"
        f"今日已完成章节: {len(progress['done_chapters'])}")
    run_start = {
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
        "xp_before": LAST_LEDGER_XP if LAST_LEDGER_XP is not None else read_experience(d),
        "userid": RUN_USER,
        "scores_before": DAILY_SCORE_COUNT,
    }
    if run_start["xp_before"] is None:
        log("⚠️ 运行前读不到经验值（需回到小程序主页才可读）")
    else:
        log(f"🏅 运行前经验值: {run_start['xp_before']}")
    rounds = 0
    empty_scans = 0
    speaker_offline = False
    idle_rounds = 0
    stop_reason = None
    scores_prev_round = 0
    while rounds < MAX_CHAPTER_ROUNDS:
        rounds += 1
        # 熔断计数放在轮首：统计上一轮是否产生评分（continue/异常路径也能计入）
        if rounds > 1:
            if DAILY_SCORE_COUNT == scores_prev_round:
                idle_rounds += 1
            else:
                idle_rounds = 0
            if idle_rounds >= IDLE_ROUNDS_LIMIT:
                stop_reason = "idle_rounds"
                log(f"🛑 熔断退出: 连续 {idle_rounds} 轮无评分"
                    f"（页面可能持续无响应），中止本设备")
                save_debug_screenshot(d, prefix="idle_rounds_break")
                break
        scores_prev_round = DAILY_SCORE_COUNT
        # 设备失联：在恢复时限内重试，达到无线失败上限就让其他设备继续。
        try:
            d.shell("echo ok")
            device_ok = True
        except Exception:
            device_ok = False
        if not device_ok and not device_reachable():
            log(f"🔌 设备 {DEVICE_ADDR} 不在 adb 列表，尝试重连...")
            d2 = wait_device_back()
            if d2 is None:
                stop_reason = "device_gone"
                log(f"🛑 设备 {DEVICE_ADDR} 持续不可见，跳过本设备")
                break
            d = d2
            try:
                restart_mini_program(d)
            except Exception as e:
                log(f"⚠️ 重连后重启小程序失败: {e}")
        try:
            if DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES:
                stop_reason = "quota_full"
                log(f"🛑 今日 AI 评分已达 {MAX_DAILY_AI_SCORES} 次，停止运行")
                break

            title = enter_chapter(d, progress)
            if title is None:
                # 因「点击无反应」跳过导致的扫空不是真的全部完成：
                # 清掉尝试计数，重启后再扫一轮，绝不重置进度
                if REVERSE_ORDER and LAST_SCAN_SKIPPED["n"] > 0:
                    log(f"😴 有 {LAST_SCAN_SKIPPED['n']} 章因页面无反应被跳过，"
                        f"不算全部完成；清计数后休息 20s 再扫")
                    RUN_ENTER_ATTEMPTS.clear()
                    restart_mini_program(d)
                    time.sleep(20)
                    empty_scans = 0
                    continue
                # 列表未渲染完时也会扫不到待做章节，需连续两轮确认再重置；
                # 且本轮必须成功枚举到足够多的章节，否则不允许重置（防误清进度）
                empty_scans += 1
                if empty_scans < 2:
                    log("😐 本轮没扫到待做章节，重启小程序再确认一次")
                    restart_mini_program(d)
                    continue
                if REVERSE_ORDER and LAST_SCAN_SEEN["n"] < MIN_ENUMERATE_FOR_RESET:
                    log(f"⚠️ 本轮仅枚举到 {LAST_SCAN_SEEN['n']} 章"
                        f"（<{MIN_ENUMERATE_FOR_RESET}），不足以判定全部完成；"
                        f"不重置，重启后再扫")
                    restart_mini_program(d)
                    empty_scans = 0
                    continue
                log("🎉 全部章节已完成，重置进度，下一轮从第 1 章开始")
                progress = _new_progress()
                progress["first_round"] = False
                save_progress(progress)
                empty_scans = 0
                continue

            empty_scans = 0
            try:
                finished = practice_one_chapter(d, player, title, progress)
            except ChapterDeferred as e:
                if title not in progress.get("deferred_chapters", []):
                    # 首次暂缓后还有其他章节可选，不能按页面卡死处理。
                    idle_rounds = 0
                _defer_chapter(progress, title)
                save_progress(progress)
                log(f"⏭️ {e}，暂时跳过 {title}，稍后补读"
                    f"（待补 {len(progress['deferred_chapters'])} 章，"
                    f"今日 {DAILY_SCORE_COUNT}/{MAX_DAILY_AI_SCORES}）")
                continue
            except CoursePopupBlocked as e:
                log(f'🛑 {e}，保留现场并停止读课')
                save_debug_screenshot(d, prefix='course_popup_blocked')
                save_progress(progress)
                stop_reason = 'course_popup_blocked'
                break
            except SpeakerOffline as e:
                log(f"🔇 扬声器疑似离线，停止运行: {e}")
                log(f"↩️ 本章（{title}）视为未完成，下次从头重做")
                save_progress(progress)
                speaker_offline = True
                stop_reason = "speaker_offline"
                break
            except ScoreCapReached as e:
                log(f"🛑 评分达到每日上限，停止运行: {e}")
                log(f"↩️ 本章（{title}）视为未完成，下次从头重做")
                save_progress(progress)
                stop_reason = "quota_full"
                break

            if finished:
                if title in progress.get("deferred_chapters", []):
                    progress["deferred_chapters"].remove(title)
                    progress["deferred_retries"] = 0
                    log(f"✅ 补读完成 {title}，剩余 {len(progress['deferred_chapters'])} 章待补")
                if progress.get("rating_phase") == "review":
                    progress["last_review"] = title
                    progress["deferred_retries"] = 0
                if title not in progress["done_chapters"]:
                    progress["done_chapters"].append(title)
                # 章节完成后清除低分跳过记忆，下轮重练时可重新评分
                progress.get("skipped_sentences", {}).pop(title, None)
                save_progress(progress)
                save_debug_screenshot(d, prefix=f"chapter_done_{len(progress['done_chapters'])}")
            else:
                log(f"⚠️ 章节未完成（页面无响应）: {title}，重启小程序后重试本章")
                restart_mini_program(d)
            time.sleep(1)

        except ScorePending as e:
            log(f"🛑 {e}")
            save_progress(progress)
            stop_reason = "score_pending"
            break
        except AccountUnconfirmed as e:
            log(f"🛑 {e}")
            save_progress(progress)
            stop_reason = "account_unconfirmed"
            break
        except AccountChanged as e:
            log(f"🛑 {e}")
            stop_reason = "account_changed"
            break
        except ChapterNavigationError as e:
            empty_scans = 0
            log(f"⚠️ {e}；结束本轮导航，恢复后重新定位")
            restart_mini_program(d)
        except DeviceLocked as e:
            log(f"🛑 {e}")
            stop_reason = "device_locked"
            break
        except KeyboardInterrupt:
            log("🛑 用户终止脚本")
            stop_reason = "user_terminated"
            break
        except Exception as e:
            log(f"💥 主循环异常: {e}")
            try:
                save_debug_screenshot(d, prefix="main_loop_exception")
            except Exception:
                pass
            d2 = wait_device_back()
            if d2 is None:
                stop_reason = "device_gone"
                log(f"🛑 设备 {DEVICE_ADDR} 持续不可见，跳过本设备")
                break
            d = d2
            try:
                restart_mini_program(d)
            except Exception as e2:
                log(f"❌ 重连流程也失败了: {e2}")
                time.sleep(3)
    else:
        stop_reason = "round_cap"
        log(f"⚠️ 达到 {MAX_CHAPTER_ROUNDS} 轮上限退出，非评分刷满"
            f"（今日 {DAILY_SCORE_COUNT}/{MAX_DAILY_AI_SCORES}），页面可能持续无响应")

    if (RUN_LEDGER is not None and stop_reason == "quota_full"
            and DAILY_SCORE_COUNT >= MAX_DAILY_AI_SCORES > run_start["scores_before"]
            and (progress.get("rating_phase") == "missing" or FARM_MODE)):
        # The final allowance may have been used mid-chapter. Do not estimate
        # the number of newly rated sentences from the number of submissions.
        try:
            _sync_list(d, after_quota=True)
        except Exception as exc:
            log(f"未能核对最后一章，保留上次统计：{exc}")
    xp_after = None if stop_reason in ("account_changed", "account_unconfirmed") else read_experience(d)
    if RUN_LEDGER is not None:
        RUN_LEDGER.finish(stop_reason or "正常完成",
                          confirmed=xp_after is not None and stop_reason != "score_pending")
    run_start["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
    run_start["xp_after"] = xp_after
    run_start["scores_after"] = DAILY_SCORE_COUNT
    if None not in (run_start["xp_before"], run_start["xp_after"]):
        run_start["xp_gained"] = run_start["xp_after"] - run_start["xp_before"]
    uid = RUN_USER or load_saved_userid()
    log(f"🏅 运行结束: 经验值 {run_start['xp_before']} → {xp_after}"
        + (f"（+{run_start.get('xp_gained')}）" if "xp_gained" in run_start else "")
        + (f"，账号 {uid}" if uid else ""))
    log(f"📊 本次运行评分次数: "
        f"{DAILY_SCORE_COUNT - run_start['scores_before']}，"
        f"今日累计 {DAILY_SCORE_COUNT}/{MAX_DAILY_AI_SCORES}")
    if speaker_offline:
        log(f"🔇 退出原因: 连续 {CONSECUTIVE_ZERO_LIMIT} 题评分 0 分，"
            f"疑似扬声器设备离线，请检查 Windows 音频输出后重跑")
    if stop_reason:
        run_start["stop_reason"] = stop_reason
    append_score_history(run_start)
    player.shutdown()


# ==============================
# 入口
# ==============================
def clean_old_debug_screenshots():
    """删除 debug/ 里非今天的截图（昨天及更早），只按文件名日期匹配 *.png，防误删。"""
    today = time.strftime("%Y%m%d")
    removed = 0
    try:
        for p in DEBUG_DIR.glob("*.png"):
            m = re.search(r"_(\d{8})_\d{6}\.png$", p.name)
            if m and m.group(1) < today:
                try:
                    p.unlink()
                    removed += 1
                except Exception:
                    pass
        if removed:
            log(f"🧹 已清理旧调试截图 {removed} 张（debug/，保留今天）")
    except Exception as e:
        log(f"⚠️ 清理调试截图失败: {e}")


def startup_permissions(model):
    mic = "android.permission.RECORD_AUDIO"
    if os.environ.get("LINGO_LEGACY_PERMISSIONS") != "1":
        return (mic,)
    return (mic, "android.permission.READ_MEDIA_IMAGES",
            "android.permission.READ_MEDIA_VIDEO", "android.permission.READ_MEDIA_AUDIO",
            "android.permission.READ_CONTACTS")


if __name__ == "__main__":
    if "--sync-chapters" in sys.argv:
        try:
            result = sync_chapters(connect_u2(DEVICE_ADDR))
        except (AccountUnconfirmed, AccountChanged, ChapterNavigationError) as exc:
            result = {"ok": False, "error": str(exc)}
        except Exception:
            result = {"ok": False, "error": "同步失败，请检查设备连接、账号占用和小程序页面"}
        print(json.dumps(result, ensure_ascii=False), flush=True)
        sys.exit(0 if result["ok"] else 1)
    if not DEVICE_ADDR:
        raise SystemExit("请从工作台选择设备")
    clean_old_debug_screenshots()
    try:
        log(f"🔌 正在连接设备: {DEVICE_ADDR}")
        d = connect_u2(DEVICE_ADDR)
        info = d.device_info
        log(f"📱 成功连接设备: {info.get('brand','')} {info.get('model','')}")
        for perm in startup_permissions(info.get("model")):
            try:
                out = d.shell(f"pm grant {APP_PACKAGE} {perm}").output or ""
                if "Exception" in out or "Error" in out:
                    log(f"⚠️ pm grant {perm.split('.')[-1]} 失败: {out.strip()[:80]}")
            except Exception:
                pass
    except Exception as e:
        log(f"❌ 初始连接失败: {e}")
        d = reconnect_u2()

    try:
        ensure_unlocked(d)
    except DeviceLocked as e:
        log(f"🛑 {e}")
        sys.exit(2)
    lock_landscape(d)
    if on_login_page(d):
        log("🛑 企业微信未登录（停在登录页），跳过本机刷课")
        append_score_history({
            "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "xp_before": None, "xp_after": None, "xp_gained": None,
            "userid": None,  # account_state.json 是共享文件，未登录时不可信
            "stop_reason": "not_logged_in",
        })
        sys.exit(2)
    if ensure_mini_program(d) == "UNKNOWN":
        restart_mini_program(d)

    uid, initial_xp = read_account(d)
    if not uid:
        log('🛑 无法确认UserID，停止运行以避免账号冲突')
        sys.exit(2)
    RUN_LEDGER = RunLedger(os.environ.get("LINGO_DATA_DIR", Path(__file__).resolve().parent))
    try:
        RUN_LEDGER.begin(uid, DEVICE_ADDR, 'reading_farm' if FARM_MODE else 'reading')
    except RuntimeError as exc:
        log(f'🛑 {exc}')
        sys.exit(2)
    try:
        RUN_USER = uid
        RUN_LEDGER.observe(initial_xp)
        LAST_LEDGER_XP = initial_xp
        check_account_change(uid)
        main_loop(d)
    except BaseException:
        if RUN_LEDGER.run_id is not None:
            RUN_LEDGER.finish('异常中断', confirmed=False)
        raise
