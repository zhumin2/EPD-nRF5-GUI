# -*- coding: utf-8 -*-
"""
epd_gui.py — EPD-nRF5 蓝牙墨水屏管理程序（tkinter 桌面 GUI）

配套固件仓库: https://github.com/tsl0922/EPD-nRF5
作者: zhumin2
项目地址: https://github.com/zhumin2/EPD-nRF5-GUI

默认针对 4.2 寸 (400x300) 墨水屏，同时兼容固件支持的其它尺寸/驱动。

运行:
    python epd_gui.py
"""
from __future__ import annotations

import datetime
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog, messagebox, ttk
from typing import Dict, Optional, Tuple

from PIL import Image, ImageTk

from epd_ble import BleController
from epd_dialogs import open_about_dialog, open_config_dialog, open_playlist_dialog
from epd_faces import (RED as FACE_RED, KIND_LABELS, face_pixels, get_face,
                       list_faces, render_face)
from epd_image import (ALGORITHMS, MODES, load_source_image,
                       prepare_image_for_display, process_pixels, render_view)
from epd_settings import load_settings, save_settings

try:
    import windnd
except ImportError:
    windnd = None

# ---------------------------------------------------------------------------
# 常量表：驱动 / 画布尺寸
# ---------------------------------------------------------------------------
# (value, 显示名, 颜色模式, 画布名)
DRIVERS = [
    ("01", "4.2寸 黑白 (UC8176)", "blackWhiteColor", "4.2_400_300"),
    ("03", "4.2寸 三色 (UC8176)", "threeColor", "4.2_400_300"),
    ("04", "4.2寸 黑白 (SSD1619)", "blackWhiteColor", "4.2_400_300"),
    ("02", "4.2寸 三色 (SSD1619)", "threeColor", "4.2_400_300"),
    ("05", "4.2寸 四色 (JD79668)", "fourColor", "4.2_400_300"),
    ("0f", "5.83寸低分 黑白 (UC8159)", "blackWhiteColor", "5.83_600_448"),
    ("0e", "5.83寸低分 三色 (UC8159)", "threeColor", "5.83_600_448"),
    ("11", "5.83寸 黑白 (UC8179)", "blackWhiteColor", "5.83_648_480"),
    ("10", "5.83寸 三色 (UC8179)", "threeColor", "5.83_648_480"),
    ("0d", "5.83寸 四色 (JD79665)", "fourColor", "5.83_648_480"),
    ("06", "7.5寸 黑白 (UC8179)", "blackWhiteColor", "7.5_800_480"),
    ("07", "7.5寸 三色 (UC8179)", "threeColor", "7.5_800_480"),
    ("0c", "7.5寸 四色 (JD79665)", "fourColor", "7.5_800_480"),
    ("08", "7.5寸低分 黑白 (UC8159)", "blackWhiteColor", "7.5_640_384"),
    ("09", "7.5寸低分 三色 (UC8159)", "threeColor", "7.5_640_384"),
    ("0a", "7.5寸HD 黑白 (SSD1677)", "blackWhiteColor", "7.5_880_528"),
    ("0b", "7.5寸HD 三色 (SSD1677)", "threeColor", "7.5_880_528"),
]

CANVAS_SIZES: Dict[str, Tuple[int, int]] = {
    "1.54_152_152": (152, 152), "1.54_200_200": (200, 200),
    "2.13_104_212": (104, 212), "2.13_122_250": (122, 250),
    "2.66_152_296": (152, 296), "2.66_184_360": (184, 360),
    "2.9_128_296": (128, 296), "2.9_168_384": (168, 384),
    "3.5_184_384": (184, 384), "3.5_360_600": (360, 600),
    "3.7_240_416": (240, 416), "3.7_280_480": (280, 480),
    "3.97_800_480": (800, 480), "3.98_768_552": (768, 552),
    "4.2_400_300": (400, 300),
    "5.79_792_272": (792, 272), "5.83_600_448": (600, 448),
    "5.83_648_480": (648, 480),
    "7.5_640_384": (640, 384), "7.5_800_480": (800, 480),
    "7.5_880_528": (880, 528), "10.2_960_640": (960, 640),
    "10.85_1360_480": (1360, 480), "11.6_960_640": (960, 640),
    "4.0E6_600_400": (600, 400), "7.3E6_800_480": (800, 480),
}

MODE_LABELS = {
    "blackWhiteColor": "双色(黑白)",
    "threeColor": "三色(黑白红)",
    "fourColor": "四色(黑白红黄)",
    "sixColor": "六色(黑白红黄蓝绿)",
}
ALG_LABELS = {
    "floydSteinberg": "Floyd-Steinberg",
    "atkinson": "Atkinson", "bayer": "Bayer", "stucki": "Stucki",
    "jarvis": "Jarvis-Judice-Ninke", "none": "无抖动",
}
PREVIEW_MAX = (520, 400)  # 预览显示上限
MIN_SCALE, MAX_SCALE = 0.2, 8.0  # 取景缩放范围

# 程序署名信息（与 EPD-nRF5-GUI.spec 的 Windows 版本资源保持一致）
APP_VERSION = "1.0.0"
APP_AUTHOR = "zhumin2"
APP_GITHUB = "https://github.com/zhumin2/EPD-nRF5-GUI"
APP_FIRMWARE = "https://github.com/tsl0922/EPD-nRF5"


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("墨水屏管理器 · EPD-nRF5 (4.2寸) — by %s" % APP_AUTHOR)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry("%dx%d+20+20" % (min(1000, max(760, sw - 40)),
                                       min(780, max(520, sh - 140))))
        self.root.minsize(760, 520)

        self.ble = BleController()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.preview_gen = 0                 # 丢弃过期的图像处理结果
        self.processed: Optional[bytes] = None
        self.preview_pixels: Optional[bytearray] = None
        self.image_size: Tuple[int, int] = (400, 300)
        self.photo: Optional[ImageTk.PhotoImage] = None
        self._preview_image: Optional[Image.Image] = None
        self.image_path: Optional[str] = None
        self.busy = False

        # 取景变换（缩放 + 平移）：直接决定最终发送到屏幕的数据
        self.view_scale = 1.0            # 1.0 = 铺满画布且居中
        self.view_ox = 0.0               # 归一化平移（相对画布宽/高）
        self.view_oy = 0.0
        self._source_image = None        # 缓存源图，供交互期快速取景预览
        self._view_timer = None          # 停止操作后延迟生成最终预览
        self._drag_start = None
        self._shown_size = (400, 300)    # 预览图在 canvas 上的显示尺寸

        # 偏好持久化与批量轮播状态
        self.settings = load_settings()
        self.playlist = list(self.settings["playlist"])
        self.playlist_interval = int(self.settings["playlist_interval"])
        self.playlist_active = False
        self.playlist_index = 0
        self.playlist_pending_send = False
        self._playlist_timer = None
        self._restore_timer = None
        self.playlist_status = None
        self._config_win = None
        self._playlist_win = None

        # 时钟 / 日历表盘
        self.face_kind = "clock" if get_face(
            self.settings["face_id"]).kind == "clock" else "calendar"
        self.face_id = self.settings["face_id"]
        self.face_auto_var: Optional[tk.BooleanVar] = None
        self.face_interval_var: Optional[tk.StringVar] = None
        self._face_timer = None            # 常驻"走时"定时器（每分钟）
        self._face_retry_timer = None      # 设备忙时的补发重试
        self.face_active = False           # 表盘是否已接管预览/发送链路
        self._face_last_sent_date = None   # 上次实际发起发送的日期
        self._face_last_sent_ts = 0.0      # 上次实际发起发送的时间（护屏节流）
        self._face_thumbs: list = []       # 保活缩略图 PhotoImage
        self._face_photo = None            # 保活大预览 PhotoImage
        self._face_canvas = None
        self.face_name_var: Optional[tk.StringVar] = None
        self.face_mode_var: Optional[tk.StringVar] = None
        self.face_status_var: Optional[tk.StringVar] = None
        self._thumb_canvas = None

        self._build_ui()
        self._restore_settings()
        self._setup_dnd()
        self.ble.start()
        self.root.after(80, self._poll_events)

    # ------------------------------------------------------------------
    # 界面搭建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")

        root = self.root

        # ---- 固定页脚：作者与 GitHub 项目地址 ----
        footer = ttk.Frame(root, padding=(12, 4, 12, 6))
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Label(footer, text="作者: %s" % APP_AUTHOR,
                  foreground="#555").pack(side=tk.LEFT)
        self.link_label = tk.Label(
            footer, text=APP_GITHUB, fg="#0645ad", cursor="hand2",
            font=("Segoe UI", 9, "underline"))
        self.link_label.pack(side=tk.LEFT, padx=(14, 0))
        self.link_label.bind("<Button-1>", lambda e: self.open_github())
        ttk.Button(footer, text="关于…", width=8,
                   command=self.on_about).pack(side=tk.RIGHT)

        # ---- 可滚动的主容器：内容超出窗口时可上下滚动 ----
        outer = ttk.Frame(root)
        outer.pack(fill=tk.BOTH, expand=True)
        self.main_canvas = tk.Canvas(outer, highlightthickness=0)
        vscroll = ttk.Scrollbar(outer, orient=tk.VERTICAL,
                                command=self.main_canvas.yview)
        vscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.main_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        main = ttk.Frame(self.main_canvas, padding=12)
        self._main_window = self.main_canvas.create_window(
            (0, 0), window=main, anchor="nw")
        self.main_canvas.configure(yscrollcommand=vscroll.set)
        # 内容/窗口尺寸变化时更新滚动范围与内容宽度
        main.bind("<Configure>", self._on_main_configure)
        self.main_canvas.bind("<Configure>", self._on_canvas_configure)
        # 鼠标滚轮滚动（Windows / Linux）
        self.main_canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.main_canvas.bind_all("<Button-4>", self._on_mousewheel)
        self.main_canvas.bind_all("<Button-5>", self._on_mousewheel)

        # ---------------- 连接区 ----------------
        conn = ttk.LabelFrame(main, text="蓝牙连接", padding=10)
        conn.pack(fill=tk.X, pady=(0, 8))

        ttk.Button(conn, text="扫描设备", command=self.on_scan, width=12).grid(
            row=0, column=0, padx=(0, 6))
        self.device_combo = ttk.Combobox(conn, width=34, state="readonly")
        self.device_combo.grid(row=0, column=1, padx=(0, 6))
        self.device_combo.bind("<<ComboboxSelected>>", lambda e: None)
        self.devices: list = []
        self.connect_btn = ttk.Button(conn, text="连接", command=self.on_connect,
                                      width=10)
        self.connect_btn.grid(row=0, column=2, padx=(0, 6))
        self.status_var = tk.StringVar(value="未连接")
        self.status_label = ttk.Label(conn, textvariable=self.status_var,
                                      foreground="#b00")
        self.status_label.grid(row=0, column=3, sticky="w")
        self.auto_reconnect_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(conn, text="自动重连",
                        variable=self.auto_reconnect_var,
                        command=self.on_auto_reconnect_changed).grid(
            row=0, column=4, sticky="w", padx=(10, 0))

        ttk.Label(conn, text="驱动:").grid(row=1, column=0, sticky="e", pady=(8, 0))
        self.driver_combo = ttk.Combobox(
            conn, values=[d[1] for d in DRIVERS], width=30, state="readonly")
        self.driver_combo.current(0)
        self.driver_combo.grid(row=1, column=1, sticky="w", pady=(8, 0))
        self.driver_combo.bind("<<ComboboxSelected>>", self.on_driver_changed)
        ttk.Label(conn, text="引脚:").grid(row=1, column=2, sticky="e", pady=(8, 0))
        self.pins_var = tk.StringVar()
        ttk.Entry(conn, textvariable=self.pins_var, width=16).grid(
            row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Button(conn, text="写入配置", command=self.on_set_driver, width=10).grid(
            row=1, column=4, padx=(6, 0), pady=(8, 0))

        # ---------------- 设备控制区 ----------------
        ctrl = ttk.LabelFrame(main, text="设备控制", padding=10)
        ctrl.pack(fill=tk.X, pady=(0, 8))
        buttons = [
            ("日历模式", lambda: self.on_firmware_mode(1)),
            ("时钟模式", lambda: self.on_firmware_mode(2)),
            ("清除屏幕", self.on_clear),
            ("系统休眠", lambda: self.ble.sys_sleep()),
            ("系统复位", lambda: self.ble.sys_reset()),
        ]
        for i, (text, cmd) in enumerate(buttons):
            ttk.Button(ctrl, text=text, command=cmd, width=12).grid(
                row=0, column=i, padx=(0, 8))
        extra = [
            ("屏幕休眠", self.on_epd_sleep),
            ("配置擦除", self.on_cfg_erase),
            ("完整配置…", lambda: open_config_dialog(self)),
            ("批量轮播…", lambda: open_playlist_dialog(self)),
            ("导出日志", self.on_export_log),
        ]
        for i, (text, cmd) in enumerate(extra):
            ttk.Button(ctrl, text=text, command=cmd, width=12).grid(
                row=1, column=i, padx=(0, 8), pady=(8, 0))
        ttk.Label(ctrl, text="原始命令(HEX):").grid(row=2, column=0, sticky="e",
                                                   pady=(10, 0))
        self.cmd_var = tk.StringVar()
        ttk.Entry(ctrl, textvariable=self.cmd_var, width=26).grid(
            row=2, column=1, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(ctrl, text="发送", command=self.on_send_cmd, width=8).grid(
            row=2, column=3, padx=(6, 0), pady=(10, 0))
        ttk.Label(ctrl, text="周起始日:").grid(row=2, column=4, sticky="e",
                                              pady=(10, 0))
        self.week_var = tk.StringVar(value="周日")
        self.week_combo = ttk.Combobox(
            ctrl, textvariable=self.week_var, width=6, state="readonly",
            values=["周日", "周一", "周二", "周三", "周四", "周五", "周六"])
        self.week_combo.current(0)
        self.week_combo.grid(row=2, column=5, sticky="w", pady=(10, 0))
        self.week_combo.bind("<<ComboboxSelected>>", self.on_week_start_changed)

        # ---------------- 工作区：传图 / 表盘 两个页签 ----------------
        self.workbook = ttk.Notebook(main)
        self.workbook.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        img_frame = ttk.Frame(self.workbook, padding=10)
        faces_frame = ttk.Frame(self.workbook, padding=10)
        self.workbook.add(img_frame, text="蓝牙传图")
        self.workbook.add(faces_frame, text="时钟 / 日历表盘")
        self._faces_frame = faces_frame

        left = ttk.Frame(img_frame, padding=(0, 0, 10, 0))
        left.pack(side=tk.LEFT, fill=tk.Y)
        right = ttk.Frame(img_frame)
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # 左侧：选项
        ttk.Button(left, text="选择图片…", command=self.on_open_image,
                   width=18).pack(fill=tk.X, pady=(0, 8))
        self.file_var = tk.StringVar(value="未选择图片")
        ttk.Label(left, textvariable=self.file_var, wraplength=260,
                  foreground="#555").pack(fill=tk.X, pady=(0, 10))

        def add_combo(parent, label, values, default=0, command=None, width=24):
            ttk.Label(parent, text=label).pack(anchor="w")
            combo = ttk.Combobox(parent, values=values, width=width,
                                 state="readonly")
            combo.current(default)
            if command:
                combo.bind("<<ComboboxSelected>>", command)
            combo.pack(fill=tk.X, pady=(2, 8))
            return combo

        self.size_combo = add_combo(
            left, "画布尺寸:", list(CANVAS_SIZES.keys()),
            list(CANVAS_SIZES.keys()).index("4.2_400_300"),
            self.on_options_changed)
        self.mode_combo = add_combo(
            left, "颜色模式:", [MODE_LABELS[m] for m in MODES], 0,
            self.on_options_changed)
        self.alg_combo = add_combo(
            left, "抖动算法:", [ALG_LABELS[a] for a in ALGORITHMS], 0,
            self.on_options_changed)

        self.strength_var = tk.DoubleVar(value=1.0)
        ttk.Label(left, text="抖动强度:").pack(anchor="w")
        ttk.Scale(left, from_=0, to=5, orient=tk.HORIZONTAL,
                  variable=self.strength_var,
                  command=self.on_slider_changed).pack(fill=tk.X)
        self.contrast_var = tk.DoubleVar(value=1.2)
        ttk.Label(left, text="对比度:").pack(anchor="w")
        ttk.Scale(left, from_=0.5, to=2.0, orient=tk.HORIZONTAL,
                  variable=self.contrast_var,
                  command=self.on_slider_changed).pack(fill=tk.X, pady=(0, 8))

        adv = ttk.Frame(left)
        adv.pack(fill=tk.X)
        ttk.Label(adv, text="MTU:").grid(row=0, column=0, sticky="e")
        self.mtu_var = tk.IntVar(value=20)
        ttk.Spinbox(adv, from_=20, to=512, textvariable=self.mtu_var,
                    width=6, command=self.on_mtu_changed).grid(row=0, column=1,
                                                               sticky="w", padx=(4, 12))
        ttk.Label(adv, text="确认间隔:").grid(row=0, column=2, sticky="e")
        self.interleaved_var = tk.IntVar(value=50)
        ttk.Spinbox(adv, from_=0, to=500, textvariable=self.interleaved_var,
                    width=6, command=self.on_mtu_changed).grid(row=0, column=3,
                                                               sticky="w", padx=(4, 0))

        ttk.Button(left, text="生成预览", command=self.reprocess,
                   width=18).pack(fill=tk.X, pady=(12, 6))
        self.send_btn = ttk.Button(left, text="发送到屏幕", command=self.on_send,
                                   width=18, state=tk.DISABLED)
        self.send_btn.pack(fill=tk.X)

        # 右侧：预览（支持滚轮缩放、拖拽平移取景）
        bar = ttk.Frame(right)
        bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(bar, text="预览 · 滚轮缩放 / 拖拽平移",
                  foreground="#555").pack(side=tk.LEFT)
        ttk.Button(bar, text="适应", width=6,
                   command=self.on_reset_view).pack(side=tk.RIGHT, padx=(2, 0))
        self.zoom_var = tk.StringVar(value="100%")
        ttk.Label(bar, textvariable=self.zoom_var, width=6,
                  anchor="e").pack(side=tk.RIGHT, padx=(2, 0))
        ttk.Button(bar, text="+", width=3,
                   command=lambda: self._zoom_by(1.25)).pack(side=tk.RIGHT, padx=2)
        ttk.Button(bar, text="−", width=3,
                   command=lambda: self._zoom_by(1 / 1.25)).pack(side=tk.RIGHT)

        self.canvas = tk.Canvas(right, bg="#dedede", width=PREVIEW_MAX[0],
                                height=PREVIEW_MAX[1])
        self.canvas.pack(fill=tk.X)
        self.canvas.bind("<Configure>", lambda e: self._redraw_preview())
        self.canvas.bind("<MouseWheel>", self._on_preview_wheel)
        self.canvas.bind("<Button-4>", self._on_preview_wheel)
        self.canvas.bind("<Button-5>", self._on_preview_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_view_press)
        self.canvas.bind("<B1-Motion>", self._on_view_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_view_release)
        self.canvas.bind("<Double-Button-1>", lambda e: self.on_reset_view())
        self.progress_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.progress_var,
                  foreground="#060").pack(anchor="w", pady=(6, 0))
        self.pb = ttk.Progressbar(right, mode="indeterminate", length=200)

        # ---------------- 日志区 ----------------
        log_frame = ttk.LabelFrame(main, text="日志", padding=6)
        log_frame.pack(fill=tk.X)
        self.log_text = tk.Text(log_frame, height=7, state=tk.DISABLED)
        self.log_text.pack(fill=tk.X, side=tk.LEFT, expand=True)
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.configure(yscrollcommand=scroll.set)
        ttk.Button(log_frame, text="清空", command=self.on_clear_log,
                   width=8).pack(side=tk.RIGHT, padx=(6, 0))

        # 表盘页依赖前面的选项控件，放在最后构建
        self._build_faces_tab(self._faces_frame)

    # ------------------------------------------------------------------
    # 滚动容器回调
    # ------------------------------------------------------------------
    def _on_main_configure(self, event=None) -> None:
        # 更新可滚动区域，使其覆盖全部内容
        self.main_canvas.configure(scrollregion=self.main_canvas.bbox("all"))

    def _on_canvas_configure(self, event) -> None:
        # 让内容宽度始终跟随窗口宽度，避免内容过宽被裁
        self.main_canvas.itemconfig(self._main_window, width=event.width)

    def _on_mousewheel(self, event) -> None:
        # 在日志框等文本控件上滚动时，交还给控件自身处理
        widget = getattr(event, "widget", None)
        if widget is self.canvas:  # 预览区滚轮用于缩放，不滚动主界面
            return
        if widget is not None and str(widget.winfo_class()) in ("Text", "Listbox"):
            return
        if event.type == tk.EventType.MouseWheel:
            delta = -1 * (event.delta // 120)
        elif event.type == tk.EventType.ButtonPress and event.num == 4:
            delta = -1
        elif event.type == tk.EventType.ButtonPress and event.num == 5:
            delta = 1
        else:
            return
        self.main_canvas.yview_scroll(delta, "units")

    # ------------------------------------------------------------------
    # 署名 / 关于
    # ------------------------------------------------------------------
    def open_github(self) -> None:
        """在默认浏览器打开项目 GitHub 页面。"""
        try:
            webbrowser.open(APP_GITHUB)
            self._log("已打开项目地址: %s" % APP_GITHUB)
        except Exception as exc:
            messagebox.showinfo("项目地址", "%s\n\n%s" % (APP_GITHUB, exc))

    def on_about(self) -> None:
        open_about_dialog(self, {
            "version": APP_VERSION,
            "author": APP_AUTHOR,
            "github": APP_GITHUB,
            "firmware": APP_FIRMWARE,
        })

    # ------------------------------------------------------------------
    # 设置持久化 / 拖放 / 日志导出
    # ------------------------------------------------------------------
    def _restore_settings(self) -> None:
        s = self.settings
        self._connected_address = s["address"]
        if s["address"]:
            name = s["device_name"] or "上次设备"
            self.devices = [{"name": name, "address": s["address"]}]
            self.device_combo["values"] = ["%s  [%s]" % (name, s["address"])]
            self.device_combo.current(0)
        for i, d in enumerate(DRIVERS):
            if d[0] == s["driver"]:
                self.driver_combo.current(i)
                break
        self.pins_var.set(s["pins"])
        if s["canvas_size"] in CANVAS_SIZES:
            self.size_combo.set(s["canvas_size"])
        self.mode_combo.current(max(0, min(s["mode_index"], len(MODES) - 1)))
        self.alg_combo.current(max(0, min(s["alg_index"], len(ALGORITHMS) - 1)))
        self.strength_var.set(s["strength"])
        self.contrast_var.set(s["contrast"])
        self.mtu_var.set(s["mtu"])
        self.interleaved_var.set(s["interleaved"])
        self.ble.mtu, self.ble.interleaved = s["mtu"], s["interleaved"]
        self.auto_reconnect_var.set(s["auto_reconnect"])
        self.ble.auto_reconnect = s["auto_reconnect"]
        self.week_combo.current(min(s["week_start"], 6))
        self._log("已恢复上次的设备与参数设置")
        # 表盘页：恢复上次选中的版面、类型与自动刷新设置
        self.face_id = s["face_id"]
        self.face_kind = get_face(self.face_id).kind
        self.face_kind_var.set(KIND_LABELS[self.face_kind])
        self.face_auto_var.set(bool(s["face_auto"]))
        self.face_interval_var.set(self._interval_label(s["face_interval"]))
        self._face_update_mode_hint()
        self._face_select(self.face_id, render=False)
        # 自动更新开启时激活表盘模式，连接后即开始自动走时与发送；
        # 关闭时只保留选中状态，不接管图片预览。
        if self.face_auto_var.get():
            self._face_select(self.face_id)
            self._log("表盘自动更新已就绪: %s（连接后自动发送）" %
                      get_face(self.face_id).name)
        # 常驻走时定时器：即使不自动发送，桌面预览也每分钟更新
        self._face_clock_schedule()
        self._log("已恢复表盘: %s" % get_face(self.face_id).name)
        path = s["image_path"]
        if s["auto_load_image"] and path and os.path.isfile(path):
            # 延后到界面完成布局后再处理，避免阻塞启动
            self._restore_timer = self.root.after(
                300, lambda p=path: self._load_image_path(p))
            self._log("正在恢复上次图片: %s" % os.path.basename(path))

    def _save_settings(self) -> None:
        s = self.settings
        s["address"] = getattr(self, "_connected_address", "")
        s["device_name"] = ""
        if self.devices:
            idx = self.device_combo.current()
            if 0 <= idx < len(self.devices):
                s["address"] = self.devices[idx]["address"]
                s["device_name"] = self.devices[idx]["name"]
        s["driver"] = DRIVERS[self.driver_combo.current()][0]
        s["pins"] = self.pins_var.get().strip()
        s["canvas_size"] = self.size_combo.get()
        s["mode_index"] = self.mode_combo.current()
        s["alg_index"] = self.alg_combo.current()
        s["strength"] = float(self.strength_var.get())
        s["contrast"] = float(self.contrast_var.get())
        s["mtu"] = int(self.mtu_var.get())
        s["interleaved"] = int(self.interleaved_var.get())
        s["auto_reconnect"] = bool(self.auto_reconnect_var.get())
        s["week_start"] = self.week_combo.current()
        s["image_path"] = self.image_path or ""
        s["playlist"] = list(self.playlist)
        s["playlist_interval"] = int(self.playlist_interval)
        s["face_id"] = self.face_id
        s["face_auto"] = bool(self.face_auto_var.get()) if self.face_auto_var else False
        s["face_interval"] = self._face_interval_seconds()
        save_settings(s)

    def _setup_dnd(self) -> None:
        if windnd is None:
            return
        try:
            windnd.hook_dropfiles(self.root, self._on_drop_files,
                                  force_unicode=True)
            self._log("已启用拖放：可把图片文件直接拖到窗口")
        except Exception as exc:  # noqa: BLE001
            self._log("拖放功能不可用: %s" % exc)

    def _on_drop_files(self, files) -> None:
        exts = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
        for item in files:
            path = item.decode("utf-8", errors="replace") if isinstance(
                item, bytes) else str(item)
            if os.path.isfile(path) and path.lower().endswith(exts):
                self._log("拖放打开图片: %s" % path)
                self.root.after(0, lambda p=path: self._load_image_path(p))
                return
        self._log("拖入的文件不是支持的图片格式")

    def on_export_log(self) -> None:
        path = filedialog.asksaveasfilename(
            title="导出日志", defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_text.get("1.0", tk.END))
            self._log("日志已导出: %s" % path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("导出失败", str(exc))

    # ------------------------------------------------------------------
    # P1: 固件命令界面
    # ------------------------------------------------------------------
    def on_epd_sleep(self) -> None:
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        self.ble.epd_sleep()
        self._log("屏幕休眠指令已发送（仅屏幕休眠，MCU 仍在线）")

    def on_cfg_erase(self) -> None:
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        if messagebox.askyesno(
                "确认配置擦除",
                "将清除设备保存的全部配置（引脚/驱动/唤醒引脚等）并重启。\n"
                "重启后需要重新写入配置，确定继续?"):
            self.ble.cfg_erase()
            self._log("配置擦除指令已发送，设备即将重启")

    def on_week_start_changed(self, event=None) -> None:
        day = self.week_combo.current()
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备；该设置会在下次连接后保留")
            return
        self.ble.set_week_start(day)
        self._log("周起始日已设为: %s" % self.week_var.get())
        # 日历类版面的列顺序依赖周起始日，需要重绘缩略图与当前预览
        self._render_face_thumbs()
        try:
            if self.workbook.index(self.workbook.select()) == 1:
                self._face_render(send=False)
        except Exception:
            pass

    def on_config_written(self, data: bytes) -> None:
        """完整配置对话框写入成功后同步主界面。"""
        self.week_combo.current(min(data[12], 6))
        val = "%02x" % data[7]
        for i, d in enumerate(DRIVERS):
            if d[0] == val:
                self.driver_combo.current(i)
                break

    # ------------------------------------------------------------------
    # 批量轮播
    # ------------------------------------------------------------------
    def playlist_start(self) -> None:
        self.playlist_active = True
        self.playlist_index = 0
        self.playlist_pending_send = False
        self._log("批量轮播开始：%d 张，间隔 %d 秒" %
                  (len(self.playlist), self.playlist_interval))
        self.playlist_play_next()

    def playlist_stop(self) -> None:
        self.playlist_active = False
        self.playlist_pending_send = False
        if self._playlist_timer is not None:
            try:
                self.root.after_cancel(self._playlist_timer)
            except Exception:
                pass
            self._playlist_timer = None
        if self.playlist_status is not None:
            self.playlist_status.set("已停止")
        self._log("批量轮播已停止")

    def playlist_play_next(self) -> None:
        self._playlist_timer = None
        if not self.playlist_active:
            return
        if not self.playlist:
            self.playlist_stop()
            return
        if not self.ble.connected:
            self._log("轮播等待：设备未连接，10 秒后重试")
            self._playlist_timer = self.root.after(10000,
                                                   self.playlist_play_next)
            return
        if self.busy:
            self._playlist_timer = self.root.after(3000,
                                                   self.playlist_play_next)
            return
        idx = self.playlist_index % len(self.playlist)
        path = self.playlist[idx]
        self.playlist_index += 1
        if self.playlist_status is not None:
            self.playlist_status.set("轮播中 · 第 %d/%d 张" %
                                     (idx + 1, len(self.playlist)))
        self._log("轮播处理第 %d/%d 张: %s" %
                  (idx + 1, len(self.playlist), os.path.basename(path)))
        # preview_ready 事件会自动触发 _do_send()
        self.playlist_pending_send = True
        self._load_image_path(path)

    def playlist_schedule_next(self, reason: str = "") -> None:
        if not self.playlist_active or self._playlist_timer is not None:
            return
        if self.playlist_status is not None:
            self.playlist_status.set("等待下一张…" + reason)
        delay = max(10, int(self.playlist_interval)) * 1000
        self._playlist_timer = self.root.after(delay, self.playlist_play_next)
        self._log("轮播：%d 秒后发送下一张%s" %
                  (self.playlist_interval, reason))

    # ------------------------------------------------------------------
    # 事件轮询（GUI 线程）
    # ------------------------------------------------------------------
    def _poll_events(self) -> None:
        try:
            while True:
                kind, args = self.ble.events.get_nowait()
                self._handle_event(kind, args)
        except queue.Empty:
            pass
        self.root.after(80, self._poll_events)

    def _handle_event(self, kind: str, args: tuple) -> None:
        if kind == "log":
            self._log(args[0])
        elif kind == "error":
            self._log("错误: %s" % args[0])
            messagebox.showerror("错误", args[0])
            self.busy = False
            self._update_buttons()
            self.playlist_schedule_next("（上次发送失败）")
        elif kind == "status":
            self.progress_var.set(args[0])
        elif kind == "connected":
            ok = args[0]
            reason = args[1] if len(args) > 1 else ""
            self.status_var.set("已连接: %s" % reason if ok else "未连接")
            self.status_label.configure(foreground="#060" if ok else "#b00")
            self.connect_btn.configure(text="断开" if ok else "连接")
            if ok and getattr(self, "face_active", False) and \
                    self.face_auto_var is not None and self.face_auto_var.get():
                # 连接/重连成功后补发一次，让屏幕时间立刻恢复
                self.root.after(2500, self._face_retry)
            if not ok:
                # 断线时复位"进行中"状态，避免发送按钮被永久禁用；
                # 已处理的图片是本地数据，保留它以便重连后可直接重发。
                self.busy = False
                self.pb.stop()
                self.pb.pack_forget()
                if reason and reason not in ("本机主动断开", "连接流程未完成"):
                    self._log("连接中断: %s" % reason)
            self._update_buttons()
        elif kind == "mtu_detected":
            # 固件通知上报的实际 MTU，同步到界面避免与手动设置不一致
            self.mtu_var.set(args[0])
        elif kind == "full_config":
            # 固件在订阅 CCCD 时发来完整 epd_config_t（13 字节）
            # MODE_PICTURE=0 / MODE_CALENDAR=1 / MODE_CLOCK=2 (GUI/GUI.h)
            cfg = bytes.fromhex(args[0])
            if len(cfg) >= 13:
                self.week_combo.current(min(cfg[12], 6))
                mode = cfg[11]
                names = {0: "图片（固件不自动刷新）",
                         1: "日历（固件每天 0 点自动刷新）",
                         2: "时钟（固件每分钟自动刷新）"}
                self._log("已读取设备完整配置: 显示模式=%s, 周起始=%s" %
                          (names.get(mode, "未知(%d)" % mode),
                           self.week_var.get()))
        elif kind == "devices":
            self.devices = args[0]
            self.device_combo["values"] = [
                "%s  [%s]" % (d["name"], d["address"]) for d in self.devices]
            if self.devices:
                self.device_combo.current(0)
            self._update_buttons()
        elif kind == "notify_config":
            pins, driver = args
            if pins:
                self.pins_var.set(pins)
            if driver:
                self._select_driver_by_value(driver)
        elif kind == "notify_text":
            self._log("设备: %s" % args[0])
        elif kind == "progress":
            self.progress_var.set(args[0])
            if not self.pb.winfo_manager():
                self.pb.pack(anchor="w", fill=tk.X, pady=(2, 0))
            self.pb.start(12)
        elif kind == "image_done":
            self.pb.stop()
            self.pb.pack_forget()
            self.busy = False
            self._update_buttons()
            self.playlist_schedule_next()
        elif kind == "image_error":
            self.progress_var.set("图片处理失败，请查看日志")
            self._log("错误: %s" % args[0])
            messagebox.showerror("图片处理失败", args[0])
        elif kind == "preview_ready":
            gen, processed, pixels, size, path, view = args
            # 丢弃过期结果：换图、改参数或调整视图期间的旧任务不能覆盖
            # 最新状态，否则 processed 会与当前预览不一致导致误发。
            # 选图/改参数已有即时反馈，最终一次任务必定匹配，不会卡住。
            if path != self.image_path or gen != self.preview_gen:
                return
            if view != (self.view_scale, self.view_ox, self.view_oy):
                return
            self.processed = processed
            self.preview_pixels = pixels
            self.image_size = size
            self._show_preview(pixels, size)
            self.file_var.set(os.path.basename(path) if path else "未选择图片")
            self.progress_var.set("预览已就绪")
            self._log("预览已生成: %d×%d" % (size[0], size[1]))
            self.send_btn.configure(
                state=tk.NORMAL if self.ble.connected and not self.busy
                else tk.DISABLED)
            # 轮播模式：预览就绪后自动发送，不弹确认框
            if self.playlist_active and self.playlist_pending_send:
                self.playlist_pending_send = False
                self._do_send()

    def _log(self, text: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def on_clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _update_buttons(self) -> None:
        connected = self.ble.connected
        can_send = connected and self.processed is not None and not self.busy
        self.send_btn.configure(state=tk.NORMAL if can_send else tk.DISABLED)
        self.connect_btn.configure(state=tk.NORMAL)

    # ------------------------------------------------------------------
    # 时钟 / 日历表盘（黑白红三色版面）
    # ------------------------------------------------------------------
    FACE_INTERVALS = {"1 分钟": 60, "2 分钟": 120, "5 分钟": 300,
                      "10 分钟": 600, "30 分钟": 1800, "1 小时": 3600}
    THUMB_COLS = 2
    THUMB_W, THUMB_H, THUMB_CELL_W, THUMB_CELL_H = 132, 99, 150, 126

    def _build_faces_tab(self, parent) -> None:
        top = ttk.Frame(parent)
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="类型:").pack(side=tk.LEFT)
        self.face_kind_var = tk.StringVar(value=KIND_LABELS[self.face_kind])
        for kind in ("clock", "calendar"):
            ttk.Radiobutton(top, text=KIND_LABELS[kind] + "表盘",
                            value=KIND_LABELS[kind],
                            variable=self.face_kind_var,
                            command=self.on_face_kind_changed).pack(
                side=tk.LEFT, padx=(4, 12))
        self.face_mode_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.face_mode_var,
                  foreground="#b00").pack(side=tk.LEFT)
        ttk.Button(top, text="切换到三色", width=11,
                   command=self.on_face_use_three_color).pack(side=tk.RIGHT)

        body = ttk.Frame(parent)
        body.pack(fill=tk.BOTH, expand=True)
        left = ttk.Frame(body)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        ttk.Label(left, text="选择版面").pack(anchor="w", pady=(0, 4))
        self._thumb_canvas = tk.Canvas(
            left, width=self.THUMB_CELL_W * self.THUMB_COLS,
            height=self.THUMB_CELL_H * 3, bg="#f2f2f2",
            highlightthickness=1, highlightbackground="#ccc")
        self._thumb_canvas.pack()
        self._thumb_canvas.bind("<Button-1>", self.on_face_thumb_click)
        ttk.Label(left, text="点击缩略图切换", foreground="#666").pack(
            anchor="w", pady=(4, 0))

        right = ttk.Frame(body)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._face_canvas = tk.Canvas(right, width=400, height=300,
                                      bg="#dedede", highlightthickness=0)
        self._face_canvas.pack()
        self.face_name_var = tk.StringVar(value="")
        self.face_desc_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.face_name_var,
                  font=("TkDefaultFont", 11, "bold")).pack(
            anchor="w", pady=(8, 2))
        ttk.Label(right, textvariable=self.face_desc_var, wraplength=400,
                  foreground="#555").pack(anchor="w")

        bar = ttk.Frame(right)
        bar.pack(fill=tk.X, pady=(8, 0))
        self.face_auto_var = tk.BooleanVar(value=bool(self.settings["face_auto"]))
        ttk.Checkbutton(bar, text="自动更新时间/日期",
                        variable=self.face_auto_var,
                        command=self.on_face_auto_changed).pack(side=tk.LEFT)
        self.face_interval_var = tk.StringVar(value=self._interval_label(
            self.settings["face_interval"]))
        interval_combo = ttk.Combobox(
            bar, textvariable=self.face_interval_var, width=9,
            state="readonly", values=list(self.FACE_INTERVALS.keys()))
        interval_combo.pack(side=tk.LEFT, padx=(6, 0))
        interval_combo.bind("<<ComboboxSelected>>", self.on_face_auto_changed)
        ttk.Button(bar, text="同步设备时间", width=12,
                   command=self.on_face_sync_time).pack(side=tk.RIGHT)

        bar2 = ttk.Frame(right)
        bar2.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(bar2, text="生成到预览", width=14,
                   command=self.on_face_generate).pack(side=tk.LEFT)
        ttk.Button(bar2, text="发送到屏幕", width=14,
                   command=self.on_face_send).pack(side=tk.LEFT, padx=6)
        self.face_status_var = tk.StringVar(value="")
        ttk.Label(bar2, textvariable=self.face_status_var,
                  foreground="#060").pack(side=tk.LEFT, padx=(10, 0))
        self.face_tip_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.face_tip_var, wraplength=400,
                  foreground="#a60").pack(anchor="w", pady=(6, 0))

        self._face_update_mode_hint()
        self._face_select(self.face_id, render=False)
        self._face_update_tip()

    def _interval_label(self, seconds) -> str:
        for label, value in self.FACE_INTERVALS.items():
            if value == int(seconds):
                return label
        return "1 分钟"

    def _face_interval_seconds(self) -> int:
        label = self.face_interval_var.get() if self.face_interval_var else "1 分钟"
        return self.FACE_INTERVALS.get(label, 60)

    def _face_three_color(self) -> bool:
        return MODES[self.mode_combo.current()] in (
            "threeColor", "fourColor", "sixColor")

    def _face_update_mode_hint(self) -> None:
        if self.face_mode_var is None:
            return
        mode = MODES[self.mode_combo.current()]
        if mode == "threeColor":
            text = "黑白红三色 · 版面完整呈现"
        elif mode == "blackWhiteColor":
            text = "黑白模式 · 红色将显示为黑色"
        else:
            text = "%s · 含红色通道" % MODE_LABELS[mode]
        self.face_mode_var.set(text)

    def _render_face_thumbs(self) -> None:
        cv = self._thumb_canvas
        if cv is None:
            return
        cv.delete("all")
        self._face_thumbs = []
        red = FACE_RED if self._face_three_color() else (0, 0, 0)
        now = datetime.datetime.now()
        week = self.week_combo.current()
        for i, face in enumerate(list_faces(self.face_kind)):
            col, row = i % self.THUMB_COLS, i // self.THUMB_COLS
            x0, y0 = col * self.THUMB_CELL_W, row * self.THUMB_CELL_H
            img = render_face(face.id, (self.THUMB_W, self.THUMB_H),
                              now, week, red)
            photo = ImageTk.PhotoImage(img)
            self._face_thumbs.append(photo)
            cv.create_image(x0 + 9, y0 + 3, image=photo, anchor="nw")
            cv.create_text(x0 + self.THUMB_CELL_W / 2, y0 + 112,
                           text=face.name, fill="#222")
            if face.id == self.face_id:
                cv.create_rectangle(x0 + 2, y0 + 2,
                                   x0 + self.THUMB_CELL_W - 2,
                                   y0 + self.THUMB_CELL_H - 2,
                                   outline="#d00", width=3)

    def on_face_thumb_click(self, event) -> None:
        col = int(event.x // self.THUMB_CELL_W)
        row = int(event.y // self.THUMB_CELL_H)
        idx = row * self.THUMB_COLS + col
        faces = list_faces(self.face_kind)
        if 0 <= idx < len(faces):
            self._face_select(faces[idx].id)

    def on_face_kind_changed(self) -> None:
        kind = "calendar" if self.face_kind_var.get() == KIND_LABELS["calendar"] \
            else "clock"
        self.face_kind = kind
        self._face_select(list_faces(kind)[0].id)
        self._log("表盘类型切换为: %s" % KIND_LABELS[kind])

    def _face_select(self, face_id: str, render: bool = True) -> None:
        self.face_id = face_id
        face = get_face(face_id)
        self.face_kind = face.kind
        if getattr(self, "face_kind_var", None) is not None:
            self.face_kind_var.set(KIND_LABELS[face.kind])
        if self.face_name_var is not None:
            self.face_name_var.set("%s表盘 · %s" %
                                   (KIND_LABELS[face.kind], face.name))
            self.face_desc_var.set(face.desc)
        self._render_face_thumbs()
        self._face_update_tip()
        if render:
            self._face_render(send=False)

    def _make_face_data(self):
        """按当前画布尺寸/颜色模式生成表盘，返回 (打包数据, 预览像素, 尺寸)。"""
        mode, _, width, height = self._current_options()
        red = FACE_RED if self._face_three_color() else (0, 0, 0)
        pixels = face_pixels(self.face_id, (width, height),
                             datetime.datetime.now(),
                             self.week_combo.current(), red)
        # 版面本身已是黑白红三色，不做抖动，避免误差扩散破坏纯色块
        processed, _, preview = process_pixels(
            pixels, width, height, "none", 1.0, mode)
        return processed, preview, (width, height)

    def _face_show_preview(self, pixels: bytearray, size) -> None:
        if self._face_canvas is None:
            return
        img = Image.frombytes("RGB", size, bytes(pixels))
        img.thumbnail((392, 292), Image.Resampling.LANCZOS)
        self._face_photo = ImageTk.PhotoImage(img)
        self._face_canvas.delete("all")
        self._face_canvas.create_image(200, 150, image=self._face_photo,
                                       anchor=tk.CENTER)

    def _face_render(self, send: bool = False, reason: str = "定时") -> bool:
        try:
            processed, preview, size = self._make_face_data()
        except Exception as exc:  # noqa: BLE001
            self._log("表盘生成失败: %s" % exc)
            if self.face_status_var is not None:
                self.face_status_var.set("生成失败")
            return False
        # 使所有在途的普通图片处理结果作废
        self.face_active = True
        self.preview_gen += 1
        self.image_path = None
        self._source_image = None
        self.processed = processed
        self.preview_pixels = preview
        self.image_size = size
        self.view_scale, self.view_ox, self.view_oy = 1.0, 0.0, 0.0
        self._show_preview(preview, size)
        self._face_show_preview(preview, size)
        self.file_var.set("表盘: %s" % get_face(self.face_id).name)
        self.progress_var.set("表盘已就绪")
        self._update_buttons()
        if self.face_status_var is not None:
            state = "自动更新中" if (self.face_auto_var is not None and
                                 self.face_auto_var.get()) else "仅本地预览"
            self.face_status_var.set(
                "%s · %s" % (datetime.datetime.now().strftime("%H:%M"), state))
        if send:
            self._face_try_send(reason)
        return True

    def _face_try_send(self, reason: str) -> bool:
        """统一的自动发送入口：护屏节流，避免短时间内重复全刷。

        三色屏一次全刷耗时数秒且会加快老化；重连补发、忙碌补发、整分定时
        可能挤在同一分钟，这里用「最小全刷间隔」挡掉多余的那几次。
        只有真正发起发送时才记录 _face_last_sent_date / _face_last_sent_ts，
        否则日历表盘会被误判为"今天已刷过"而不再重试。
        """
        if not self.ble.connected:
            self._log("自动更新：设备未连接，本轮仅更新预览")
            return False
        if self.busy or self.playlist_active:
            self._log("自动更新：设备正忙，15 秒后重试")
            self._face_cancel_retry()
            self._face_retry_timer = self.root.after(15000, self._face_retry)
            return False
        gap = max(45, self._face_interval_seconds() - 20)
        elapsed = time.time() - self._face_last_sent_ts
        if elapsed < gap:
            self._log("自动更新：距上次全刷仅 %.0f 秒，跳过本轮（护屏）" %
                      elapsed)
            return False
        self._face_last_sent_ts = time.time()
        self._face_last_sent_date = datetime.date.today()
        self._log("自动更新发送(%s): %s" %
                  (reason, get_face(self.face_id).name))
        self._do_send()
        return True

    def on_face_generate(self) -> None:
        self._face_render(send=False)
        self._log("已生成表盘到预览: %s" % get_face(self.face_id).name)

    def on_face_send(self) -> None:
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        if self.busy:
            messagebox.showinfo("提示", "设备正在处理上一项任务")
            return
        name = get_face(self.face_id).name
        if not messagebox.askyesno(
                "确认发送", "将把「%s」表盘以图片方式发送到屏幕。\n"
                "发送期间请勿操作设备，是否继续?" % name):
            return
        if self._face_render(send=False):
            self._do_send()
            self._log("表盘已发送: %s" % name)

    def on_face_sync_time(self) -> None:
        """固件内置日历/时钟模式（与本页的图片表盘是两套机制）。"""
        clock = self.face_kind == "clock"
        if clock and not messagebox.askyesno(
                "确认切换",
                "固件时钟模式使用全刷，多用于修复老化屏残影，不建议长期开启。\n"
                "切换后设备会靠自身时钟自动走时，无需本程序常驻。\n"
                "是否切换到固件时钟模式?"):
            return
        self.on_firmware_mode(2 if clock else 1, confirm_clock=False)

    def on_firmware_mode(self, mode: int, confirm_clock: bool = True) -> None:
        """切到固件内置日历(1)/时钟(2)模式并校时。

        固件自带软件 RTC，切换后设备自行走时；但自定义表盘的定时发送会把
        固件刚画好的界面覆盖掉并切回图片模式，因此先暂停自动发送。
        """
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        if mode == 2 and confirm_clock and not messagebox.askyesno(
                "确认切换",
                "固件时钟模式使用全刷，多用于修复老化屏残影，不建议长期开启。\n"
                "是否切换到固件时钟模式?"):
            return
        if getattr(self, "face_auto_var", None) is not None and \
                self.face_auto_var.get():
            self.face_auto_var.set(False)
            self._face_cancel_retry()
            self._face_update_tip()
            self._log("已暂停自定义表盘的自动发送，避免覆盖固件界面")
        self.ble.sync_time(mode)
        self._log("已请求固件%s模式并同步时间；设备将自行走时（%s）" %
                  ("时钟" if mode == 2 else "日历",
                   "每分钟全刷" if mode == 2 else "每天 0 点全刷"))

    def on_face_use_three_color(self) -> None:
        self.mode_combo.current(MODES.index("threeColor"))
        self._face_update_mode_hint()
        self._face_render(send=False)
        self._log("已切换为三色模式，表盘按黑/白/红重新生成")

    def _face_update_tip(self) -> None:
        if getattr(self, "face_tip_var", None) is None:
            return
        if self.face_auto_var is not None and self.face_auto_var.get():
            extra = (" 每分钟全刷对三色屏损耗大，建议选 5 分钟以上。"
                     if self._face_interval_seconds() < 300 else "")
            self.face_tip_var.set(
                "桌面预览每分钟走时；时钟表盘每 %s 自动重刷设备，日历表盘跨天自动更新。"
                "连续全刷有最短间隔保护，不会重复刷屏。%s"
                % (self.face_interval_var.get(), extra))
        else:
            self.face_tip_var.set(
                "桌面预览每分钟走时；图片模式下屏幕不会自行更新，"
                "可点「发送到屏幕」手动刷新，或用「同步设备时间」让固件自行走时。")

    def on_face_auto_changed(self, event=None) -> None:
        enabled = bool(self.face_auto_var.get())
        self._face_update_tip()
        self._log("表盘自动更新已%s（间隔 %s）" %
                  ("开启" if enabled else "关闭", self.face_interval_var.get()))
        if not enabled:
            self._face_cancel_retry()
        elif self.face_active and self.ble.connected and not self.busy:
            # 刚开启时立即补一次，不必等下一整分
            self._face_render(send=True, reason="开启时")

    def _face_cancel_timer(self) -> None:
        if self._face_timer is not None:
            try:
                self.root.after_cancel(self._face_timer)
            except Exception:
                pass
            self._face_timer = None

    def _face_cancel_retry(self) -> None:
        if self._face_retry_timer is not None:
            try:
                self.root.after_cancel(self._face_retry_timer)
            except Exception:
                pass
            self._face_retry_timer = None

    def _face_clock_schedule(self) -> None:
        """常驻走时定时器：对齐到下一整分，与是否自动发送无关。"""
        self._face_cancel_timer()
        now = datetime.datetime.now()
        delay = 60 - now.second - now.microsecond / 1e6 + 0.2
        self._face_timer = self.root.after(max(500, int(delay * 1000)),
                                          self._face_tick)

    def _face_tick(self) -> None:
        """每分钟触发：预览必定走时，设备按版面类型决定是否重刷。"""
        self._face_timer = None
        try:
            now = datetime.datetime.now()
            today = now.date()
            auto = self.face_auto_var is not None and self.face_auto_var.get()
            send = False
            if auto and self.face_active:
                interval_min = max(1, self._face_interval_seconds() // 60)
                kind = get_face(self.face_id).kind
                clock_due = kind == "clock" and now.minute % interval_min == 0
                calendar_due = (kind == "calendar" and
                                self._face_last_sent_date != today)
                send = clock_due or calendar_due
            if self.face_active:
                # 未连接 / 正忙 / 护屏节流的判断都在 _face_try_send 里
                self._face_render(send=send)
        finally:
            self._face_clock_schedule()

    def _face_retry(self) -> None:
        """设备忙碌后的补发，也用于断线重连后恢复屏幕时间。"""
        self._face_retry_timer = None
        if not self.face_active or self.face_auto_var is None or \
                not self.face_auto_var.get():
            return
        self._face_render(send=True, reason="补发")

    # ------------------------------------------------------------------
    # 图像处理
    # ------------------------------------------------------------------
    def _current_options(self):
        mode = MODES[self.mode_combo.current()]
        alg = ALGORITHMS[self.alg_combo.current()]
        size_name = self.size_combo.get()
        width, height = CANVAS_SIZES[size_name]
        return mode, alg, width, height

    def reprocess(self) -> None:
        if not self.image_path:
            return
        self.preview_gen += 1
        gen = self.preview_gen
        mode, alg, width, height = self._current_options()
        strength = self.strength_var.get()
        contrast = self.contrast_var.get()
        path = self.image_path
        view = (self.view_scale, self.view_ox, self.view_oy)

        # 视图已改变，旧数据不再是当前取景结果，先作废以免误发
        self.processed = None
        self._update_buttons()

        def work():
            try:
                processed, quantized, preview = prepare_image_for_display(
                    path, width, height, alg, strength, contrast, mode,
                    view=view)
                self.ble.events.put(
                    ("preview_ready",
                     (gen, processed, preview, (width, height), path, view)))
            except Exception as exc:  # noqa: BLE001
                self.ble.events.put(
                    ("image_error", ("图片处理失败: %s\n文件: %s" % (exc, path),)))

        self.pool.submit(work)

    def _show_preview(self, pixels: bytearray, size: Tuple[int, int]) -> None:
        w, h = size
        img = Image.frombytes("RGB", (w, h), bytes(pixels))
        # 缩放到 canvas 的实际可用尺寸内（留出边距），保证完整可见
        cw = self.canvas.winfo_width() or PREVIEW_MAX[0]
        ch = self.canvas.winfo_height() or PREVIEW_MAX[1]
        fit = (max(cw - 8, 32), max(ch - 8, 32))
        img.thumbnail(fit, Image.Resampling.LANCZOS)
        self._preview_image = img.copy()  # 保存，供 canvas 尺寸变化时重绘
        self._shown_size = img.size       # 供鼠标坐标 -> 目标画布坐标换算
        self.photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self.photo,
                                 anchor=tk.CENTER)

    def _redraw_preview(self) -> None:
        """canvas 尺寸变化时，用已缓存的预览图重新居中绘制。"""
        if getattr(self, "_preview_image", None) is None:
            return
        cw = self.canvas.winfo_width() or PREVIEW_MAX[0]
        ch = self.canvas.winfo_height() or PREVIEW_MAX[1]
        img = self._preview_image.copy()
        img.thumbnail((max(cw - 8, 32), max(ch - 8, 32)),
                      Image.Resampling.LANCZOS)
        self._shown_size = img.size
        self.photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self.photo,
                                 anchor=tk.CENTER)

    # ------------------------------------------------------------------
    # 预览取景：缩放 / 平移
    # ------------------------------------------------------------------
    def _view_size(self) -> Tuple[int, int]:
        _, _, w, h = self._current_options()
        return w, h

    def _canvas_to_target(self, cx: float, cy: float) -> Tuple[float, float]:
        """把 canvas 上的鼠标坐标换算成目标画布坐标（0..width, 0..height）。"""
        cw = self.canvas.winfo_width() or PREVIEW_MAX[0]
        ch = self.canvas.winfo_height() or PREVIEW_MAX[1]
        sw, sh = self._shown_size
        w, h = self._view_size()
        if sw <= 0 or sh <= 0:
            return w / 2, h / 2
        offx, offy = (cw - sw) / 2, (ch - sh) / 2
        return (cx - offx) * w / sw, (cy - offy) * h / sh

    def _zoom_by(self, factor: float, anchor=None) -> None:
        """缩放视图；anchor 为目标画布坐标，缩放时保持该点内容不动。"""
        if not self.image_path:
            return
        old = self.view_scale
        new = min(MAX_SCALE, max(MIN_SCALE, old * factor))
        f = new / old
        if abs(f - 1.0) < 1e-9:
            return
        w, h = self._view_size()
        ux, uy = anchor if anchor is not None else (w / 2, h / 2)
        # 由 (left + ux)/eff 在缩放前后相等推导出的平移补偿
        self.view_ox = self.view_ox * f + (f - 1) / 2 - ux * (f - 1) / w
        self.view_oy = self.view_oy * f + (f - 1) / 2 - uy * (f - 1) / h
        self.view_scale = new
        self._view_changed()

    def _view_changed(self) -> None:
        self.zoom_var.set("%d%%" % round(self.view_scale * 100))
        self._update_light_preview()
        self._schedule_reprocess()

    def _update_light_preview(self) -> None:
        """GUI 线程快速绘制取景预览（不做抖动），保证拖拽/缩放流畅。"""
        if self._source_image is None:
            return
        w, h = self._view_size()
        try:
            pixels = render_view(self._source_image, w, h,
                                 self.view_scale, self.view_ox, self.view_oy,
                                 self.contrast_var.get())
            self._show_preview(pixels, (w, h))
            self.progress_var.set("调整视图中…（松开后生成最终预览）")
        except Exception as exc:  # noqa: BLE001
            self._log("取景预览失败: %s" % exc)

    def _schedule_reprocess(self, delay: int = 280) -> None:
        if self._view_timer is not None:
            try:
                self.root.after_cancel(self._view_timer)
            except Exception:
                pass
        self._view_timer = self.root.after(delay, self._finish_view_reprocess)

    def _finish_view_reprocess(self) -> None:
        self._view_timer = None
        self.reprocess()

    def _on_preview_wheel(self, event):
        if not self.image_path:
            return "break"
        if event.type == tk.EventType.MouseWheel:
            steps = event.delta // 120
        elif getattr(event, "num", None) == 4:
            steps = 1
        elif getattr(event, "num", None) == 5:
            steps = -1
        else:
            steps = 0
        if steps:
            self._zoom_by(1.25 ** steps, self._canvas_to_target(event.x, event.y))
        return "break"  # 阻止冒泡到主界面的滚动处理

    def _on_view_press(self, event) -> None:
        if not self.image_path:
            return
        self._drag_start = (event.x, event.y)
        self.canvas.configure(cursor="fleur")

    def _on_view_drag(self, event) -> None:
        if self._drag_start is None:
            return
        dx = event.x - self._drag_start[0]
        dy = event.y - self._drag_start[1]
        self._drag_start = (event.x, event.y)
        sw, sh = self._shown_size
        if sw <= 0 or sh <= 0 or (dx == 0 and dy == 0):
            return
        # "抓住图片拖动"语义：向左/上拖，画面内容就跟着向左/上走。
        # render_view 中 ox/oy 正值会让取景框左/上移（内容朝右/下），
        # 因此这里用 += 让拖拽方向与内容移动方向一致。
        self.view_ox += dx / sw
        self.view_oy += dy / sh
        self._view_changed()

    def _on_view_release(self, event=None) -> None:
        if self._drag_start is None:
            return
        self._drag_start = None
        self.canvas.configure(cursor="")
        self._schedule_reprocess(0)

    def on_reset_view(self) -> None:
        self.view_scale, self.view_ox, self.view_oy = 1.0, 0.0, 0.0
        self.zoom_var.set("100%")
        if self.image_path:
            self._view_changed()

    # ------------------------------------------------------------------
    # 事件处理
    # ------------------------------------------------------------------
    def on_scan(self) -> None:
        self.ble.scan(5.0)

    def on_connect(self) -> None:
        if self.ble.connected:
            self.ble.disconnect()
            return
        idx = self.device_combo.current()
        if idx < 0 or idx >= len(self.devices):
            messagebox.showinfo("提示", "请先扫描并选择设备")
            return
        dev = self.devices[idx]
        self._connected_address = dev["address"]
        self.settings["device_name"] = dev["name"]
        self.ble.connect(dev["address"], dev["name"])

    def on_auto_reconnect_changed(self) -> None:
        enabled = self.auto_reconnect_var.get()
        self.ble.set_auto_reconnect(enabled)
        self._log("自动重连已%s" % ("开启" if enabled else "关闭"))

    def on_driver_changed(self, event=None) -> None:
        d = DRIVERS[self.driver_combo.current()]
        _, _, color, size = d
        self.mode_combo.current(MODES.index(color))
        if size in CANVAS_SIZES:
            self.size_combo.current(list(CANVAS_SIZES.keys()).index(size))
        self._face_update_mode_hint()
        self.reprocess()

    def _select_driver_by_value(self, value: str) -> None:
        for i, d in enumerate(DRIVERS):
            if d[0] == value:
                self.driver_combo.current(i)
                self.on_driver_changed()
                return

    def on_options_changed(self, event=None) -> None:
        self._face_update_mode_hint()
        self.reprocess()

    def on_slider_changed(self, event=None) -> None:
        # 拖动时做简单节流：只处理最终值由“生成预览”兜底，拖动结束会触发多次
        self.reprocess()

    def on_mtu_changed(self) -> None:
        self.ble.mtu = self.mtu_var.get()
        self.ble.interleaved = self.interleaved_var.get()

    def on_open_image(self) -> None:
        path = filedialog.askopenfilename(
            title="选择图片",
            filetypes=[("图片", ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.webp")),
                       ("所有文件", ("*.*",))])
        if not path:
            return
        self._load_image_path(path)

    def _load_image_path(self, path: str) -> None:
        """加载指定图片（选图、拖放、轮播、恢复设置共用）。"""
        # 回到图片工作流：停止表盘的自动走时/自动发送，避免覆盖图片预览
        self.face_active = False
        self.image_path = path
        # 新图重置取景，并缓存源图供交互期快速预览
        self.view_scale, self.view_ox, self.view_oy = 1.0, 0.0, 0.0
        self.zoom_var.set("100%")
        try:
            self._source_image = load_source_image(path, max_side=2400)
        except Exception as exc:  # noqa: BLE001
            self._source_image = None
            self._log("源图加载失败: %s" % exc)
        # 立即给出反馈，不依赖后台处理结果
        self.file_var.set(os.path.basename(path))
        self._log("已选择图片: %s" % path)
        self.progress_var.set("正在处理图片…")
        self.reprocess()

    def on_set_driver(self) -> None:
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        pins = self.pins_var.get().strip()
        if not pins:
            messagebox.showinfo("提示", "引脚为空，请先连接设备读取配置或手动填入")
            return
        d = DRIVERS[self.driver_combo.current()]
        self.ble.set_driver(pins, d[0])

    def on_clear(self) -> None:
        if messagebox.askyesno("确认", "确认清除屏幕内容?"):
            self.ble.clear()
            self._log("清屏指令已发送")

    def on_send_cmd(self) -> None:
        text = self.cmd_var.get().strip().replace(" ", "")
        if not text:
            return
        if not self.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        try:
            data = bytes.fromhex(text)
        except ValueError:
            messagebox.showerror("错误", "命令不是有效的十六进制字符串")
            return
        self.ble.command(data[0], data[1:])

    def _do_send(self) -> None:
        """实际发送（无确认弹窗），供手动发送与轮播共用。"""
        if self.processed is None or not self.ble.connected or self.busy:
            return
        d = DRIVERS[self.driver_combo.current()]
        mode = MODES[self.mode_combo.current()]
        self.busy = True
        self._update_buttons()
        self.ble.mtu = self.mtu_var.get()
        self.ble.interleaved = self.interleaved_var.get()
        self.ble.send_image(self.processed, d[0], mode)

    def on_send(self) -> None:
        if self.processed is None or not self.ble.connected or self.busy:
            return
        d = DRIVERS[self.driver_combo.current()]
        mode = MODES[self.mode_combo.current()]
        if messagebox.askyesno(
                "确认发送",
                "将向屏幕发送图片（%s / %s）。\n发送期间请勿操作设备，是否继续?"
                % (d[1], MODE_LABELS[mode])):
            self._do_send()

    def shutdown(self) -> None:
        if self._view_timer is not None:
            try:
                self.root.after_cancel(self._view_timer)
            except Exception:
                pass
        if self._restore_timer is not None:
            try:
                self.root.after_cancel(self._restore_timer)
            except Exception:
                pass
            self._restore_timer = None
        self._face_cancel_timer()
        self._face_cancel_retry()
        self.playlist_stop()
        try:
            self._save_settings()
        except Exception:
            pass
        self.ble.stop()
        self.pool.shutdown(wait=False)


def main() -> None:
    root = tk.Tk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app.shutdown(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main()
