# -*- coding: utf-8 -*-
"""
epd_faces.py — 时钟 / 日历表盘版面渲染

用 Pillow 在目标画布尺寸上绘制多种版面，只使用黑 / 白 / 红三种色值
（字体抗锯齿边缘会出现过渡色，打包时由调色板量化为三色），
以便直接经 epd_image.process_pixels 打包成固件的 threeColor 数据并发送到屏幕。

所有版面以 400x300 为逻辑坐标系设计：
    ctx.X(v) / ctx.Y(v) 把逻辑坐标按实际宽高拉伸，
    ctx.S(v) / ctx.font(size) 按 min(W/400, H/300) 缩放线宽与字号，
因此同一版面在 400x300、800x480、640x384 等尺寸下都能保持构图。

黑白屏降级：调用方传入 red=(0,0,0)，红色块变黑底、红色文字变黑字；
版面约定「红底一律配白字」，所以降级后依然可读。
"""
from __future__ import annotations

import calendar
import datetime as _dt
import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
RED = (255, 0, 0)

WEEK_CN = ["日", "一", "二", "三", "四", "五", "六"]
MONTH_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
            "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]

# ---------------------------------------------------------------------------
# 字体：优先系统中文/粗数字字体，逐级回退
# ---------------------------------------------------------------------------
_FONT_FILES: Dict[str, Tuple[str, ...]] = {
    "cn": (
        "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "DejaVuSans.ttf",
    ),
    "bold": (
        "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf", "DejaVuSans-Bold.ttf",
    ),
    "num": (
        "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/calibrib.ttf",
        "C:/Windows/Fonts/consolab.ttf", "C:/Windows/Fonts/arial.ttf",
        "DejaVuSans-Bold.ttf",
    ),
}
_FONT_CACHE: Dict[Tuple[str, int], object] = {}


def _font(size: int, kind: str = "cn"):
    key = (kind, max(6, int(size)))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    font = None
    for path in _FONT_FILES.get(kind, _FONT_FILES["cn"]):
        try:
            font = ImageFont.truetype(path, key[1])
            break
        except (OSError, ValueError):
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=key[1])
        except TypeError:
            font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


# ---------------------------------------------------------------------------
# 绘制上下文
# ---------------------------------------------------------------------------
class Ctx:
    def __init__(self, img: Image.Image, now: _dt.datetime,
                 week_start: int, red: Tuple[int, int, int]) -> None:
        self.img = img
        self.d = ImageDraw.Draw(img)
        self.W, self.H = img.size
        self.now = now
        self.week_start = week_start % 7
        self.BLACK, self.WHITE, self.RED = BLACK, WHITE, red
        self.u = min(self.W / 400.0, self.H / 300.0)

    # 逻辑坐标 -> 像素坐标
    def X(self, v: float) -> float:
        return v * self.W / 400.0

    def Y(self, v: float) -> float:
        return v * self.H / 300.0

    def S(self, v: float) -> int:
        return max(1, round(v * self.u))

    def font(self, size: float, kind: str = "cn"):
        return _font(max(6, round(size * self.u)), kind)

    # 常用绘制原语（坐标为 400x300 逻辑坐标）
    def text(self, x, y, s, size, color=None, anchor="mm", kind="cn"):
        self.d.text((self.X(x), self.Y(y)), str(s), font=self.font(size, kind),
                    fill=color or self.BLACK, anchor=anchor)

    def rect(self, x0, y0, x1, y1, fill=None, outline=None, width=1):
        self.d.rectangle([self.X(x0), self.Y(y0), self.X(x1), self.Y(y1)],
                         fill=fill, outline=outline, width=self.S(width))

    def line(self, x0, y0, x1, y1, fill=None, width=1):
        self.d.line([self.X(x0), self.Y(y0), self.X(x1), self.Y(y1)],
                    fill=fill or self.BLACK, width=self.S(width))

    def ellipse(self, x0, y0, x1, y1, fill=None, outline=None, width=1):
        self.d.ellipse([self.X(x0), self.Y(y0), self.X(x1), self.Y(y1)],
                       fill=fill, outline=outline, width=self.S(width))

    # 像素坐标原语（用于保证圆形不被拉伸）
    def px_ellipse(self, box, fill=None, outline=None, width=1):
        self.d.ellipse(box, fill=fill, outline=outline, width=max(1, width))

    def px_line(self, pts, fill=None, width=1):
        self.d.line(pts, fill=fill or self.BLACK, width=max(1, width),
                    joint="curve")

    def px_text(self, xy, s, size, color=None, anchor="mm", kind="cn"):
        self.d.text(xy, str(s), font=self.font(size, kind),
                    fill=color or self.BLACK, anchor=anchor)

    # 日历数据
    def week_labels(self) -> List[str]:
        return [WEEK_CN[(self.week_start + i) % 7] for i in range(7)]

    def month_grid(self) -> List[List[int]]:
        py_first = (self.week_start + 6) % 7   # 0=日 -> Python 6=Sunday
        return calendar.Calendar(py_first).monthdayscalendar(
            self.now.year, self.now.month)

    def week_index(self) -> int:
        return self.now.isocalendar()[1]

    def year_progress(self) -> int:
        start = _dt.date(self.now.year, 1, 1)
        end = _dt.date(self.now.year + 1, 1, 1)
        return round((self.now.date() - start).days /
                     (end - start).days * 100)

    def date_cn(self) -> str:
        return "%d月%d日" % (self.now.month, self.now.day)

    def weekday_cn(self) -> str:
        # Python: Monday=0 ; 中文下标: 周日=0
        return "星期" + WEEK_CN[(self.now.weekday() + 1) % 7]


# ---------------------------------------------------------------------------
# 七段数码管
# ---------------------------------------------------------------------------
_SEG_MAP = {
    "0": "abcdef", "1": "bc", "2": "abdeg", "3": "abcdg",
    "4": "bcfg", "5": "acdfg", "6": "acdefg", "7": "abc",
    "8": "abcdefg", "9": "abcdfg", " ": "",
}


def _hseg(d, x1, x2, y, t, fill):
    if x2 - x1 < t * 2:
        return
    d.polygon([(x1 + t / 2, y - t / 2), (x2 - t / 2, y - t / 2),
               (x2 - t, y + t / 2), (x1 + t, y + t / 2)], fill=fill)


def _vseg(d, x, y1, y2, t, fill):
    if y2 - y1 < t * 2:
        return
    d.polygon([(x - t / 2, y1 + t / 2), (x + t / 2, y1 + t / 2),
               (x + t / 2, y2 - t / 2), (x, y2),
               (x - t / 2, y2 - t / 2)], fill=fill)


def draw_7seg(c: Ctx, cx, cy, text, height, color) -> float:
    """在逻辑中心 (cx,cy) 绘制七段数字，返回像素总宽。"""
    h = c.S(height)
    w = round(h * 0.56)
    t = max(2, round(h * 0.11))
    gap = round(h * 0.22)   # 留出数字间的空白，避免相邻竖段粘在一起
    total = len(text) * (w + gap) - gap
    x0 = c.X(cx) - total / 2
    y0 = c.Y(cy) - h / 2
    d = c.d
    for ch in text:
        segs = _SEG_MAP.get(ch, "")
        if "a" in segs:
            _hseg(d, x0, x0 + w, y0, t, color)
        if "g" in segs:
            _hseg(d, x0, x0 + w, y0 + h / 2, t, color)
        if "d" in segs:
            _hseg(d, x0, x0 + w, y0 + h, t, color)
        # 竖段中心内缩 t/2，使其完整落在数字框内并与横段端点衔接
        if "f" in segs:
            _vseg(d, x0 + t / 2, y0, y0 + h / 2, t, color)
        if "b" in segs:
            _vseg(d, x0 + w - t / 2, y0, y0 + h / 2, t, color)
        if "e" in segs:
            _vseg(d, x0 + t / 2, y0 + h / 2, y0 + h, t, color)
        if "c" in segs:
            _vseg(d, x0 + w - t / 2, y0 + h / 2, y0 + h, t, color)
        x0 += w + gap
    return total


# ---------------------------------------------------------------------------
# 通用装饰
# ---------------------------------------------------------------------------
def _progress_bar(c: Ctx, x0, y0, x1, y1, ratio,
                  fg=None, bg=None, border=None):
    bg = bg or c.WHITE
    border = border or c.BLACK
    c.rect(x0, y0, x1, y1, fill=bg, outline=border, width=1.5)
    w = (x1 - x0) * max(0.0, min(1.0, ratio))
    if w > 1:
        c.rect(x0, y0, x0 + w, y1, fill=fg or c.RED)


def _corner_mark(c: Ctx, x, y, color=None):
    color = color or c.RED
    c.rect(x, y, x + 8, y + 8, fill=color)


# ---------------------------------------------------------------------------
# 时钟版面（6 种）
# ---------------------------------------------------------------------------
def _clock_seg(c: Ctx) -> None:
    """七段经典：致敬固件 DrawClock，红色日期行 + 巨型七段数字。"""
    c.rect(0, 0, 400, 7, fill=c.RED)
    c.rect(16, 18, 22, 34, fill=c.RED)
    c.text(30, 26, "%04d / %02d / %02d" % (c.now.year, c.now.month, c.now.day),
           21, c.BLACK, anchor="lm", kind="num")
    c.text(386, 26, c.weekday_cn(), 17, c.RED, anchor="rm")
    c.line(16, 44, 384, 44, c.BLACK, 2)

    hh = "%02d" % c.now.hour
    mm = "%02d" % c.now.minute
    h = 108
    seg_w = round(c.S(h) * 0.56)
    gap = round(c.S(h) * 0.22)
    two = 2 * (seg_w + gap) - gap
    colon_w = c.S(22)
    off = (two + colon_w) / 2 / (c.W / 400.0)
    draw_7seg(c, 200 - off, 156, hh, h, c.BLACK)
    # 红色冒号
    cy = c.Y(156)
    for dy in (-h * 0.22, h * 0.22):
        c.d.ellipse([c.X(200) - c.S(7), cy + dy - c.S(7),
                     c.X(200) + c.S(7), cy + dy + c.S(7)], fill=c.RED)
    draw_7seg(c, 200 + off, 156, mm, h, c.BLACK)

    c.line(16, 244, 384, 244, c.RED, 3)
    c.text(20, 268, "第 %d 周" % c.week_index(), 17, c.BLACK, anchor="lm")
    c.text(200, 268, "%s" % c.date_cn(), 17, c.BLACK)
    c.text(380, 268, "今年 %d%%" % c.year_progress(), 17, c.RED, anchor="rm")
    _corner_mark(c, 384, 286)


def _clock_bold(c: Ctx) -> None:
    """极简巨字：左侧红色竖脊 + 超大黑色数字。"""
    c.rect(0, 0, 14, 300, fill=c.RED)
    c.rect(30, 26, 96, 52, fill=c.RED)
    c.text(63, 39, c.weekday_cn(), 15, c.WHITE, kind="bold")
    c.text(206, 142, "%02d:%02d" % (c.now.hour, c.now.minute),
           112, c.BLACK, kind="num")
    c.line(30, 218, 384, 218, c.BLACK, 2)
    c.text(30, 240, "%04d.%02d.%02d" % (c.now.year, c.now.month, c.now.day),
           22, c.BLACK, anchor="lm", kind="num")
    c.text(384, 240, "WEEK %02d" % c.week_index(), 18, c.RED,
           anchor="rm", kind="num")
    c.text(30, 274, "DAY %d / 365" % c.now.timetuple().tm_yday,
           15, c.BLACK, anchor="lm", kind="num")
    c.px_ellipse([c.X(370), c.Y(270), c.X(382), c.Y(282)], fill=c.RED)


def _clock_split(c: Ctx) -> None:
    """双栏对撞：左侧红底白字时间，右侧白底黑字日期信息。"""
    c.rect(0, 0, 186, 300, fill=c.RED)
    c.text(93, 96, "%02d" % c.now.hour, 106, c.WHITE, kind="num")
    c.line(38, 150, 148, 150, c.WHITE, 2)
    c.text(93, 208, "%02d" % c.now.minute, 106, c.WHITE, kind="num")
    c.rect(186, 0, 191, 300, fill=c.BLACK)

    c.text(296, 52, "%04d" % c.now.year, 40, c.BLACK, kind="num")
    c.text(296, 100, "%02d / %02d" % (c.now.month, c.now.day),
           52, c.RED, kind="num")
    c.line(214, 134, 384, 134, c.BLACK, 2)
    c.text(214, 158, c.weekday_cn(), 21, c.BLACK, anchor="lm", kind="bold")
    c.text(384, 158, MONTH_EN[c.now.month - 1], 17, c.BLACK,
           anchor="rm", kind="num")
    _progress_bar(c, 214, 190, 384, 204, c.year_progress() / 100.0,
                  fg=c.RED)
    c.text(214, 226, "今年已过", 15, c.BLACK, anchor="lm")
    c.text(384, 226, "%d%%" % c.year_progress(), 19, c.RED,
           anchor="rm", kind="num")
    c.rect(214, 258, 384, 262, fill=c.BLACK)
    c.text(214, 278, "第 %d 周" % c.week_index(), 15, c.BLACK, anchor="lm")


def _clock_analog(c: Ctx) -> None:
    """指针表盘：黑色刻度 + 红色秒针，下方数字时间。"""
    cx, cy = c.W / 2, c.H * 0.46
    r = min(c.W, c.H) * 0.34
    c.px_ellipse([cx - r, cy - r, cx + r, cy + r],
                 outline=c.RED, width=max(2, c.S(4)))
    c.px_ellipse([cx - r * 0.93, cy - r * 0.93, cx + r * 0.93, cy + r * 0.93],
                 outline=c.BLACK, width=1)
    for i in range(60):
        a = math.radians(i * 6 - 90)
        major = i % 5 == 0
        r1 = r * (0.80 if major else 0.87)
        r2 = r * 0.93
        c.px_line([(cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                   (cx + math.cos(a) * r2, cy + math.sin(a) * r2)],
                  c.BLACK, max(1, c.S(2.5 if major else 1)))
    for i, label in enumerate(["12", "3", "6", "9"]):
        a = math.radians(i * 90 - 90)
        c.px_text((cx + math.cos(a) * r * 0.66,
                   cy + math.sin(a) * r * 0.66),
                  label, 17, c.RED if i == 0 else c.BLACK, kind="num")

    hour = c.now.hour % 12 + c.now.minute / 60.0
    minute = c.now.minute + c.now.second / 60.0
    second = c.now.second
    for angle, length, width, color in (
            (hour * 30 - 90, 0.50, 7, c.BLACK),
            (minute * 6 - 90, 0.72, 4, c.BLACK),
            (second * 6 - 90, 0.80, 2, c.RED)):
        a = math.radians(angle)
        c.px_line([(cx - math.cos(a) * r * 0.08,
                    cy - math.sin(a) * r * 0.08),
                   (cx + math.cos(a) * r * length,
                    cy + math.sin(a) * r * length)],
                  color, max(1, c.S(width)))
    c.px_ellipse([cx - c.S(6), cy - c.S(6), cx + c.S(6), cy + c.S(6)],
                 fill=c.RED)

    c.line(20, 258, 380, 258, c.BLACK, 1.5)
    c.text(20, 280, "%02d:%02d" % (c.now.hour, c.now.minute),
           26, c.BLACK, anchor="lm", kind="num")
    c.text(380, 280, "%s  %s" % (c.date_cn(), c.weekday_cn()),
           18, c.RED, anchor="rm")


def _clock_ring(c: Ctx) -> None:
    """环形进度：双环表示今日/今分进度，中心数字时间。"""
    cx, cy = c.W / 2, c.H * 0.47
    r = min(c.W, c.H) * 0.36
    day_ratio = (c.now.hour * 3600 + c.now.minute * 60 + c.now.second) / 86400.0
    min_ratio = c.now.second / 60.0
    c.px_ellipse([cx - r, cy - r, cx + r, cy + r],
                 outline=c.BLACK, width=1)
    c.d.arc([cx - r, cy - r, cx + r, cy + r], -90,
            -90 + 360 * day_ratio, fill=c.RED, width=max(2, c.S(8)))
    c.d.arc([cx - r * 0.85, cy - r * 0.85, cx + r * 0.85, cy + r * 0.85],
            -90, -90 + 360 * min_ratio, fill=c.BLACK, width=max(1, c.S(3)))
    c.px_text((cx, cy - c.S(12)),
              "%02d:%02d" % (c.now.hour, c.now.minute),
              62, c.BLACK, kind="num")
    c.px_text((cx, cy + c.S(34)), c.weekday_cn(), 17, c.RED, kind="bold")
    c.rect(0, 0, 400, 6, fill=c.RED)
    c.text(20, 22, "%04d.%02d.%02d" % (c.now.year, c.now.month, c.now.day),
           17, c.BLACK, anchor="lm", kind="num")
    c.text(380, 22, "DAY %d%%" % round(day_ratio * 100),
           17, c.RED, anchor="rm", kind="num")
    c.line(20, 274, 380, 274, c.BLACK, 1.5)
    c.text(200, 288, "第 %d 周  ·  今年 %d%%" %
           (c.week_index(), c.year_progress()), 15, c.BLACK)


def _clock_grid(c: Ctx) -> None:
    """仪表网格：红色顶栏 + 大数字 + 24 格小时进度。"""
    c.rect(0, 0, 400, 52, fill=c.RED)
    c.text(20, 26, "%s  %s" % (c.weekday_cn(), c.date_cn()),
           21, c.WHITE, anchor="lm", kind="bold")
    c.text(380, 26, "%04d" % c.now.year, 20, c.WHITE, anchor="rm", kind="num")
    c.text(200, 142, "%02d:%02d" % (c.now.hour, c.now.minute),
           98, c.BLACK, kind="num")
    c.text(200, 198, "%02d" % c.now.second, 20, c.RED, kind="num")
    # 24 格小时条
    x0, x1, y0, y1 = 20, 380, 224, 246
    step = (x1 - x0) / 24.0
    for i in range(24):
        a, b = x0 + i * step, x0 + (i + 1) * step - 2
        if i < c.now.hour:
            c.rect(a, y0, b, y1, fill=c.BLACK)
        elif i == c.now.hour:
            c.rect(a, y0, b, y1, fill=c.RED)
        else:
            c.rect(a, y0, b, y1, fill=c.WHITE, outline=c.BLACK, width=1)
    c.line(20, 262, 380, 262, c.BLACK, 1.5)
    c.text(20, 280, "00", 13, c.BLACK, anchor="lm", kind="num")
    c.text(200, 280, "第 %d 周" % c.week_index(), 15, c.BLACK)
    c.text(380, 280, "23", 13, c.RED, anchor="rm", kind="num")


# ---------------------------------------------------------------------------
# 日历版面（5 种）
# ---------------------------------------------------------------------------
def _calendar_classic(c: Ctx) -> None:
    """经典月历：红色标题栏 + 黑色网格 + 今日红色高亮。"""
    c.rect(0, 0, 400, 44, fill=c.RED)
    c.text(20, 22, "%04d 年 %02d 月" % (c.now.year, c.now.month),
           22, c.WHITE, anchor="lm", kind="bold")
    c.text(380, 22, MONTH_EN[c.now.month - 1], 19, c.WHITE,
           anchor="rm", kind="num")

    x0, x1 = 16, 384
    cw = (x1 - x0) / 7.0
    labels = c.week_labels()
    for i, lab in enumerate(labels):
        cx = x0 + cw * (i + 0.5)
        col = c.RED if (c.week_start + i) % 7 in (0, 6) else c.BLACK
        c.text(cx, 60, lab, 16, col, kind="bold")
    c.line(x0, 74, x1, 74, c.BLACK, 2)

    grid = c.month_grid()
    rows = len(grid)
    top, bottom = 78, 258
    rh = (bottom - top) / rows
    for r, week in enumerate(grid):
        y = top + rh * r
        c.line(x0, y, x1, y, c.BLACK, 1)
        for i, day in enumerate(week):
            x = x0 + cw * i
            c.line(x, y, x, y + rh, c.BLACK, 1)
            if day == 0:
                continue
            cx, cy = x + cw / 2, y + rh / 2
            today = day == c.now.day
            weekend = (c.week_start + i) % 7 in (0, 6)
            if today:
                c.rect(cx - cw * 0.34, cy - rh * 0.36,
                       cx + cw * 0.34, cy + rh * 0.36, fill=c.RED)
                c.text(cx, cy, day, 19, c.WHITE, kind="num")
            else:
                c.text(cx, cy, day, 18,
                       c.RED if weekend else c.BLACK, kind="num")
    c.line(x1, top, x1, bottom, c.BLACK, 1)
    c.line(x0, bottom, x1, bottom, c.BLACK, 1)

    c.rect(16, 268, 22, 284, fill=c.RED)
    c.text(30, 276, "今天  %s  %s" % (c.date_cn(), c.weekday_cn()),
           17, c.BLACK, anchor="lm")
    c.text(384, 276, "第 %d 周" % c.week_index(), 16, c.RED,
           anchor="rm")


def _calendar_bigdate(c: Ctx) -> None:
    """大日期：左侧红色巨号，右侧小月历。"""
    c.rect(0, 0, 172, 300, fill=c.RED)
    c.text(86, 128, "%02d" % c.now.day, 150, c.WHITE, kind="num")
    c.text(86, 218, MONTH_EN[c.now.month - 1], 22, c.WHITE, kind="num")
    c.text(86, 248, "%04d" % c.now.year, 20, c.WHITE, kind="num")
    c.rect(172, 0, 176, 300, fill=c.BLACK)

    c.text(288, 38, c.weekday_cn(), 26, c.BLACK, kind="bold")
    c.text(288, 70, "第 %d 周" % c.week_index(), 17, c.RED)
    c.line(192, 88, 384, 88, c.BLACK, 1.5)

    labels = c.week_labels()
    x0, x1 = 192, 384
    cw = (x1 - x0) / 7.0
    for i, lab in enumerate(labels):
        c.text(x0 + cw * (i + 0.5), 104, lab, 13,
               c.RED if (c.week_start + i) % 7 in (0, 6) else c.BLACK)
    grid = c.month_grid()
    top, rh = 118, 28
    for r, week in enumerate(grid):
        for i, day in enumerate(week):
            if day == 0:
                continue
            cx, cy = x0 + cw * (i + 0.5), top + rh * r + rh / 2
            if day == c.now.day:
                c.ellipse(cx - 10, cy - 10, cx + 10, cy + 10, fill=c.RED)
                c.text(cx, cy, day, 14, c.WHITE, kind="num")
            else:
                c.text(cx, cy, day, 14, c.BLACK, kind="num")
    c.line(192, 268, 384, 268, c.RED, 2)
    c.text(192, 284, "今年 %d%%" % c.year_progress(), 14, c.BLACK, anchor="lm")
    c.text(384, 284, "%02d / %02d" % (c.now.month, c.now.day),
           14, c.RED, anchor="rm", kind="num")


def _calendar_week(c: Ctx) -> None:
    """周视图：七列卡片，今天整列红色反转。"""
    c.rect(0, 0, 400, 42, fill=c.BLACK)
    c.text(20, 21, "本周 · %04d年%02d月" % (c.now.year, c.now.month),
           20, c.WHITE, anchor="lm", kind="bold")
    c.text(380, 21, "W%02d" % c.week_index(), 18, c.RED,
           anchor="rm", kind="num")

    grid = c.month_grid()
    week = next((w for w in grid if c.now.day in w), grid[0])
    labels = c.week_labels()
    cw = 400 / 7.0
    for i in range(7):
        x0, x1 = cw * i, cw * (i + 1)
        today = week[i] == c.now.day
        if today:
            c.rect(x0, 42, x1, 258, fill=c.RED)
        c.rect(x0, 42, x0 + 1.5, 258, fill=c.BLACK)
        cx = (x0 + x1) / 2
        c.text(cx, 68, labels[i], 17,
               c.WHITE if today else c.BLACK, kind="bold")
        c.rect(cx - 12, 84, cx + 12, 86,
               fill=c.WHITE if today else c.RED)
        c.text(cx, 152, week[i] or "", 34,
               c.WHITE if today else c.BLACK, kind="num")
        if today:
            c.text(cx, 208, "今天", 17, c.WHITE, kind="bold")
        else:
            c.text(cx, 208, "·", 17, c.BLACK)
    c.rect(398.5, 42, 400, 258, fill=c.BLACK)
    c.line(0, 258, 400, 258, c.BLACK, 2)
    c.text(20, 278, "周起始: 周%s" % WEEK_CN[c.week_start],
           16, c.BLACK, anchor="lm")
    c.text(380, 278, "%s" % c.weekday_cn(), 17, c.RED, anchor="rm")


def _calendar_strip(c: Ctx) -> None:
    """密集月历条：整月日期铺成点阵，今天红色高亮，下方大日期。"""
    c.rect(0, 0, 400, 38, fill=c.RED)
    c.text(20, 19, "%02d月" % c.now.month, 19, c.WHITE,
           anchor="lm", kind="bold")
    c.text(380, 19, "%04d" % c.now.year, 19, c.WHITE,
           anchor="rm", kind="num")

    days = calendar.monthrange(c.now.year, c.now.month)[1]
    cols = 10
    rows = math.ceil(days / cols)
    x0, y0 = 16, 48
    cw, ch = (384 - 16) / cols, 118 / rows
    for i in range(days):
        day = i + 1
        r, col = divmod(i, cols)
        cx, cy = x0 + cw * (col + 0.5), y0 + ch * (r + 0.5)
        if day == c.now.day:
            c.rect(cx - cw * 0.42, cy - ch * 0.42,
                   cx + cw * 0.42, cy + ch * 0.42, fill=c.RED)
            c.text(cx, cy, day, 14, c.WHITE, kind="num")
        else:
            c.text(cx, cy, day, 14, c.BLACK, kind="num")
    c.line(16, 172, 384, 172, c.BLACK, 2)

    c.text(26, 232, "%02d" % c.now.day, 88, c.BLACK, anchor="lm", kind="num")
    c.rect(130, 196, 134, 268, fill=c.RED)
    c.text(150, 214, c.weekday_cn(), 20, c.BLACK, anchor="lm", kind="bold")
    c.text(150, 244, "第 %d 周" % c.week_index(), 16, c.RED, anchor="lm")
    c.text(384, 214, MONTH_EN[c.now.month - 1], 24, c.BLACK,
           anchor="rm", kind="num")
    c.text(384, 246, "今年 %d%%" % c.year_progress(), 16, c.RED,
           anchor="rm")
    c.line(16, 278, 384, 278, c.BLACK, 1.5)
    c.text(200, 290, "%s" % c.date_cn(), 14, c.BLACK)


def _calendar_minimal(c: Ctx) -> None:
    """极简留白：细线、巨大日期、一周圆点。"""
    c.line(20, 40, 380, 40, c.BLACK, 2)
    c.text(20, 26, "%04d / %02d" % (c.now.year, c.now.month),
           18, c.BLACK, anchor="lm", kind="num")
    c.text(380, 26, c.weekday_cn(), 18, c.RED, anchor="rm", kind="bold")

    c.text(30, 168, "%02d" % c.now.day, 140, c.BLACK, anchor="lm", kind="num")
    c.rect(206, 92, 210, 244, fill=c.RED)
    c.text(226, 118, MONTH_EN[c.now.month - 1], 26, c.BLACK,
           anchor="lm", kind="num")
    c.text(226, 152, "第 %d 周" % c.week_index(), 18, c.RED, anchor="lm")
    c.text(226, 184, "%s" % c.date_cn(), 18, c.BLACK, anchor="lm")
    c.text(226, 216, "今年 %d%%" % c.year_progress(), 16, c.BLACK, anchor="lm")

    c.line(20, 258, 380, 258, c.BLACK, 1.5)
    labels = c.week_labels()
    for i in range(7):
        cx = 60 + i * 47
        c.text(cx, 272, labels[i], 13, c.BLACK)
        active = (c.week_start + i) % 7 == (c.now.weekday() + 1) % 7
        c.ellipse(cx - 5, 284, cx + 5, 294,
                  fill=c.RED if active else c.WHITE,
                  outline=c.BLACK, width=1)


# ---------------------------------------------------------------------------
# 版面注册
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FaceSpec:
    id: str
    name: str
    kind: str                     # "clock" / "calendar"
    desc: str
    draw: Callable[[Ctx], None]


FACES: Tuple[FaceSpec, ...] = (
    FaceSpec("clock_seg", "七段经典", "clock",
             "红色日期行 + 巨型七段数字，接近固件原版时钟", _clock_seg),
    FaceSpec("clock_bold", "极简巨字", "clock",
             "红色竖脊与标签，超大黑色数字，留白最多", _clock_bold),
    FaceSpec("clock_split", "双栏对撞", "clock",
             "左侧红底白字时间，右侧黑红日期信息与进度", _clock_split),
    FaceSpec("clock_analog", "指针表盘", "clock",
             "黑色刻度与指针，红色秒针和外圈", _clock_analog),
    FaceSpec("clock_ring", "环形进度", "clock",
             "红色圆弧表示当日进度，中心数字时间", _clock_ring),
    FaceSpec("clock_grid", "仪表网格", "clock",
             "红色顶栏 + 24 格小时进度条", _clock_grid),
    FaceSpec("calendar_classic", "经典月历", "calendar",
             "红色标题栏、黑色网格，今日红底白字", _calendar_classic),
    FaceSpec("calendar_bigdate", "大日期", "calendar",
             "左侧红色巨号，右侧紧凑小月历", _calendar_bigdate),
    FaceSpec("calendar_week", "周视图", "calendar",
             "七列卡片，今天整列红色反转，受周起始日影响", _calendar_week),
    FaceSpec("calendar_strip", "密集月历", "calendar",
             "整月日期点阵 + 下方大日期信息", _calendar_strip),
    FaceSpec("calendar_minimal", "极简留白", "calendar",
             "细线分割、巨大日期、红色一周圆点", _calendar_minimal),
)

FACES_BY_ID: Dict[str, FaceSpec] = {f.id: f for f in FACES}
KIND_LABELS = {"clock": "时钟", "calendar": "日历"}


def list_faces(kind: Optional[str] = None) -> List[FaceSpec]:
    if kind is None:
        return list(FACES)
    return [f for f in FACES if f.kind == kind]


def get_face(face_id: str) -> FaceSpec:
    return FACES_BY_ID.get(face_id, FACES[0])


def render_face(face_id: str, size: Tuple[int, int] = (400, 300),
                now: Optional[_dt.datetime] = None,
                week_start: int = 0,
                red: Tuple[int, int, int] = RED) -> Image.Image:
    """渲染指定版面，返回严格 RGB 的 PIL 图像。"""
    w, h = int(size[0]), int(size[1])
    if w < 32 or h < 32:
        raise ValueError("画布尺寸过小: %dx%d" % (w, h))
    img = Image.new("RGB", (w, h), WHITE)
    c = Ctx(img, now or _dt.datetime.now(), week_start, red)
    get_face(face_id).draw(c)
    return img


def face_pixels(face_id: str, size: Tuple[int, int] = (400, 300),
                now: Optional[_dt.datetime] = None,
                week_start: int = 0,
                red: Tuple[int, int, int] = RED) -> bytearray:
    """渲染并返回 RGBRGB... 扁平像素，可直接交给 process_pixels。"""
    return bytearray(render_face(face_id, size, now, week_start, red).tobytes())
