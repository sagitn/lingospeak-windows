import re
import time
import unicodedata

import cv2
import numpy as np


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def card_boxes(frame):
    white = cv2.inRange(frame, (241, 241, 241), (255, 255, 255))
    contours, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = frame.shape[:2]
    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)
        if (.28*w < cw < .99*w and .10*h < ch < .97*h
                and cv2.contourArea(contour) > .93*cw*ch):
            yield x, y, cw, ch


def locate(frame, title, engine):
    cards = list(card_boxes(frame))
    if len(cards) != 1:
        return None
    x, y, w, h = cards[0]
    crop = frame[y:y+h, x:x+w]
    scale = max(1., min(2., 850/w))
    rows, _ = engine(cv2.resize(crop, None, fx=scale, fy=scale))
    lines = []
    buttons = []
    for box, text, confidence in rows or []:
        if confidence < .8:
            continue
        cx, cy = np.mean(box, axis=0) / scale
        lines.append((cy, normalized(text)))
        if normalized(text) in ('确定', '知道了'):
            buttons.append((int(cx), int(cy)))
    if len(buttons) != 1:
        return None
    cx, cy = buttons[0]
    content = ''.join(t for yy, t in sorted(lines) if yy < cy)
    heading, marker, _ = content.partition('本课程')
    if not marker or not normalized(title) or normalized(title) != heading:
        return None
    # Confirm that the recognized label is on the blue action, not in the prose.
    roi = crop[max(0,cy-6):cy+7, max(0,cx-12):cx+13].astype(int)
    if not roi.size or np.mean((roi[:,:,0] - roi[:,:,2] > 65) & (roi[:,:,0] > 150)) < .25:
        return None
    return (x+cx, y+cy), cards[0]


def recover_intro(device, xml, title, engine_factory, log):
    apps = [n for n in xml.iter('node') if n.get('resource-id') == 'appRoot'
            and n.get('package') == 'com.tencent.wework']
    if len(apps) != 1 or not any(n.get('resource-id') == 'courseTitle' and n.get('text') == title for n in apps[0].iter()):
        return False
    coords = list(map(int, re.findall(r'-?\d+', apps[0].get('bounds', ''))))
    if len(coords) != 4:
        return False
    x,y,r,b = coords

    def capture():
        frame = device.screenshot(format='opencv')
        if not (0 <= x < r <= frame.shape[1] and 0 <= y < b <= frame.shape[0]):
            raise RuntimeError('课程截图与控件坐标空间不一致')
        return frame[y:b, x:r]

    frame = capture()
    if not list(card_boxes(frame)):
        return False
    candidate = locate(frame, title, engine_factory())
    if candidate is None:
        log('RapidOCR 未能确认课程介绍，不点击')
        return False
    point, card = candidate
    fresh = capture()
    if fresh.shape != frame.shape or list(card_boxes(fresh)) != [card]:
        return False
    a,t,w,h = card
    if not np.array_equal(frame[t:t+h,a:a+w], fresh[t:t+h,a:a+w]):
        return False
    result = device.shell(f'input tap {x+point[0]} {y+point[1]}')
    if result.exit_code != 0:
        raise RuntimeError('RapidOCR 弹窗点击失败')
    for _ in range(5):
        time.sleep(.3)
        if not list(card_boxes(capture())):
            log('RapidOCR 已确认入章介绍关闭')
            return True
    raise RuntimeError('RapidOCR 未确认入章介绍关闭，不重复点击')
