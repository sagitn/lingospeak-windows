"""Read LingoSpeak accessibility snapshots. Never cache button coordinates."""
import re
from typing import NamedTuple
from xml.etree.ElementTree import Element


def field(root, name):
    return next((n for n in root.iter('node') if n.get('resource-id') == name
                 and n.get('package', 'com.tencent.wework') == 'com.tencent.wework'
                 and n.get('visible-to-user') != 'false'), None)


def label(node):
    return (node.get('content-desc') or node.get('text') or '').strip() if node is not None else ''


def user_id(root):
    node = field(root, 'headerUserId')
    if node is None:
        node = field(root, 'profileWecomUserid')
    value = re.sub(r'^(?:UI(?:\s*NO\.?)?|UserID)\s*[:：]\s*', '', label(node), flags=re.I)
    if (re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}', value)
            and not re.fullmatch(r'0+|null|undefined|loading[.]*', value, re.I)):
        return value


def header_xp(root):
    match = re.search(r'(?:经验值\s*[：:]\s*|^)([0-9]+)$', label(field(root, 'headerXp')))
    return int(match[1]) if match else None


def score_failure(text):
    """区分可用原录音补点的腾讯报错和其他明确的评分失败。"""
    if not isinstance(text, str):
        return None
    text = re.sub(r'\s+', '', text).casefold().translate(str.maketrans('評敗騰訊結', '评败腾讯结'))
    if re.fullmatch(r'(?:评分失败[:：]?)?腾讯websocket评分未返回结果[。.!！…]*', text):
        return 'websocket'
    if re.match(r'^评分失败(?:[:：。!！]|$)', text):
        return 'failed'


def workbench_entry(root):
    """只认工作台应用入口。企微消息列表有同名会话。"""
    nodes = [n for n in root.iter('node') if n.get('package') == 'com.tencent.wework'
             and n.get('visible-to-user') != 'false']
    entries = [n for n in nodes if 'Lingo Speak' in (n.get('text'), n.get('content-desc'))]
    for n in entries:
        if n.get('resource-id') == 'com.tencent.wework:id/mid1Txt':
            return n
    if any(n.get('text') in ('工作台', '全部应用') and n.get('resource-id', '').endswith(('/n5i', '/o7y'))
           for n in nodes):
        return next((n for n in entries if not n.get('resource-id', '').endswith(('/icd', '/iql'))), None)


class Course(NamedTuple):
    title: str
    total: int
    button: Element
    scored: int | None


def course(card, visible=None):
    """Both one-button cards and older, split title/count/action rows."""
    if visible is not None and card not in visible:
        return None
    nodes = [n for n in card.iter('node') if visible is None or n in visible]
    row = ' '.join(' '.join(label(n).split()) for n in nodes).strip()
    if not len(card):
        if card.get('clickable') != 'true' or card.get('class') != 'android.widget.Button':
            return None
        match = re.fullmatch(r'[A-Z]+\d+\s+(.+?)\s+([1-9]\d*)\s*句\s*·\s*.+?\s+开始\s*[→>]?', row)
        if not match:
            return None
        title, total, button = match[1], int(match[2]), card
    else:
        starts = [n for n in nodes if re.fullmatch(r'开始\s*[→>]?', label(n))]
        counts = [m for n in nodes if (m := re.match(r'^([1-9]\d*)\s*句(?:\s*·|$)', label(n)))]
        titles = [label(n) for n in nodes if n.get('class') == 'android.widget.TextView'
                  and len(label(n)) > 3 and not re.match(
                      r'^(?:开始|[0-9]+\s*(?:句|/)|尚未开始|未开始|进行中|已完成|已评分|[A-Z]+\d+$)', label(n))]
        if len(starts) != 1 or len(counts) != 1 or len(titles) != 1:
            return None
        title, total, button = titles[0], int(counts[0][1]), starts[0]
    rating = re.search(r'已评分\s*[:：]?\s*(\d+)\s*/\s*(\d+)\s*句', row)
    if rating and (int(rating[2]) != total or int(rating[1]) > total):
        return None
    if '已评分' in row and not rating:
        return None
    return Course(title, total, button, int(rating[1]) if rating else None)


def all_selected(root):
    filters = field(root, 'courseFilters')
    return filters is not None and any(
        label(n) == '全部' and 'true' in (n.get('checked'), n.get('selected'))
        for n in filters.iter('node'))


class RatingScan:
    """One forward pass. Retain only counts from a single verified UI account."""

    def __init__(self, userid):
        self.userid = userid
        self.ratings = {}
        self.continuous = False
        self.valid = bool(userid)
        self.previous = []

    def add(self, root):
        if not self.valid:
            return
        listing = field(root, 'courseList')
        if (listing is None or user_id(root) != self.userid or field(root, 'headerUserId') is None
                or any(sum(n.get('resource-id') == name for n in root.iter('node')) != 1
                       for name in ('headerUserId', 'courseList'))):
            self.valid = False
            return
        if not self.ratings:
            self.continuous = all_selected(root)
        elif field(root, 'courseFilters') is not None and not all_selected(root):
            self.continuous = False
        page = []
        for card in listing:
            row = course(card)
            if (row is None or row.scored is None or card.get('visible-to-user') == 'false'
                    or card.get('package', 'com.tencent.wework') != 'com.tencent.wework'):
                self.continuous = False
                continue
            pair = row.scored, row.total
            if row.title in page or self.ratings.get(row.title, pair) != pair:
                self.valid = False
                return
            # WebView preserves the child index even when earlier cards are offscreen.
            if row.title not in self.ratings and card.get('index', str(len(self.ratings))) != str(len(self.ratings)):
                self.continuous = False
            page.append(row.title)
            self.ratings[row.title] = pair
        if self.previous:
            overlap = sum(t in self.previous for t in page)
            if not overlap or self.previous[-overlap:] != page[:overlap]:
                self.continuous = False
        self.previous = page

    def save(self, ledger, log):
        """Called only after the bottom was confirmed. Reporting is optional for workers."""
        if not self.valid or not self.ratings or ledger is None:
            return False
        try:
            ledger.save_chapters(self.userid, self.ratings, full=self.continuous)
        except Exception as exc:
            log(f'章节统计保存失败，下次扫描重试：{type(exc).__name__}')
            return False
        return True


def dismiss_button(panel, visible):
    """Only consider controls in the overlay, never the lesson beneath it."""
    nodes = [n for n in panel.iter('node') if n is not panel and n in visible]
    if any(re.search(r'删除|付款|支付|清空|授权|注销|退出登录', label(n)) for n in nodes):
        return None
    buttons = [n for n in nodes if n.get('clickable') == 'true' and n.get('enabled') != 'false']
    for pattern in (r'关闭|關閉|×|✕|close', r'我?知道了|取消|稍后再说|cancel', r'确定|確認|确认|確定|好的?|ok'):
        matches = [b for b in buttons if any(
            n in visible and re.fullmatch(pattern, label(n), re.I) for n in b.iter('node'))]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return buttons[0] if len(buttons) == 1 else None
